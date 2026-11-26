import { t, node, button, badge, agentName } from "./ui.js";

export const terminal = (job) =>
  ["succeeded", "failed", "interrupted", "cancelled"].includes(job.status);
const labels = () => ({
  queued: t("等待同通道任务", "Queued in this lane"),
  starting: t("准备输入", "Preparing inputs"),
  security_lookup: t("核对证券目录", "Checking security directory"),
  announcement_index: t(
    "查询公告目录与分页",
    "Searching filing index and pages",
  ),
  plan_backfill: t("向前补查原始回购方案", "Looking back for original plans"),
  download_announcements: t(
    "下载并提取官方 PDF",
    "Downloading and extracting official PDFs",
  ),
  reconcile_quotes: t(
    "下载并交叉核对历史行情",
    "Downloading and reconciling prices",
  ),
  research_scope: t("限制历史可见范围", "Applying historical visibility"),
  model_research: t("准备 JEVDB 语义查询", "Preparing JEVDB queries"),
  semantic_join: t("配对方案与进展公告", "Pairing plans and updates"),
  verify_completed: t("核对是否完成回购", "Checking completion"),
  verify_terminated: t("核对是否终止回购", "Checking termination"),
  verify_active: t("核对是否仍在实施", "Checking active execution"),
  saving_research: t("保存研究与证据", "Saving research and evidence"),
  connection_test: t(
    "发送最小请求测试模型连接",
    "Testing a real minimal model request",
  ),
  ai_entry_review: t(
    "DeepSeek 复核规则买入候选",
    "DeepSeek reviewing rule entry candidates",
  ),
  daily_backtest: t(
    "逐日计算策略与账本",
    "Computing daily strategy and ledger",
  ),
  historical_decisions: t(
    "逐日计算策略与账本",
    "Computing daily strategy and ledger",
  ),
  fixed_rules: t("比较固定交易规则", "Comparing fixed trading rules"),
  completed: t("结果已保存", "Results saved"),
  failed: t("任务失败", "Task failed"),
  interrupted: t("服务退出，任务已中断", "Service stopped; task interrupted"),
  cancelled: t("已取消", "Cancelled"),
});
export function duration(seconds) {
  seconds = Math.max(0, Math.floor(seconds));
  return seconds < 60
    ? `${seconds}s`
    : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

// 进度来自业务阶段和模型事件。SQL 数量不是时间百分比，网络等待也不是推理进度。
export function taskCard(job, { name, cancel, open, dismiss }) {
  const done = terminal(job),
    failed = ["failed", "interrupted"].includes(job.status),
    diagnostics = (failed || job.status === "cancelled") && Boolean(job.result?.research_id);
  const card = node(
    "article",
    `task-card ${done ? "done" : ""} ${failed ? "failed" : ""}`,
  );
  const top = node("div", "task-title");
  const symbol = node(
    "span",
    done ? "task-symbol" : "task-pulse",
    done ? (failed ? "!" : job.status === "cancelled" ? "⊘" : "✓") : "",
  );
  const titles = {
    research: t("公告核验", "Evidence review"),
    backtest: t("历史验证", "Historical test"),
    collection: t("资料采集", "Data collection"),
    case_rules: t("案例策略对照", "Case rule comparison"),
    model_test: t("模型连接测试", "Model connection test"),
    decision: t("AI 决策复核", "AI action review"),
  };
  top.append(
    symbol,
    node("strong", "", `${titles[job.kind] || job.kind} · ${name}`),
  );
  if (done)
    top.append(
      badge(
        job.status === "succeeded"
          ? job.kind === "collection" && job.result?.data_status === "partial"
            ? t("部分资料已保存", "Partial data saved")
            : t("已完成", "Completed")
          : job.status === "cancelled"
            ? t("已取消", "Cancelled")
            : job.status === "interrupted"
              ? t("已中断", "Interrupted")
              : t("失败", "Failed"),
        failed ? "bad" : "",
      ),
    );
  top.append(
    badge(
      job.lane === "model"
        ? t("模型通道", "Model lane")
        : job.lane === "data"
          ? t("采集通道", "Data lane")
          : t("独立计算通道", "Compute lane"),
    ),
  );
  const elapsed =
    (Date.parse(job.finished_at || new Date().toISOString()) -
      Date.parse(job.created_at)) /
    1000;
  top.append(node("span", "task-time", duration(elapsed)));
  const buttons = node("div", "task-actions");
  if (done) {
    if (job.status === "succeeded" || diagnostics)
      buttons.append(
        button(
          diagnostics
            ? t("查看诊断 →", "Open diagnostics →")
            : job.kind === "collection" && job.result?.companies
              ? t(
                  `查看${job.result.companies.map((c) => c.name).join(" / ")}资料 →`,
                  `Open ${job.result.companies.map((c) => c.name).join(" / ")} data →`,
                )
              : t("查看结果 →", "Open result →"),
          open,
          "compact primary",
        ),
      );
    buttons.append(button(t("收起", "Dismiss"), dismiss, "compact quiet"));
  } else {
    const stop = button(
      job.status === "cancelling"
        ? t("正在取消…", "Cancelling…")
        : t("取消", "Cancel"),
      cancel,
      "compact",
    );
    stop.disabled = job.status === "cancelling";
    buttons.append(stop);
  }
  top.append(buttons);
  card.append(top);
  if (done) {
    card.append(
      node(
        "p",
        "task-message",
        (job.error ? job.error.replace(/^[A-Za-z][\w.]*: /, "") : null) ||
          (job.status === "cancelled"
            ? t("不会自动重新执行。", "Will not restart automatically.")
            : t(
                "结果已保存，可从运行记录恢复。",
                "Saved results are available in run history.",
              )),
      ),
    );
    return card;
  }
  if (job.offline) {
    card.append(
      node(
        "p",
        "task-warning",
        t(
          "暂时连不上业务服务，正在重新连接。保留任务编号，不会重复提交。",
          "Business service unavailable. Reconnecting with the same task ID, without resubmitting.",
        ),
      ),
    );
    return card;
  }
  const activity = job.model_activity || {},
    current = activity.current;
  const row = node("div", "task-stage");
  const stageKey = job.stage?.replace("jevdb.", "") || "starting";
  let stage = labels()[stageKey];
  if (stageKey.startsWith("verify."))
    stage = t(
      `核对状态：${stageKey.slice(7)}`,
      `Checking state: ${{ 已完成: "completed", 已终止: "terminated", 进行中: "in progress" }[stageKey.slice(7)] || stageKey.slice(7)}`,
    );
  if (!stage && job.stage.startsWith("verify_"))
    stage = t("核对事件状态", "Checking event state");
  if (!stage && /choose|classif/.test(job.stage))
    stage = t("整理展示分类", "Classifying results");
  if (!stage && /score/.test(job.stage))
    stage = t("核对证据完整度", "Scoring evidence completeness");
  row.append(node("span", "", stage || job.stage));
  if (job.status === "queued")
    row.append(
      node(
        "span",
        "meta",
        t(
          `前方 ${job.queue_ahead ?? "…"} 个任务 · 其他通道可继续`,
          `${job.queue_ahead ?? "…"} ahead · Other lanes remain available`,
        ),
      ),
    );
  else if (job.total)
    row.append(
      node(
        "strong",
        "",
        job.research_id
          ? t(
              `SQL 检查 ${job.processed}/${job.total}`,
              `SQL checks ${job.processed}/${job.total}`,
            )
          : `${job.processed}/${job.total}`,
      ),
    );
  card.append(row);
  const track = node(
    "div",
    `task-track ${!job.total ? "indeterminate" : ""} ${job.status === "queued" ? "queued" : ""}`,
  );
  const fill = node("span");
  if (job.total) {
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", job.total);
    track.setAttribute("aria-valuenow", job.processed);
    track.setAttribute(
      "aria-label",
      job.research_id
        ? t("已完成 SQL 检查数", "Completed SQL checks")
        : t("任务处理进度", "Items processed"),
    );
    fill.style.width = `${Math.max(0, Math.min(100, (job.processed / job.total) * 100))}%`;
  }
  track.append(fill);
  card.append(track);
  if (current) {
    const wait = Date.now() / 1000 - current.started_at;
    const phases = {
      waiting_model: t("等待响应", "Waiting for response"),
      model_response: t("已收到模型事件", "Model event received"),
      switching_agent: t("核验服务不可用，正在切换", "Reviewer unavailable; switching"),
      retrying_connection: t(
        "连接中断，CLI 正在重连",
        "Connection interrupted; CLI reconnecting",
      ),
    };
    const model = current.agent_id || current.display_name
      ? agentName(current)
      : current.stage === "slow" ? agentName(current.provider || "codex") : "Laya";
    const line = node(
      "div",
      `model-status ${["retrying_connection", "switching_agent"].includes(current.phase) ? "task-warning" : ""}`,
    );
    if (current.model || current.reasoning_effort)
      line.append(node("span", "meta", [current.model, current.reasoning_effort].filter(Boolean).join(" / ")));
    if (current.reason) line.append(node("span", "meta", current.reason));
    line.append(
      node("strong", "", model),
      node(
        "span",
        "",
        `${phases[current.phase] || phases.waiting_model} · ${t("本批", "Batch")} ${current.items} ${t("项", "items")} · ${duration(wait)}`,
      ),
    );
    if (current.timeout_seconds)
      line.append(
        node(
          "span",
          "meta",
          t(
            `单批上限 ${duration(current.timeout_seconds)}`,
            `Batch limit ${duration(current.timeout_seconds)}`,
          ),
        ),
      );
    card.append(line);
    if (current.retry_count)
      card.append(
        node(
          "p",
          "hint",
          t(
            `已观察到 ${current.retry_count} 次重连事件；超时后会明确报错，可以取消。`,
            `${current.retry_count} reconnect events observed. Timeout will be reported; cancellation is available.`,
          ),
        ),
      );
  } else if (activity.service_unreachable)
    card.append(
      node(
        "p",
        "task-warning",
        t(
          "模型服务暂时无法连接，等待本次调用结束或超时报错。可取消任务。",
          "Model service is unreachable. Waiting for the request to end or time out; you can cancel.",
        ),
      ),
    );
  if (current?.phase === "retrying_connection" && current.retry_timeout_seconds)
    card.append(
      node(
        "p",
        "hint",
        t(
          `连续重连超过 ${current.retry_timeout_seconds} 秒将终止本批调用。`,
          `Continuous reconnecting is limited to ${current.retry_timeout_seconds}s per batch.`,
        ),
      ),
    );
  const reference = activity.slow_reference_seconds;
  const footer = [];
  const completed = activity.agent_completed || activity.agent_route?.completed_by_agent;
  if (activity.available && completed)
    footer.push(t("已完成", "Completed") + ": " + [
      `Laya ${activity.fast_completed ?? 0}`,
      ...Object.entries(completed).map(([id, count]) => `${agentName(activity.agent_route?.agents?.[id] || id)} ${count}`),
    ].join(" / "));
  else if (activity.available)
    footer.push(
      job.inputs?.inference === "direct"
        ? t(
            `已完成 ${job.inputs?.provider === "deepseek" ? "Flash" : "Codex"} ${activity.slow_completed} 批`,
            `Completed ${activity.slow_completed} ${job.inputs?.provider === "deepseek" ? "Flash" : "Codex"} batches`,
          )
        : t(
            `已完成 Laya ${activity.fast_completed} 批 / ${job.inputs?.provider === "deepseek" ? "DeepSeek" : "Codex"} ${activity.slow_completed} 批`,
            `Completed: Laya ${activity.fast_completed} / ${job.inputs?.provider === "deepseek" ? "DeepSeek" : "Codex"} ${activity.slow_completed} batches`,
          ),
    );
  if (reference)
    footer.push(
      t(
        `近期单批核验约 ${duration(reference)}（仅供参考）`,
        `Recent review batch ~${duration(reference)} (reference only)`,
      ),
    );
  else if (job.duration_reference)
    footer.push(
      t(
        `近期同类任务中位耗时 ${duration(job.duration_reference.median_seconds)}，并非倒计时`,
        `Recent task median ${duration(job.duration_reference.median_seconds)}, not a countdown`,
      ),
    );
  if (footer.length)
    card.append(node("p", "task-footnote", footer.join(" · ")));
  return card;
}
