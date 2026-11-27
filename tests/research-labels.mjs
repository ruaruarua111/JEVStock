// Optional Node 22+ check: node tests/research-labels.mjs
import assert from "node:assert/strict";
import { researchServiceName } from "../frontend/ui.js";

let language = "zh";
globalThis.localStorage = { getItem: () => language };
assert.equal(researchServiceName({ profile: "live", mode: "fast", model_provider: "codex" }), "Laya（仅本地初判）");
assert.equal(researchServiceName({ profile: "fixture", mode: "fast", model_provider: "codex" }), "Fixture 测试判定器");
assert.equal(researchServiceName({ profile: "live", mode: "full", model_provider: "codex_deep" }), "Codex high");
assert.equal(researchServiceName({ profile: "live", agent_route: { selected_agent: "deepseek" } }), "DeepSeek Flash");
assert.equal(researchServiceName({ profile: "live", model_provider: "codex" }), "Codex");
language = "en";
assert.equal(researchServiceName({ profile: "live", mode: "fast" }), "Laya (local initial judgment only)");
console.log("research labels: 6 checks passed");
