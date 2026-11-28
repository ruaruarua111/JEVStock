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
  field,
  cashInput,
  select,
  datePicker,
  button,
  busy,
  details,
  jsonView,
  download,
  watchForm,
  parameterFields,
  formParams,
  actionName,
  stateName,
  empty,
  money,
  pct,
  documentView,
  agentName,
  researchServiceName,
  researchCapabilityNotice,
} from "../ui.js";

async function openDocument(ctx, id) {
  const modal = document.querySelector("#evidence-dialog");
  const body = document.querySelector("#evidence-body");
  body.replaceChildren(
    node("p", "hint", t("正在读取原文…", "Loading evidence…")),
  );
  modal.showModal();
  try {
    const doc = await ctx.api(
      `/datasets/${ctx.dataset.key}/documents/${encodeURIComponent(id)}`,
    );
    documentTitle(doc.title);
    const meta = node("div", "evidence-meta");
    meta.append(
      badge(
        `${ctx.dataset.companies.find((c) => c.symbol === doc.symbol)?.name || ""} ${doc.symbol}`,
      ),
      badge(`${t("首次可见", "Available")} ${doc.available_at.slice(0, 10)}`),
    );
    const text = documentView(doc.text);
    body.replaceChildren(meta, text);
    if (doc.source_url?.startsWith("https://")) {
      const link = node("a", "button", t("打开官方 PDF", "Open official PDF"));
      link.href = doc.source_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      body.prepend(link);
    }
  } catch (error) {
    body.replaceChildren(notice(error.message, "error"));
  }
}
function documentTitle(title) {
  window.document.querySelector("#evidence-title").textContent = title;
}
function facts(ctx, result, target) {
  target.replaceChildren(
    node(
      "h2",
      "",
      result.status === "failed"
        ? t("研究失败诊断", "Research failure diagnostics")
        : t("公告核验结果", "Audited event facts"),
    ),
  );
  target.append(
    node(
      "p",
      "meta",
      `${t("研究截至日", "Research cutoff")}: ${result.as_of} · ${t("研究编号", "Research ID")}: ${result.research_id.slice(0, 10)} · ${result.profile}`,
    ),
  );
  if (result.coverage_as_of && result.coverage_as_of !== result.as_of)
    target.append(
      notice(
        t(
          `已核对 ${result.coverage_as_of} 的可见公告与 ${result.as_of} 原研究相同，沿用原结论，没有新增模型调用。`,
          `Visible evidence at ${result.coverage_as_of} matches the original ${result.as_of} research. No new model calls.`,
        ),
      ),
    );
  target.append(
    metrics([
      [
        t("JEVDB 语义查询", "JEVDB semantic queries"),
        result.semantic_query_count ?? "—",
      ],
      [t("实际模型调用", "Actual model calls"), result.model_call_count ?? "—"],
      [
        t("原研究耗时（秒）", "Original research time (s)"),
        result.elapsed_ms == null ? "—" : (result.elapsed_ms / 1000).toFixed(1),
      ],
      [t("核验服务", "Review service"), researchServiceName(result)],
    ]),
  );
  if (result.agent_route) {
    const route = result.agent_route;
    const label = result.mode === "fast" || route.attempt_count === 0
      ? t("核验池未执行", "Reviewer pool not called")
      : route.successful_calls > 0
        ? t("本次实际核验", "Actual verification")
        : route.attempt_count > 0
          ? t("核验尝试未成功", "Verification attempts unsuccessful")
          : t("核验调用状态未记录", "Verification execution not recorded");
    target.append(
      node("p", "meta", [
        label,
        researchServiceName(result, true),
        t(`尝试 ${route.attempt_count ?? 0} 次／成功 ${route.successful_calls ?? 0} 次`, `Attempts ${route.attempt_count ?? 0} / successful calls ${route.successful_calls ?? 0}`),
      ].filter(Boolean).join(" · ")),
    );
    for (const change of route.transitions || [])
      target.append(notice(
        `${agentName(change.from_agent)} → ${agentName(change.to_agent)} · ${change.reason || t("核验服务不可用", "Reviewer unavailable")}`,
        "warning",
      ));
    target.append(details(t("本次模型路线与配置", "Saved model route and configuration"), jsonView(route)));
  }
  if (result.error) target.append(notice(result.error, "error"));
  if (result.status === "failed") {
    const diagnostics = result.diagnostics || {};
    target.append(
      notice(
        t(
          "本次研究失败，以下仅供排查原因，不能作为事件事实或生成交易决策。重新运行需由你主动提交。",
          "This research failed. The records below are diagnostic only and cannot support event facts or trading decisions. A retry requires a new submission.",
        ),
        "warning",
      ),
      details(
        t("执行步骤", "Execution steps"),
        jsonView(diagnostics.steps || []),
        true,
      ),
      details(
        t("SQL 与查询记录", "SQL and query records"),
        jsonView(diagnostics.queries || []),
        true,
      ),
      details(
        t("模型调用记录", "Model call records"),
        jsonView(diagnostics.model_calls || []),
        true,
      ),
    );
    return;
  }
  if (!result.facts.length)
    target.append(
      notice(
        t(
          "该研究尚未形成可核验的事件事实。只有计划、缺少方案或模型失败，都不能当作已经执行回购。",
          "No auditable event facts were established. A plan, missing evidence or a failed model is not executed repurchase.",
        ),
        "warning",
      ),
    );
  const overview =
    result.current_events ||
    result.facts.map((f) => ({ ...f, evidence_ids: [f.update_id] }));
  if (overview.some((f) => f.state === "review"))
    target.append(
      notice(
        t(
          "“待核验”表示公告尚未可靠归属到具体回购轮次，或证据存在冲突；它不会触发买卖。先看下方未匹配公告与原文，缺原始方案时到资料库补查。模型调用失败会另外显示错误。",
          "Needs review means a filing has no reliable round assignment or has conflicting evidence. It triggers no trade. Check unmatched filings and originals below; collect the original plan if missing. Model failures appear separately.",
        ),
        "warning",
      ),
    );
  target.append(
    table(
      [
        t("证券", "Symbol"),
        t("方案", "Plan"),
        t("当前状态", "Current state"),
        t("最新证据可见日", "Latest evidence available"),
        t("已执行金额（元）", "Executed amount (CNY)"),
        t("已执行股数", "Executed shares"),
        t("依据", "Evidence"),
      ],
      overview.map((f) => [
        `${ctx.dataset.companies.find((c) => c.symbol === f.symbol)?.name || ""} ${f.symbol}`,
        (result.document_titles?.[f.plan_id] ||
          f.plan_id ||
          t("归属待定", "Round unassigned")) +
          (f.plan_evidence_ids?.length > 1
            ? t(
                `（同轮 ${f.plan_evidence_ids.length} 份方案文件）`,
                ` (${f.plan_evidence_ids.length} plan documents, same round)`,
              )
            : ""),
        badge(stateName(f.state), f.state === "review" ? "warn" : "good"),
        f.available_at.slice(0, 10),
        f.amount_fen === null ? null : money(f.amount_fen),
        f.shares,
        button(
          t("阅读最新原文", "Read latest evidence"),
          () => openDocument(ctx, f.evidence_ids[0]),
          "compact",
        ),
      ]),
    ),
  );
  target.append(
    node(
      "h3",
      "",
      t("历次披露与状态变化", "Disclosure history and state changes"),
    ),
  );
  if (overview.some((f) => f.amount_fen === null || f.shares === null))
    target.append(
      node(
        "p",
        "hint",
        t(
          "— 表示本次结构化提取尚未核验到唯一数值，不代表公告没有披露；请点原文核对。",
          "— means no unique value was verified by structured extraction, not that the filing omits it. Check the original evidence.",
        ),
      ),
    );
  const history = node("div", "evidence-cards");
  for (const f of result.facts) {
    const company =
      ctx.dataset.companies.find((c) => c.symbol === f.symbol)?.name ||
      f.symbol;
    const entry = button(
      "",
      () => {
        const modal = document.querySelector("#evidence-dialog");
        documentTitle(
          result.document_titles?.[f.update_id] ||
            t("公告证据摘录", "Evidence excerpt"),
        );
        const meta = node("div", "evidence-meta");
        meta.append(
          badge(`${company} ${f.symbol}`),
          badge(stateName(f.state), f.state === "review" ? "warn" : "good"),
          node(
            "span",
            "meta",
            `${t("首次可见", "Available")} ${f.available_at.slice(0, 10)}`,
          ),
        );
        document.querySelector("#evidence-body").replaceChildren(
          meta,
          documentView(f.evidence_quote),
          button(
            t("查看完整原文与来源", "Read full filing and source"),
            () => openDocument(ctx, f.update_id),
            "primary",
          ),
        );
        modal.showModal();
      },
      "evidence-card",
    );
    entry.append(
      node("span", "meta", f.available_at.slice(0, 10)),
      node("strong", "", `${company} · ${f.symbol}`),
      badge(stateName(f.state), f.state === "review" ? "warn" : "good"),
      node("span", "evidence-open", t("查看摘录 →", "Read excerpt →")),
    );
    history.append(entry);
  }
  target.append(history);
  if (result.pending.length)
    target.append(
      details(
        t("待核验原因", "Why review is needed"),
        table(
          [
            t("公告或检查", "Filing / check"),
            t("原因", "Reason"),
            t("数量", "Count"),
          ],
          result.pending.map((item) => [
            result.document_titles?.[item.id] ||
              result.document_titles?.[item.update_id] ||
              item.id ||
              t("配对检查", "Pair check"),
            item.reason,
            item.count ?? "—",
          ]),
        ),
        true,
      ),
    );
  target.append(
    details(t("完整结果", "Full result"), jsonView(result)),
    button(
      t("下一步：生成决策建议", "Next: generate actions"),
      () => ctx.go("decisions"),
      "primary",
    ),
  );
  const technical = node("div");
  const audit = details(
    t("JEVDB SQL 与实际模型调用", "JEVDB SQL and actual model calls"),
    technical,
  );
  let auditLoaded = false;
  audit.addEventListener("toggle", async () => {
    if (!audit.open || auditLoaded) return;
    technical.replaceChildren(
      node("p", "hint", t("正在读取原执行记录…", "Reading execution records…")),
    );
    try {
      const raw = await ctx.api(`/research-runs/${result.research_id}`);
      technical.replaceChildren(
        metrics([
          [t("语义查询数", "Semantic queries"), raw.queries?.length || 0],
          [
            t("实际模型调用", "Actual model calls"),
            raw.model_calls?.length || 0,
          ],
          [
            t("原研究耗时（秒）", "Original research time (s)"),
            (raw.elapsed_ms / 1000).toFixed(1),
          ],
        ]),
      );
      for (const query of raw.queries || [])
        technical.append(details(query.tool, node("pre", "", query.sql)));
      technical.append(
        details(
          t("调用统计和执行计划", "Call statistics and query plans"),
          jsonView({ queries: raw.queries, model_calls: raw.model_calls }),
        ),
      );
      auditLoaded = true;
    } catch (error) {
      technical.replaceChildren(notice(error.message, "error"));
    }
  });
  target.append(audit);
}
function decisions(ctx, result, target) {
  function handoff(row) {
    ctx.go("account", {
      on: result.as_of,
      cash: result.cash,
      account_id: result.account_id || "",
      prepare_new: !result.account_id,
      decision_id: result.id,
      decision_symbol: row.symbol,
      decision_dataset_key: result.dataset_key,
    });
  }
  target.replaceChildren(
    node("h2", "", t("本次建议", "Generated actions")),
    node(
      "p",
      "meta",
      `${result.as_of} · ${result.id.slice(0, 10)} · ${result.strategy_version}`,
    ),
  );
  target.append(
    node(
      "p",
      "decision-method",
      result.use_events
        ? t(
            "方法：已核验公告 → 均线趋势 → 波动风险预算 → 现金／仓位约束。以下是这次输入产生的规则建议。",
            "Method: verified events → moving-average trend → volatility risk budget → cash / position limits. These are rule-based actions for the current inputs.",
          )
        : t(
            "方法：历史行情 → 均线趋势 → 波动风险预算 → 现金／仓位约束。此次未使用公告条件。",
            "Method: prices → moving-average trend → volatility budget → cash / position limits. Event conditions are disabled.",
          ),
    ),
  );
  const method = node("div", "method-flow");
  for (const [index, label] of [
    result.use_events
      ? t("已核验公告", "Verified events")
      : t("历史行情", "Price history"),
    t("均线趋势", "Trend filter"),
    t("波动与资金约束", "Volatility and budget"),
    t("动作与整手数量", "Actions and round lots"),
  ].entries()) {
    const step = node("div");
    step.append(
      node("span", "step-number", index + 1),
      node("strong", "", label),
    );
    method.append(step);
  }
  target.append(method);
  if (result.ai_review === "deepseek")
    target.append(
      notice(
        t(
          `已启用 DeepSeek 入场复核：本次 ${result.ai_review_calls?.length || 0} 次调用。只确认或推迟规则买单，股数和限价仍由策略计算；卖出不受 AI 阻断。`,
          `DeepSeek entry review enabled: ${result.ai_review_calls?.length || 0} calls. It can confirm or defer rule-approved buys; sizing, limits and risk exits remain deterministic.`,
        ),
      ),
    );
  if (result.research_id)
    target.append(
      node(
        "p",
        "meta",
        `${t("公告来源（沿用已核验报告）", "Evidence (saved verified report)")}: ${result.research_id.slice(0, 12)}`,
      ),
      button(
        t("查看这次使用的公告研究", "Open the evidence used here"),
        () => ctx.restore({ kind: "research", id: result.research_id }),
        "compact",
      ),
    );
  target.append(
    table(
      [
        t("证券", "Symbol"),
        t("动作", "Action"),
        t("股数", "Shares"),
        t("委托限价（元）", "Limit (CNY)"),
        t("触发或未通过条件", "Reasons"),
        t("操作", "Next action"),
      ],
      result.decisions.map((r) => [
        `${ctx.dataset.companies.find((c) => c.symbol === r.symbol)?.name || ""} ${r.symbol}`,
        badge(
          actionName(r.action),
          ["buy", "sell"].includes(r.action) ? "good" : "warn",
        ),
        r.quantity,
        r.limit,
        r.reasons.join("；"),
        ["buy", "sell"].includes(r.action)
          ? button(
              t("核对委托 →", "Review order →"),
              () => handoff(r),
              "compact",
            )
          : t("无需下单", "No order"),
      ]),
    ),
  );
  for (const row of result.decisions) {
    const content = node("section", "decision-evidence");
    content.append(
      node(
        "h3",
        "",
        `${row.symbol} · ${t("这条建议的依据", "Why this action")}`,
      ),
    );
    const f = row.features;
    content.append(
      metrics([
        [t("行情截至", "Price cutoff"), f.last_input_day || result.as_of],
        [t("收盘价（元）", "Close (CNY)"), f.close || "—"],
        [t("均线（元）", "Moving average (CNY)"), f.mean?.toFixed(3) || "—"],
        [
          t("历史日波动", "Historical daily volatility"),
          f.volatility == null ? "—" : pct(f.volatility),
        ],
      ]),
    );
    const checks = node("div", "decision-checks");
    checks.append(
      badge(
        f.ready
          ? t("行情足够", "Enough price history")
          : t("行情条件未满足", "Price history not ready"),
        f.ready ? "good" : "warn",
      ),
    );
    if (f.ready)
      checks.append(
        badge(
          f.trend_pass
            ? t("趋势通过", "Trend passed")
            : t("趋势未通过", "Trend failed"),
          f.trend_pass ? "good" : "warn",
        ),
      );
    if (result.use_events)
      checks.append(
        badge(
          row.event
            ? `${t("回购状态", "Event")}: ${stateName(row.event.state)}`
            : t("无实施中的可信事件", "No verified active event"),
          row.event ? "good" : "warn",
        ),
      );
    if (row.ai_review)
      checks.append(
        badge(
          row.ai_review.allow_entry
            ? t("AI 确认规则买入", "AI confirmed rule entry")
            : t("AI 推迟买入", "AI deferred entry"),
          row.ai_review.allow_entry ? "good" : "warn",
        ),
      );
    content.append(
      checks,
      details(
        t("计算字段与原始依据", "Calculation fields and evidence"),
        jsonView({
          features: row.features,
          target_budget_fen: row.target_budget_fen,
          reserved_fen: row.reserved_fen,
          event: row.event,
          reasons: row.reasons,
          ai_review: row.ai_review,
          rule_candidate: row.rule_candidate,
        }),
      ),
    );
    target.append(content);
  }
  target.append(
    button(
      t("到模拟账户核对并提交", "Review and submit in paper account"),
      () => {
        const row = result.decisions.find((r) =>
          ["buy", "sell"].includes(r.action),
        );
        if (row) handoff(row);
        else
          ctx.toast(
            t(
              "当前建议均为持有或跳过，没有可带入的委托。",
              "All actions are hold or skip; there is no order to prefill.",
            ),
          );
      },
      "primary",
    ),
    button(t("导出建议 JSON", "Export decisions JSON"), () =>
      download(`decision-${result.id}.json`, result),
    ),
  );
}
export async function render(ctx) {
  const { root, dataset: d, draft, view } = ctx;
  const isResearch = view === "research";
  heading(
    root,
    isResearch
      ? t("核对公司回购公告", "Review company repurchase evidence")
      : t("把证据转成买卖建议", "Turn evidence into trading actions"),
    isResearch
      ? t(
          "公司发布计划、进展和结果。本页核对它们属于哪一轮，以及截至所选日期进展到哪一步。",
          "Identify each repurchase round and its progress as known on the selected date.",
        )
      : t(
          "将事件事实、历史行情和资金输入规则模型，查看动作与数量；生成建议不会自动下单。",
          "Apply event, price and risk rules to generate actions and quantities. Suggestions do not place orders.",
        ),
  );
  if (d.purpose === "evaluation")
    root.append(
      notice(
        t(
          "当前是配对评测资料，可能包含多家公司且没有行情。要看跨公司筛选效果，请打开公告配对评测。",
          "This pairing dataset may contain multiple companies and no prices. Use Pairing evaluation to inspect screening.",
        ),
        "warning",
      ),
    );
  const form = panel(
    isResearch
      ? t("研究条件", "Research conditions")
      : t("决策条件", "Decision inputs"),
  );
  const controls = node("form");
  draft.as_of ||=
    new URLSearchParams(location.search).get("as_of") || d.sessions.at(-1);
  const row = node("div", "grid");
  row.append(
    select(
      t("证券范围", "Company scope"),
      "symbols",
      [
        ...(d.companies.length > 1
          ? [["all", t("资料中的全部公司", "All companies in this dataset")]]
          : []),
        ...d.companies.map((c) => [c.symbol, `${c.name} (${c.symbol})`]),
      ],
      draft.symbols ||
        (d.companies.length === 1 ? d.companies[0].symbol : "all"),
    ),
    datePicker(
      t("历史截至日（收盘后）", "Historical cutoff (after close)"),
      "as_of",
      d.sessions,
      draft.as_of,
    ),
  );
  controls.append(
    row,
    node(
      "p",
      "hint",
      t(
        "截至日由你选择：只允许使用当时已公开的公告。公告披露时间来自数据，和这个研究边界是两件事。",
        "You choose the cutoff. Only information already available then can be used. This boundary differs from a document's disclosure date.",
      ),
    ),
  );
  const output = panel();
  output.dataset.resultKind = isResearch ? "research" : "decision";
  if (isResearch) {
    const researchWarning = researchCapabilityNotice(d);
    if (researchWarning) controls.append(researchWarning);
    const question = node("textarea");
    question.name = "request";
    question.value =
      draft.request ||
      t(
        "整理所选公司的回购计划、实际进展和结果，列出公告证据",
        "整理所选公司的回购计划、实际进展和结果，列出公告证据",
      );
    question.placeholder = t(
      "例如：整理所选公司的回购进展，列出完成或终止的证据",
      "Example: summarize repurchase progress with completion or termination evidence",
    );
    const composer = field(
      t("✎ 输入回购研究问题", "✎ Enter a repurchase research question"),
      question,
    );
    composer.classList.add("research-composer");
    composer.append(
      node(
        "p",
        "hint",
        t(
          "可编辑的问题输入区 · 支持回购方案、进展、完成与终止研究；结果附公告证据。",
          "Editable question · Research plans, progress, completion and termination with filing evidence.",
        ),
      ),
    );
    controls.append(composer);
    const actions = node("div", "actions");
    const saved = button(
      t("📂 打开已核验报告", "📂 Open verified research"),
      () =>
        busy(
          saved,
          async () => {
            const values = new FormData(controls);
            const codes =
              values.get("symbols") === "all"
                ? d.companies.map((c) => c.symbol)
                : [values.get("symbols")];
            const coverage = await ctx.api(
              `/research-coverage?dataset_key=${d.key}&as_of=${values.get("as_of")}&symbols=${codes.join(",")}`,
              { fresh: true },
            );
            if (!coverage.records.length) {
              output.replaceChildren(
                notice(
                  t(
                    "没有覆盖该时点可见公告的已核验报告。请运行一次实时模型研究，或调整截至日。",
                    "No verified report covers the visible evidence at this date. Run live research or change the cutoff.",
                  ),
                  "warning",
                ),
              );
              return;
            }
            const result = await ctx.api(
              `/research-runs/${coverage.records[0].id}/facts`,
            );
            ctx.notify("research", {
              ...result,
              coverage_as_of: values.get("as_of"),
            });
          },
          form,
        ),
    );
    const quick = button(
      t("⚡ 快速核验 · DeepSeek Flash", "⚡ Quick review · DeepSeek Flash"),
    );
    quick.type = "submit";
    quick.value = "deepseek";
    quick.className = "primary";
    const run = button(t("🔎 深度核验 · Codex", "🔎 Deep review · Codex"));
    run.type = "submit";
    run.value = "codex_deep";
    const automatic = button(t("自动级联 · Laya＋可用核验服务", "Automatic cascade · Laya + available reviewer"));
    automatic.type = "submit";
    automatic.value = "auto";
    for (const action of [quick, run, automatic])
      action.disabled = d.research_available === false;
    actions.append(quick, run, automatic, saved);
    controls.append(actions);
    controls.append(
      node(
        "p",
        "hint",
        t(
          "快速核验：Flash 直接核验。深度核验：Laya＋Codex high。自动级联：Laya 初判，按已保存的优先级选择一个 DeepSeek 或 GPT Astra max 核验服务，不可用时按设置切换。打开已有报告不调用模型。",
          "Quick: direct Flash. Deep: Laya + Codex high. Automatic: Laya first, then one DeepSeek or GPT Astra max reviewer by saved priority, with configured fallback if unavailable. Opening saved reports makes no model calls.",
        ),
      ),
    );
    const process = node("div", "research-pipeline");
    for (const [label, text] of [
      [
        t("① 限定资料", "① Scope inputs"),
        t(
          "读取已提取正文，按公司与日期限制可见公告",
          "Read extracted text within company and cutoff",
        ),
      ],
      [
        "② JEVDB",
        t(
          "SQL 键筛选、语义配对与状态核对",
          "SQL key screening, semantic joins and states",
        ),
      ],
      [
        t("③ 模型判断", "③ Model judgment"),
        t(
          "直连或 Laya 级联；自动级联只选一个核验服务，保存实际调用与切换记录",
          "Direct or Laya cascade; automatic mode selects one reviewer and saves calls and switches",
        ),
      ],
    ]) {
      const step = node("div");
      step.append(node("strong", "", label), node("span", "", text));
      process.append(step);
    }
    controls.append(process);
    controls.addEventListener("submit", (event) => {
      event.preventDefault();
      const trigger = event.submitter || quick;
      const provider = trigger.value || "deepseek";
      busy(
        trigger,
        async () => {
          const health = await ctx.api("/health", { fresh: true });
          if (
            !health.models ||
            health.models.profile !== health.profile ||
            (d.kind === "source" && health.profile !== "live")
          )
            throw new Error(
              t(
                "真实公告需要已连接的 live 模型服务。可先打开已核验报告。",
                "Source research needs connected live models. You can open a verified report first.",
              ),
            );
          if (!health.models.providers?.[provider]?.available) {
            document.querySelector("#service-button").click();
            document
              .querySelector("#service-details")
              .append(
                notice(
                  provider === "auto"
                    ? t("自动级联当前不可用。请在模型池启用核验服务，核对优先级、Laya 状态与连接配置。", "Automatic cascade is unavailable. Enable reviewers and check priority, Laya status and connection settings.") + (health.models.providers?.auto?.reason ? ` ${health.models.providers.auto.reason}` : "")
                    : provider === "deepseek"
                    ? t(
                        "请在下方 DeepSeek 配置中填写密钥并保存，再发送请求测试连接。配置立即生效，密钥只保存在本机。",
                        "Save your key in the DeepSeek form below, then test the connection. Settings take effect immediately; the key stays on this computer.",
                      )
                    : t(
                        "深度核验不可用。请检查 Codex CLI 是否在 PATH 中、是否已登录，以及 jevstock.toml 的模型配置。",
                        "Deep review is unavailable. Check Codex CLI, login and the model settings in jevstock.toml.",
                      ),
                  "warning",
                ),
              );
            return;
          }
          const values = new FormData(controls);
          await ctx.runJob("/research-runs", {
            dataset_key: d.key,
            symbols:
              values.get("symbols") === "all"
                ? d.companies.map((c) => c.symbol)
                : [values.get("symbols")],
            as_of: values.get("as_of"),
            request: values.get("request"),
            mode: "full",
            provider,
            inference: provider === "deepseek" ? "direct" : "cascade",
          });
        },
        form,
      );
    });
    if (ctx.results.research) facts(ctx, ctx.results.research, output);
    else
      empty(
        output,
        t("还没有载入研究结果", "No research loaded"),
        t(
          "已有报告几秒内打开；新公告首次核验需要模型。",
          "Open a verified report quickly, or run models for new evidence.",
        ),
      );
    ctx.subscribe("research", (result) => facts(ctx, result, output));
  } else {
    const health = await ctx.api("/configuration");
    const accounts = await ctx.api(`/accounts?dataset_key=${d.key}`);
    const accountChoice = select(
      t("资金来源", "Account source"),
      "account_id",
      [
        ["", t("独立资金计算", "Independent cash")],
        ...accounts.accounts.map((a) => [a.id, `${a.name} (${a.day})`]),
      ],
      draft.account_id || "",
    );
    const cashField = cashInput(
      t(
        "模拟资金／账户可用现金（元）",
        "Virtual cash / account available cash (CNY)",
      ),
      "cash",
      draft.cash || "100000.00",
    );
    const cashControl = cashField.querySelector("input");
    const funding = node("div", "grid");
    funding.append(accountChoice, cashField);
    controls.append(
      funding,
      select(
        t("决策方式", "Decision method"),
        "use_events",
        [
          [
            "yes",
            t(
              "公告＋均线趋势＋波动风险预算",
              "Events + moving average + volatility budget",
            ),
          ],
          ["no", t("仅行情规则（不需要模型）", "Price rules only (no models)")],
          [
            "ai",
            t(
              "公告＋行情规则＋DeepSeek 入场复核",
              "Event + price rules + DeepSeek entry review",
            ),
          ],
        ],
        draft.use_events || "yes",
      ),
      parameterFields(health.strategy, draft),
    );
    const run = button(t("生成买卖建议", "Generate actions"));
    run.type = "submit";
    run.className = "primary";
    controls.append(
      node(
        "p",
        "hint",
        t(
          "关联账户后，日期、现金与持仓跟随该账户，灰色字段不可独立修改。先推进账户才能更换账户日期。",
          "A linked account controls the date, cash and positions. Gray fields are read-only. Advance the account to change its session.",
        ),
      ),
      run,
    );
    let linkVersion = 0,
      linkedBefore = false;
    async function syncAccount() {
      const id = accountChoice.querySelector("select").value;
      const version = ++linkVersion;
      if (id && !linkedBefore)
        draft.independent_as_of =
          controls.querySelector('[name="as_of"]').value;
      run.disabled = true;
      try {
        const account = id
          ? await ctx.api(`/accounts/${id}?dataset_key=${d.key}`, {
              fresh: true,
            })
          : null;
        if (version !== linkVersion || ctx.signal.aborted) return;
        const picker = datePicker(
          t("历史截至日（收盘后）", "Historical cutoff (after close)"),
          "as_of",
          account ? [account.day] : d.sessions,
          account?.day || draft.independent_as_of || draft.as_of,
        );
        picker.querySelector("button").disabled = Boolean(account);
        row.querySelector(".date-field").replaceWith(picker);
        cashControl.disabled = Boolean(account);
        cashField
          .querySelectorAll(".cash-shortcuts button")
          .forEach((b) => (b.disabled = Boolean(account)));
        cashControl.value = account
          ? (account.available_cash / 100).toFixed(2)
          : draft.cash || "100000.00";
        linkedBefore = Boolean(account);
      } catch (error) {
        form.prepend(notice(error.message, "error"));
      } finally {
        if (version === linkVersion) run.disabled = false;
      }
    }
    accountChoice
      .querySelector("select")
      .addEventListener("change", syncAccount);
    syncAccount();
    controls.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        run,
        async () => {
          const values = new FormData(controls);
          const useEvents = values.get("use_events") !== "no";
          const symbols =
            values.get("symbols") === "all"
              ? d.companies.map((c) => c.symbol)
              : [values.get("symbols")];
          let researchId = null;
          if (useEvents) {
            // Resolve evidence by these inputs, not by whichever report another page last displayed.
            const coverage = await ctx.api(
              `/research-coverage?dataset_key=${d.key}&as_of=${values.get("as_of")}&symbols=${symbols.join(",")}`,
              { fresh: true },
            );
            researchId = coverage.records[0]?.id;
            if (!researchId)
              throw new Error(
                t(
                  "该日期和公司范围没有兼容的已核验报告。请到公告研究运行一次实时研究，或先选仅行情规则。",
                  "No verified report covers this date and company scope. Run announcement research first, or select price rules only.",
                ),
              );
          }
          const payload = {
            dataset_key: d.key,
            symbols,
            as_of: values.get("as_of"),
            params: formParams(controls, health.strategy),
            cash: cashControl.value,
            research_id: researchId,
            account_id: values.get("account_id") || null,
            use_events: useEvents,
            ai_review: values.get("use_events") === "ai" ? "deepseek" : "none",
          };
          if (payload.ai_review === "deepseek")
            await ctx.runJob("/decision-jobs", payload);
          else
            ctx.notify("decision", await ctx.post("/decision-runs", payload));
        },
        form,
      );
    });
    if (ctx.results.decision) decisions(ctx, ctx.results.decision, output);
    else
      empty(
        output,
        t("等待生成建议", "Ready to generate actions"),
        t(
          "先选日期与资金。事件方式按本次日期自动查找兼容的已核验报告，不启动模型；行情方式可独立测试。",
          "Select date and cash. Event rules find compatible saved research for this date without starting models. Price rules run independently.",
        ),
      );
    ctx.subscribe("decision", (result) => decisions(ctx, result, output));
  }
  watchForm(controls, draft);
  form.append(controls);
  root.append(form, output);
}
