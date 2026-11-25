import {
  t,
  node,
  panel,
  heading,
  notice,
  table,
  badge,
  input,
  button,
  busy,
  details,
  jsonView,
  stateName,
} from "../ui.js";

export async function render(ctx) {
  const { root, dataset: d } = ctx;
  heading(
    root,
    t("找回已完成的研究与实验", "Restore research and experiments"),
    t(
      "这里读取已经保存的结果，不会再次调用模型。研究、决策和回测是三种不同记录。",
      "Loads saved results without calling models. Research, decisions and backtests are distinct records.",
    ),
  );
  const box = panel(t("当前资料的运行记录", "Runs for the current dataset"));
  const search = input(
    t("搜索编号、日期或类型", "Search ID, date or kind"),
    "search",
    ctx.draft.search || "",
    { type: "search" },
  );
  const list = node("div");
  box.append(search, list);
  root.append(box);
  let data = await ctx.api(`/records?dataset_key=${d.key}`, { fresh: true });
  const kinds = {
    research: t("公告研究", "Research"),
    decision: t("买卖建议", "Decisions"),
    backtest: t("历史验证", "Backtest"),
    case: t("案例固定规则", "Case fixed rules"),
  };
  function update() {
    const value = search.querySelector("input").value.toLowerCase();
    ctx.draft.search = value;
    const rows = data.records.filter((r) =>
      `${r.id} ${r.as_of} ${r.kind} ${kinds[r.kind]}`
        .toLowerCase()
        .includes(value),
    );
    list.replaceChildren(
      table(
        [
          t("类型", "Kind"),
          t("截至日期", "As of"),
          t("编号", "ID"),
          t("状态", "Status"),
          t("生成时间", "Created"),
          t("操作", "Action"),
        ],
        rows.map((r) => {
          const restore = button(
            t("打开结果", "Open result"),
            () => busy(restore, () => ctx.restore(r), box),
            "compact",
          );
          return [
            kinds[r.kind],
            r.as_of,
            r.id.slice(0, 12),
            badge(stateName(r.status), r.status === "failed" ? "bad" : ""),
            r.created_at?.slice(0, 19).replace("T", " "),
            restore,
          ];
        }),
      ),
    );
  }
  search.querySelector("input").addEventListener("input", update);
  update();
  const tasks = panel(t("后台任务与失败原因", "Background jobs and failures"));
  root.append(tasks);
  async function refreshJobs() {
    const jobs = await ctx.api("/jobs", { fresh: true });
    tasks.replaceChildren(
      node("h2", "", t("后台任务与失败原因", "Background jobs and failures")),
      table(
        [
          t("任务", "Job"),
          t("类型", "Kind"),
          t("状态", "Status"),
          t("阶段", "Stage"),
          t("说明", "Details"),
        ],
        jobs.jobs.map((j) => [
          j.id.slice(0, 10),
          j.kind,
          j.status,
          j.stage,
          j.error || "—",
        ]),
      ),
    );
  }
  async function refreshRecords() {
    data = await ctx.api(`/records?dataset_key=${d.key}`, { fresh: true });
    update();
    await refreshJobs();
  }
  const refresh = button(
    t("刷新记录", "Refresh records"),
    () => busy(refresh, refreshRecords, box),
    "quiet",
  );
  box.prepend(refresh);
  ctx.subscribe("any", () =>
    refreshRecords().catch((error) => ctx.toast(error.message)),
  );
  await refreshJobs();
}
