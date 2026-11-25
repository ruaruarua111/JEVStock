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
  download,
  watchForm,
  parameterFields,
  formParams,
  actionName,
  stateName,
  empty,
  money,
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
    const meta = node(
      "p",
      "meta",
      `${doc.symbol} · ${t("首次可见", "Available")} ${doc.available_at}`,
    );
    const text = node("article", "document", doc.text);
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
    node("h2", "", t("公告核验结果", "Audited event facts")),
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
  if (result.error) target.append(notice(result.error, "error"));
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
        f.symbol,
        f.plan_id,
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
  for (const f of result.facts)
    target.append(
      details(
        `${f.available_at.slice(0, 10)} · ${f.symbol} · ${stateName(f.state)} · ${t("证据摘录", "Evidence excerpt")}`,
        node("article", "document", f.evidence_quote),
      ),
    );
  if (result.pending.length)
    target.append(
      details(t("待核验项", "Pending review"), jsonView(result.pending)),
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
  target.replaceChildren(
    node("h2", "", t("本次建议", "Generated actions")),
    node(
      "p",
      "meta",
      `${result.as_of} · ${result.id.slice(0, 10)} · ${result.strategy_version}`,
    ),
  );
  if (result.research_id)
    target.append(
      node(
        "p",
        "meta",
        `${t("公告研究来源（已有报告，无新增模型调用）", "Evidence source (saved report, no new model calls)")}: ${result.research_id.slice(0, 12)}`,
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
      ],
      result.decisions.map((r) => [
        r.symbol,
        badge(
          actionName(r.action),
          ["buy", "sell"].includes(r.action) ? "good" : "warn",
        ),
        r.quantity,
        r.limit,
        r.reasons.join("；"),
      ]),
    ),
  );
  for (const row of result.decisions) {
    const content = node("div");
    content.append(
      jsonView({
        features: row.features,
        target_budget_fen: row.target_budget_fen,
        reserved_fen: row.reserved_fen,
        event: row.event,
        reasons: row.reasons,
      }),
    );
    target.append(
      details(
        `${row.symbol} · ${t("行情、波动、预算与证据", "Prices, volatility, budget and evidence")}`,
        content,
      ),
    );
  }
  target.append(
    button(
      t("到模拟账户核对并提交", "Review and submit in paper account"),
      () =>
        ctx.go("account", {
          on: result.as_of,
          cash: result.cash,
          account_id: result.account_id || "",
          prepare_new: !result.account_id,
        }),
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
        ["all", t("资料中的全部公司", "All companies in this dataset")],
        ...d.companies.map((c) => [c.symbol, `${c.name} (${c.symbol})`]),
      ],
      draft.symbols || "all",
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
  if (isResearch) {
    const question = node("textarea");
    question.name = "request";
    question.value =
      draft.request ||
      t(
        "整理所选公司的回购计划、实际进展和结果，列出公告证据",
        "整理所选公司的回购计划、实际进展和结果，列出公告证据",
      );
    controls.append(details(t("研究问题", "Research question"), question));
    const actions = node("div", "actions");
    const saved = button(t("打开已核验报告", "Open verified research"), () =>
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
    const run = button(t("运行实时模型研究", "Run live model research"));
    run.type = "submit";
    run.className = "primary";
    actions.append(saved, run);
    controls.append(actions);
    controls.append(
      details(
        t(
          "点击实时研究后，具体在做什么？",
          "What happens during live research?",
        ),
        node(
          "p",
          "hint",
          t(
            "读取已经提取的公告正文 → 按截至日限制可见范围 → JEVDB 筛选并配对 → Laya 初判、Codex 逐项核验 → 保存事件和原文证据。单次 Codex 实测约 110 秒，整份研究可能数分钟；切页不会重新运行，也不会阻塞界面。",
            "Reads extracted text → applies the cutoff → JEVDB screening and pairing → Laya and Codex checks → saves facts and evidence. A Codex check currently takes about 110 seconds. Navigation remains available during the background task.",
          ),
        ),
      ),
    );
    controls.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        run,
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
    const cashField = input(
      t(
        "模拟资金／账户可用现金（元）",
        "Virtual cash / account available cash (CNY)",
      ),
      "cash",
      draft.cash || "100000.00",
      { type: "number", min: "0.01", step: "0.01" },
    );
    const cashControl = cashField.querySelector("input");
    controls.append(
      accountChoice,
      cashField,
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
          const useEvents = values.get("use_events") === "yes";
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
          const result = await ctx.post("/decision-runs", {
            dataset_key: d.key,
            symbols,
            as_of: values.get("as_of"),
            params: formParams(controls, health.strategy),
            cash: cashControl.value,
            research_id: researchId,
            account_id: values.get("account_id") || null,
            use_events: useEvents,
          });
          ctx.notify("decision", result);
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
