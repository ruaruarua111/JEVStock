import { t, node, button, badge, stateName, notice } from "./ui.js";
import { appIcon } from "./icons.js";

export function createNotifications({ api, open, history, datasets }) {
  const trigger = document.querySelector("#notifications-button"),
    modal = document.querySelector("#notifications-dialog"),
    list = document.querySelector("#notification-list");
  function stored(key) {
    try {
      return JSON.parse(localStorage.getItem(key) || "[]");
    } catch {
      return [];
    }
  }
  const seen = new Set(stored("jev-seen-jobs")),
    unread = new Set(stored("jev-unread-jobs"));
  function update() {
    trigger.replaceChildren(appIcon("bell", 18));
    trigger.setAttribute(
      "aria-label",
      t(
        `任务消息，${unread.size} 条未读`,
        `Task messages, ${unread.size} unread`,
      ),
    );
    if (unread.size)
      trigger.append(
        node(
          "span",
          "notification-count",
          unread.size > 99 ? "99+" : unread.size,
        ),
      );
    localStorage.setItem(
      "jev-seen-jobs",
      JSON.stringify([...seen].slice(-300)),
    );
    localStorage.setItem("jev-unread-jobs", JSON.stringify([...unread]));
  }
  function record(job) {
    if (!seen.has(job.id)) {
      seen.add(job.id);
      unread.add(job.id);
      update();
    }
  }
  trigger.addEventListener("click", async () => {
    modal.showModal();
    list.replaceChildren(
      node("p", "hint", t("读取任务消息…", "Loading task messages…")),
    );
    try {
      const rows = (await api("/jobs", { fresh: true })).jobs.slice(0, 30);
      list.replaceChildren();
      for (const job of rows) {
        const type =
          {
            research: t("公告核验", "Evidence review"),
            backtest: t("决策回测", "Decision backtest"),
            collection: t("资料采集", "Data collection"),
            case_rules: t("案例策略对照", "Case rule comparison"),
            model_test: t("模型连接测试", "Model connection test"),
            decision: t("AI 决策复核", "AI action review"),
          }[job.kind] || job.kind;
        const source = datasets().find((d) => d.key === job.dataset_key);
        const row = node("article", "notification-row"),
          header = node("div", "section-heading");
        header.append(
          node(
            "strong",
            "",
            `${type}${source ? " · " + source.companies.map((c) => c.name).join(" / ") : ""}`,
          ),
          badge(
            job.status === "cancelled"
              ? t("已取消", "Cancelled")
              : job.status === "cancelling"
                ? t("正在取消", "Cancelling")
                : job.result_partial
                  ? t("部分资料已保存", "Partial data saved")
                  : stateName(job.status),
            job.status === "failed"
              ? "bad"
              : job.status === "succeeded" && !job.result_partial
                ? "good"
                : "",
          ),
        );
        row.append(
          header,
          node("p", "meta", job.created_at.slice(0, 19).replace("T", " ")),
        );
        if (job.error)
          row.append(
            node("p", "hint", job.error.replace(/^[A-Za-z][\w.]*: /, "")),
          );
        if (job.status === "succeeded" || job.result_available)
          row.append(
            button(
              job.status === "failed"
                ? t("查看诊断 →", "Open diagnostics →")
                : t("查看结果 →", "Open result →"),
              async () => {
                try {
                  const full = await api(`/jobs/${job.id}`, { fresh: true });
                  modal.close();
                  await open(full);
                } catch (error) {
                  if (!modal.open) modal.showModal();
                  list.prepend(notice(error.message, "error"));
                }
              },
              "compact primary",
            ),
          );
        list.append(row);
        seen.add(job.id);
        unread.delete(job.id);
      }
      if (!rows.length)
        list.append(
          node("p", "empty", t("暂无后台任务", "No background tasks yet")),
        );
      list.append(
        button(
          t("查看全部运行记录", "Open run history"),
          () => {
            modal.close();
            history();
          },
          "quiet",
        ),
      );
      update();
    } catch (error) {
      list.replaceChildren(notice(error.message, "error"));
    }
  });
  update();
  return {
    record,
    update,
    acknowledge(id) {
      unread.delete(id);
      update();
    },
  };
}
