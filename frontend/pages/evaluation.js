import {
  t,
  node,
  panel,
  heading,
  notice,
  table,
  badge,
  metrics,
  select,
  datePicker,
  button,
  busy,
  details,
  jsonView,
  download,
} from "../ui.js";

export async function render(ctx) {
  const { root, draft } = ctx;
  heading(
    root,
    t(
      "评测公告属于哪一轮回购",
      "Evaluate which round an announcement belongs to",
    ),
    t(
      "这一步比较公告配对是否正确，不预测涨跌。上汽与药明放在同一评测组，是为了验证跨公司候选能否被正确排除。",
      "This tests document pairing, not stock returns. SAIC and WuXi share a study to verify that cross-company pairs are excluded.",
    ),
  );
  const studies = (await ctx.api("/evaluations")).studies;
  const studyName = (s) =>
    `${t(s.display_name || s.id, s.display_name_en || s.id)} · ${s.companies.length > 1 ? t("跨公司对照", "Cross-company control") : t("跨轮次对照", "Cross-round control")}`;
  if (!studies.length) {
    root.append(
      notice(
        t("暂无登记的评测清单。", "No evaluation manifest is registered."),
      ),
    );
    return;
  }
  const form = panel(t("评测范围", "Evaluation scope"));
  const target = node("div");
  const study = select(
    t("公告评测组", "Pairing study"),
    "study",
    studies.map((s) => [s.id, studyName(s)]),
    draft.study || studies[0].id,
  );
  form.append(study, target);
  form.append(
    node(
      "p",
      "hint",
      t(
        `这里列的是 ${studies.length} 组带人工标签的配对评测，并非可交易公司的清单。跨公司组用于检查不同公司的公告会被排除；跨轮次组检查同公司不同回购方案。`,
        `These are ${studies.length} labeled pairing studies, not a list of tradable stocks. Cross-company controls test issuer exclusion; cross-round controls test separate plans within one company.`,
      ),
    ),
  );
  root.append(form);
  const output = panel();
  root.append(output);
  function inputs() {
    const selected = studies.find(
      (s) => s.id === study.querySelector("select").value,
    );
    draft.study = selected.id;
    target.replaceChildren();
    output.replaceChildren();
    const controls = node("form");
    controls.append(
      node("p", "hint", t(selected.purpose, selected.purpose_en)),
      datePicker(
        t("评测截至日", "Evaluation cutoff"),
        "as_of",
        selected.cutoffs,
        selected.cutoffs.at(-1),
      ),
    );
    const run = button(t("运行公告配对评测", "Run pairing evaluation"));
    run.type = "submit";
    run.className = "primary";
    run.disabled = !selected.available;
    controls.append(run);
    if (!selected.available)
      controls.append(
        notice(
          t(
            "此组原始资料尚未下载。先按运行指南执行 prepare-evaluation。",
            "This study's PDFs are not prepared. Run prepare-evaluation as described in the guide.",
          ),
          "warning",
        ),
      );
    controls.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        run,
        async () => {
          const result = await ctx.post(`/evaluations/${selected.id}/audit`, {
            as_of: new FormData(controls).get("as_of"),
          });
          if (study.querySelector("select").value !== selected.id) return;
          output.replaceChildren(
            node("h2", "", t("实际筛选结果", "Measured screening results")),
            node("p", "meta", `${studyName(selected)} · ${result.as_of}`),
          );
          output.append(
            metrics([
              [
                t("最初候选对", "Initial pairs"),
                result.screening[0]["保留候选"],
              ],
              [
                t("筛选后待核验", "Retained for review"),
                result.screening.at(-1)["保留候选"],
              ],
              [
                t("误删正确配对", "Correct pairs removed"),
                result.screening.at(-1)["漏筛真配对"],
              ],
            ]),
          );
          const max = Math.max(
            ...result.screening.map((r) => r["保留候选"]),
            1,
          );
          const labels = [
            t("全量候选", "All pairs"),
            t("同公司＋登记编号", "Issuer + registered keys"),
            t("按正文与可见顺序", "Text references and visibility"),
          ];
          const bars = node("div", "bar-chart");
          result.screening.forEach((row, index) => {
            const bar = node("div", "bar-row");
            const track = node("div", "bar-track");
            const fill = node("div", "bar-fill");
            fill.style.width = `${(row["保留候选"] / max) * 100}%`;
            track.append(fill);
            bar.append(
              node("span", "", labels[index]),
              track,
              node("strong", "", row["保留候选"]),
            );
            bars.append(bar);
          });
          output.append(
            bars,
            notice(
              `${t("误删正确配对", "Correct pairs removed")}: ${result.screening.map((r, i) => `${labels[i]} ${r["漏筛真配对"]}`).join(" · ")}`,
              result.screening.some((r) => r["漏筛真配对"] > 0) ? "error" : "",
            ),
          );
          if (result.pairs) {
            const documents = new Map(
              (result.documents || []).map((doc) => [doc.id, doc.title]),
            );
            function documentLabel(id) {
              const label = node(
                "div",
                "document-label",
                documents.get(id) || id,
              );
              if (documents.has(id)) label.append(node("small", "meta", id));
              return label;
            }
            const statuses = {
              retained: t("保留，待核验", "Retained for review"),
              excluded: t("已排除", "Excluded"),
              verified: t("正确配对已保留", "Verified match retained"),
            };
            output.append(
              node(
                "h3",
                "",
                t(
                  "逐对结果（人工标签只用于最后验收）",
                  "Pair results (labels used only for scoring)",
                ),
              ),
              table(
                [
                  t("方案", "Plan"),
                  t("更新公告", "Update"),
                  t("结果", "Result"),
                  t("原文标注依据", "Reference evidence"),
                ],
                result.pairs.map((r) => [
                  documentLabel(r.plan_id),
                  documentLabel(r.update_id),
                  badge(
                    r.retained
                      ? r.truth
                        ? statuses.verified
                        : statuses.retained
                      : r.truth
                        ? t("误删正确配对", "Correct match removed")
                        : statuses.excluded,
                    r.retained
                      ? r.truth
                        ? "good"
                        : "warn"
                      : r.truth
                        ? "bad"
                        : "",
                  ),
                  r.reason,
                ]),
              ),
            );
          }
          output.append(
            details(
              t("各份公告的归属和状态", "Assignment and state by announcement"),
              jsonView(result.updates),
            ),
            button(t("导出评测结果", "Export evaluation JSON"), () =>
              download(`evaluation-${selected.id}.json`, result),
            ),
          );
        },
        form,
      );
    });
    target.append(controls);
  }
  study.querySelector("select").addEventListener("change", inputs);
  inputs();
  output.append(
    notice(
      t(
        "本页使用原生 JEVDB 键筛选、原文引用规则和人工参考标签，不调用 Laya／Codex，不与交易收益混算。",
        "Uses native JEVDB key screening, text-reference rules and reference labels. It does not call Laya/Codex or score investment returns.",
      ),
    ),
  );
}
