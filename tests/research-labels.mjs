// Optional Node 18+ check: node tests/research-labels.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

// Load browser ES modules without requiring a package.json or a frontend build.
const uiSource = await readFile(new URL("../frontend/ui.js", import.meta.url));
const uiURL = `data:text/javascript;base64,${uiSource.toString("base64")}`;
const { researchServiceName } = await import(uiURL);

let language = "zh";
globalThis.localStorage = { getItem: () => language };
assert.equal(researchServiceName({ profile: "live", mode: "fast", model_provider: "codex" }), "Laya（仅本地初判）");
assert.equal(researchServiceName({ profile: "fixture", mode: "fast", model_provider: "codex" }), "Fixture 测试判定器");
assert.equal(researchServiceName({ profile: "live", mode: "full", model_provider: "codex_deep" }), "Codex high");
assert.equal(researchServiceName({ profile: "live", agent_route: { selected_agent: "deepseek" } }), "DeepSeek Flash");
assert.equal(researchServiceName({ profile: "live", model_provider: "codex" }), "Codex");
language = "en";
assert.equal(researchServiceName({ profile: "live", mode: "fast" }), "Laya (local initial judgment only)");

// Exercise the actual result renderer: checking only researchServiceName misses
// the separate route summary that originally claimed an unused GPT had run.
class Element {
  constructor() { this.children = []; this.ownText = ""; }
  set textContent(value) { this.ownText = String(value); this.children = []; }
  get textContent() {
    return this.ownText + this.children.map((child) => child.textContent ?? String(child)).join(" ");
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.ownText = ""; this.children = children; }
  addEventListener() {}
  setAttribute() {}
}
globalThis.Node = Element;
globalThis.document = { createElement: () => new Element() };
const pageSource = (await readFile(new URL("../frontend/pages/research.js", import.meta.url), "utf8"))
  .replace("../ui.js", uiURL) + "\nexport { facts };\n";
const { facts } = await import(`data:text/javascript;base64,${Buffer.from(pageSource).toString("base64")}`);
const agents = {
  deepseek: { display_name: "DeepSeek Flash", model: "deepseek-flash" },
  gpt_astra: { display_name: "GPT Astra max", model: "gpt-6-astra", reasoning_effort: "max" },
};
const route = { selected_agent: "gpt_astra", agents, attempt_count: 0, successful_calls: 0 };
function rendered(overrides) {
  language = "zh";
  const result = {
    profile: "live", mode: "full", model_provider: "auto", status: "partial",
    as_of: "2026-10-14", research_id: "test-report", facts: [], current_events: [],
    pending: [], warnings: [], agent_route: route, ...overrides,
  };
  const target = new Element();
  facts({ dataset: { companies: [] } }, result, target);
  const summary = target.children.filter((element) => ["metrics", "meta"].includes(element.className))
    .map((element) => element.textContent).join("\n");
  assert(target.textContent.includes("本次模型路线与配置"));
  return summary;
}
const fast = rendered({ mode: "fast" });
assert(fast.includes("Laya（仅本地初判）") && fast.includes("核验池未执行"));
assert(!fast.includes("本次实际核验") && !fast.includes("GPT Astra max"));
const unused = rendered({});
assert(unused.includes("未调用核验池") && unused.includes("核验池未执行"));
assert(!unused.includes("本次实际核验") && !unused.includes("GPT Astra max"));
const failed = rendered({
  status: "failed",
  agent_route: { ...route, attempt_count: 1, attempts: [{ agent_id: "gpt_astra", accepted: false }] },
});
assert(failed.includes("核验尝试未成功") && failed.includes("未取得有效核验结果"));
assert(!failed.includes("本次实际核验"));
const accepted = rendered({
  agent_route: {
    ...route, attempt_count: 2, successful_calls: 1,
    completed_by_agent: { deepseek: 1 },
    attempts: [{ agent_id: "deepseek", accepted: true }, { agent_id: "gpt_astra", accepted: false }],
  },
});
assert(accepted.includes("本次实际核验") && accepted.includes("DeepSeek Flash"));
assert(accepted.includes("deepseek-flash"));
assert(!accepted.includes("GPT Astra max"));
const legacy = rendered({
  agent_route: { ...route, attempt_count: 2, successful_calls: 1, completed_by_agent: { deepseek: 1 } },
});
assert(legacy.includes("本次实际核验") && legacy.includes("deepseek-flash"));
assert(!legacy.includes("GPT Astra max"));
const fixture = rendered({ profile: "fixture", agent_route: { ...route, attempt_count: 1, successful_calls: 1 } });
assert(fixture.includes("Fixture 测试判定器") && !fixture.includes("GPT Astra max"));
console.log("research labels: 6 name checks and 6 result-rendering scenarios passed");
