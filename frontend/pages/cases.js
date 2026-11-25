import { lineChart } from "../charts.js";
import {
  t,
  node,
  panel,
  heading,
  notice,
  table,
  badge,
  metrics,
  input,
  select,
  datePicker,
  button,
  busy,
  details,
  jsonView,
  watchForm,
  money,
  profit,
  pct,
  download,
  stateName,
} from "../ui.js";

function rulesView(result, target, catalog) {
  const source = catalog.find((item) => item.id === result.case_id);
  target.replaceChildren(
    node(
      "h2",
      "",
      `${source ? t(source.title, source.title_en || source.title) : result.case_id} · ${t("固定规则实验结果", "Fixed-rule results")}`,
    ),
    node(
      "p",
      "meta",
      `${t("信号首次可见日", "Signal availability")}: ${result.signal.day} · ${t("每组股数", "Shares per group")}: ${result.quantity}`,
    ),
  );
  target.append(
    table(
      [
        t("规则", "Rule"),
        t("收益（元）", "PnL (CNY)"),
        t("费用（元）", "Fees (CNY)"),
        t("最大回撤", "Max drawdown"),
      ],
      result.rows.map((r) => [
        r.holding_sessions
          ? t(
              `完成后持有 ${r.holding_sessions} 日`,
              `Hold ${r.holding_sessions} sessions after completion`,
            )
          : r.deployed_capital_fen
            ? t("买入持有", "Buy and hold")
            : t("现金", "Cash"),
        profit(r.pnl_fen),
        money(r.fees_fen),
        pct(r.max_drawdown),
      ]),
    ),
  );
  target.append(
    lineChart(
      result.rows.map((r) => ({
        name: r.holding_sessions
          ? t(
              `持有 ${r.holding_sessions} 日`,
              `Hold ${r.holding_sessions} sessions`,
            )
          : r.deployed_capital_fen
            ? t("买入持有", "Buy and hold")
            : t("现金", "Cash"),
        points: r.equity_history.map((p) => ({
          day: p.day,
          value: p.total / 100,
        })),
      })),
      t("账户权益", "Account equity"),
    ),
    details(
      t("信号、订单与账本回执", "Signal, orders and ledger receipts"),
      jsonView(result),
    ),
    button(t("导出实验 JSON", "Export experiment JSON"), () =>
      download(`case-${result.id}.json`, result),
    ),
  );
}
export async function render(ctx) {
  const { root, draft } = ctx;
  heading(
    root,
    t("用真实案例理解完整流程", "Understand the workflow with real cases"),
    t(
      "先按日期回放公告，再用固定规则和历史行情模拟。这里是教学演示；自定义资金与风险策略在历史验证中运行。",
      "Replay dated evidence, then simulate fixed rules on historical prices. Use Historical tests for configurable risk strategies.",
    ),
  );
  const cases = (await ctx.api("/cases")).cases;
  const box = panel(
    t("选择案例与观察日", "Select a case and observation date"),
  );
  const picker = select(
    t("真实案例", "Historical case"),
    "case_id",
    cases.map((c) => [c.id, t(c.title, c.title_en || c.title)]),
    draft.case_id || cases[0].id,
  );
  const controls = node("div");
  const output = panel();
  const rules = panel();
  rules.dataset.resultKind = "case";
  box.append(picker, controls);
  root.append(box, output, rules);
  function inputs() {
    const selected = cases.find(
      (c) => c.id === picker.querySelector("select").value,
    );
    draft.case_id = selected.id;
    controls.replaceChildren();
    output.replaceChildren();
    const form = node("form");
    form.append(
      node("p", "hint", selected.purpose),
      datePicker(
        t("观察日期", "Observation date"),
        "as_of",
        selected.days,
        draft.as_of || selected.days.at(-1),
      ),
    );
    const run = button(t("回放当时公告", "Replay available filings"));
    run.type = "submit";
    run.className = "primary";
    form.append(run);
    watchForm(form, draft);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        run,
        async () => {
          const result = await ctx.post("/case-replays", {
            case_id: selected.id,
            as_of: new FormData(form).get("as_of"),
          });
          if (picker.querySelector("select").value !== selected.id) return;
          output.replaceChildren(
            node(
              "h2",
              "",
              t("当时可见的公告", "Filings available at that time"),
            ),
            node(
              "p",
              "meta",
              `${t(selected.title, selected.title_en || selected.title)} · ${result.as_of} · ${t("当前方案", "Current plan")}: ${result.plan_id}`,
            ),
          );
          output.append(
            notice(
              t(
                "按原文引用、编号和可见顺序回放，不新调用模型。背景中提及其他轮次的状态不能直接当作本轮状态。",
                "Replays text references, keys and availability without new model calls. A background round's status does not determine the current round.",
              ),
            ),
          );
          output.append(
            table(
              [
                t("更新公告", "Update filing"),
                t("归属方案", "Assigned plan"),
                t("状态", "State"),
                t("首次可见", "Available"),
              ],
              result.updates.map((u) => [
                u.title,
                u.plan_id,
                badge(
                  stateName(u.status) || t("待核验", "Review"),
                  u.plan_id === result.plan_id ? "good" : "warn",
                ),
                u.available_at.slice(0, 10),
              ]),
            ),
          );
          for (const u of result.updates) {
            const content = node("div");
            content.append(
              node(
                "p",
                "document",
                u.status_quote ||
                  u.plan_quote ||
                  t("未找到明确状态原句", "No explicit state excerpt"),
              ),
            );
            if (u.source_url?.startsWith("https://")) {
              const link = node(
                "a",
                "button",
                t("打开官方 PDF", "Open official PDF"),
              );
              link.href = u.source_url;
              link.target = "_blank";
              link.rel = "noopener noreferrer";
              content.append(link);
            }
            output.append(details(u.title, content));
          }
        },
        box,
      );
    });
    controls.append(form);
    const comparison = node("form");
    comparison.append(
      node(
        "h3",
        "",
        t(
          "完成公告后的五种固定规则",
          "Five fixed rules after the completion filing",
        ),
      ),
      input(t("每组数量（股）", "Shares per group"), "quantity", "100", {
        type: "number",
        min: "100",
        step: "100",
        required: true,
      }),
    );
    const compare = button(t("运行五种固定规则", "Run five fixed rules"));
    compare.type = "submit";
    compare.disabled = !selected.has_trade;
    comparison.append(compare);
    if (!selected.has_trade)
      comparison.append(
        node(
          "p",
          "hint",
          t(
            "此案例用于公告归属核验，尚无配套完整行情。",
            "This case has filing evidence but lacks a complete audited price window.",
          ),
        ),
      );
    comparison.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        compare,
        () =>
          ctx.runJob("/case-runs", {
            case_id: selected.id,
            quantity: Number(new FormData(comparison).get("quantity")),
          }),
        box,
      );
    });
    if (selected.has_trade)
      comparison.append(
        button(t("到模拟账户手动买卖", "Open manual paper account"), () => {
          try {
            ctx.openDataset(selected.snapshot_id, "account");
          } catch (error) {
            box.prepend(notice(error.message, "error"));
          }
        }),
      );
    controls.append(
      details(
        t(
          "继续模拟与固定规则对照",
          "Continue to simulation and fixed-rule comparisons",
        ),
        comparison,
        true,
      ),
    );
  }
  picker.querySelector("select").addEventListener("change", inputs);
  inputs();
  if (ctx.results.case) rulesView(ctx.results.case, rules, cases);
  else
    rules.append(
      node(
        "p",
        "hint",
        t(
          "运行后在此显示扣费收益、权益曲线和订单依据。",
          "Run the comparison to see net results, equity and order provenance.",
        ),
      ),
    );
  ctx.subscribe("case", (result) => rulesView(result, rules, cases));
}
