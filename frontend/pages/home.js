import { t, node, heading, panel, badge, button, notice, busy } from "../ui.js";
import { lineChart } from "../charts.js";
import { appIcon } from "../icons.js";
import { coverageRing } from "../ui.js";

export async function render(ctx) {
  const { root, dataset: d } = ctx;
  heading(
    root,
    t("回购事件研究工作台", "Repurchase research workspace"),
    t(
      "先准备公告和行情，再用 JEVDB 核对事件，比较决策，最后模拟买卖。",
      "Prepare filings and prices, audit events with JEVDB, compare decisions, then simulate trades.",
    ),
  );
  const welcome = panel();
  welcome.classList.add("workbench-hero");
  const copy = node("div");
  copy.append(
    node("span", "eyebrow", t("当前研究对象", "Current research scope")),
    node("h2", "", d.companies.map((c) => `${c.name} ${c.symbol}`).join(" / ")),
    node(
      "p",
      "meta",
      `${d.sessions[0]} — ${d.sessions.at(-1)} · ${d.announcement_count} ${t("份公告", "filings")}`,
    ),
  );
  const actions = node("div", "actions");
  actions.append(
    button(
      t("🔍 研究这份公告资料", "🔍 Research this dataset"),
      () => ctx.go("research"),
      "primary",
    ),
    button(t("＋ 添加或更新资料", "＋ Add or update data"), () =>
      ctx.go("data", { open_import: true }),
    ),
  );
  const coverage = node("div", "coverage-summary");
  coverage.append(
    coverageRing(d.account_days.length, d.sessions.length),
    node(
      "span",
      "meta",
      t(
        `${d.account_days.length} / ${d.sessions.length} 个交易日可模拟`,
        `${d.account_days.length} / ${d.sessions.length} eligible sessions`,
      ),
    ),
  );
  welcome.append(copy, coverage, actions);
  root.append(welcome);
  const steps = node("div", "workspace-steps");
  for (const [view, title, description] of [
    [
      "data",
      t("资料库", "Data library"),
      t("导入／联网获取，检查缺项", "Import / collect and check coverage"),
    ],
    [
      "research",
      t("公告研究", "Evidence research"),
      t("JEVDB 语义配对与模型核验", "JEVDB semantic joins and model checks"),
    ],
    [
      "decisions",
      t("决策建议", "Decision rules"),
      t(
        "事件、行情和风险 → 动作／数量",
        "Events, prices and risk → actions / size",
      ),
    ],
    [
      "backtest",
      t("决策回测", "Decision backtests"),
      t(
        "比较公告加入前后的决策效果",
        "Compare decisions with / without events",
      ),
    ],
    [
      "account",
      t("模拟账户", "Paper account"),
      t(
        "人工确认委托，查看成交与持仓",
        "Confirm orders; inspect fills and positions",
      ),
    ],
  ]) {
    const card = button("", () => ctx.go(view), "workspace-step");
    card.append(
      node("span", "step-icon"),
      node("strong", "", title),
      node("small", "", description),
    );
    card.querySelector(".step-icon").append(appIcon(view, 22));
    steps.append(card);
  }
  const board = panel(),
    boardHeader = node("div", "section-heading"),
    boardBody = node("div", "market-board"),
    boardStatus = node("p", "hint");
  const refreshQuotes = button(
    t("↻ 刷新公开报价", "↻ Refresh public quotes"),
    () =>
      busy(
        refreshQuotes,
        async () =>
          drawBoard(
            await ctx.api("/market-quotes?refresh=true", { fresh: true }),
          ),
        board,
      ),
    "compact",
  );
  boardHeader.append(
    node("h2", "", t("关注公司公开报价", "Public quotes · watchlist")),
    refreshQuotes,
  );
  board.append(boardHeader, boardStatus, boardBody);
  root.append(board, steps);
  function drawBoard(data) {
    if (ctx.signal.aborted) return;
    boardBody.replaceChildren();
    boardStatus.textContent = data.quotes.length
      ? t(
          `腾讯公开报价 · ${data.stale ? "显示上次缓存，点刷新可更新" : "缓存更新于 " + data.retrieved_at.slice(0, 19).replace("T", " ")} · 各卡标注报价时间，不参与历史决策。`,
          `Tencent public quotes · ${data.stale ? "saved cache; refresh to update" : "cached " + data.retrieved_at.slice(0, 19).replace("T", " ")} · Each card shows its quote time. Isolated from historical decisions.`,
        )
      : t(
          "点击刷新获取公开报价并保存在本机。页面打开只读缓存，不等待外网；下面的历史行情来自已导入资料。",
          "Refresh to fetch public quotes into the local cache. Opening the page reads only cached data; historical prices below come from imported datasets.",
        );
    if (data.error) boardBody.append(notice(data.error, "warning"));
    for (const quote of data.quotes) {
      const card = node("article", "market-quote"),
        head = node("div", "section-heading");
      head.append(node("strong", "", quote.name), badge(quote.symbol));
      const price = node("div", "market-price"),
        color =
          quote.change_pct > 0 ? "up" : quote.change_pct < 0 ? "down" : "";
      price.append(
        node(
          "strong",
          color,
          `¥ ${Number(quote.price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`,
        ),
        badge(
          `${quote.change} · ${quote.change_pct > 0 ? "+" : ""}${quote.change_pct.toFixed(2)}%`,
          color,
        ),
      );
      card.append(
        head,
        price,
        node(
          "p",
          "meta",
          `${t("报价时间", "Quoted")} ${quote.quoted_at.slice(0, 19).replace("T", " ")}`,
        ),
        button(
          t("准备该公司资料 →", "Prepare company data →"),
          () =>
            ctx.go("data", {
              open_import: true,
              method: "collect",
              symbols: quote.symbol,
              start: new Date(
                Date.parse(quote.quoted_at.slice(0, 10)) - 30 * 86400000,
              )
                .toISOString()
                .slice(0, 10),
              end: quote.quoted_at.slice(0, 10),
            }),
          "compact quiet",
        ),
      );
      boardBody.append(card);
    }
  }
  ctx
    .api("/market-quotes", { fresh: true })
    .then(drawBoard)
    .catch((error) => (boardStatus.textContent = error.message));
  const quotes = panel(
    t("资料库中的历史行情", "Historical prices in your library"),
  );
  quotes.append(
    node(
      "p",
      "hint",
      t(
        "下列是已保存资料的最后收盘价，各卡片标注日期；不是实时行情。要获取新的公开数据，点击“添加或更新资料”。",
        "Last saved closing prices, dated on each card; these are not live quotes. Use Add or update data to collect newer public data.",
      ),
    ),
  );
  const cards = node("div", "quote-grid");
  quotes.append(cards);
  root.append(quotes);
  const all = (await ctx.api("/datasets")).datasets.filter(
    (s) => s.purpose === "research",
  );
  const sources = new Map();
  for (const item of all)
    for (const c of item.companies)
      if (
        !sources.has(c.symbol) ||
        sources.get(c.symbol).dataset.sessions.at(-1) < item.sessions.at(-1)
      )
        sources.set(c.symbol, { company: c, dataset: item });
  const entries = [...sources.values()],
    pager = node("div", "quote-pager"),
    pageLabel = node("span", "meta");
  let pageIndex = Math.min(
    ctx.draft.quotePage || 0,
    Math.max(0, Math.ceil(entries.length / 3) - 1),
  );
  const previousPage = button(
    "‹",
    () => showQuotes(pageIndex - 1),
    "icon-button compact",
  );
  previousPage.setAttribute(
    "aria-label",
    t("上一页行情", "Previous quote page"),
  );
  const nextPage = button(
    "›",
    () => showQuotes(pageIndex + 1),
    "icon-button compact",
  );
  nextPage.setAttribute("aria-label", t("下一页行情", "Next quote page"));
  pager.append(previousPage, pageLabel, nextPage);
  const quoteHeader = node("div", "section-heading");
  quoteHeader.append(quotes.querySelector("h2"), pager);
  quotes.prepend(quoteHeader);
  function showQuotes(index) {
    pageIndex = Math.max(0, Math.min(index, Math.ceil(entries.length / 3) - 1));
    ctx.draft.quotePage = pageIndex;
    cards.replaceChildren();
    previousPage.disabled = pageIndex <= 0;
    nextPage.disabled = (pageIndex + 1) * 3 >= entries.length;
    pageLabel.textContent = `${pageIndex + 1}/${Math.max(1, Math.ceil(entries.length / 3))} · ${entries.length} ${t("家公司", "companies")}`;
    for (const { company: c, dataset: source } of entries.slice(
      pageIndex * 3,
      pageIndex * 3 + 3,
    )) {
      const card = node("div", "quote-card");
      card.append(
        node("strong", "", c.name),
        node("small", "meta", c.symbol),
        node("p", "meta", t("读取已保存行情…", "Reading saved prices…")),
      );
      cards.append(card);
      ctx
        .api(`/datasets/${source.key}`)
        .then((data) => {
          if (ctx.signal.aborted || !card.isConnected) return;
          const bars = data.prices.filter((p) => p.symbol === c.symbol),
            last = bars.at(-1),
            previous = bars.at(-2);
          card.replaceChildren(node("div", "quote-identity"));
          card
            .querySelector(".quote-identity")
            .append(
              node("strong", "", c.name),
              node("small", "meta", c.symbol),
            );
          const valueBox = node("div", "quote-value");
          card.append(valueBox);
          if (last) {
            valueBox.append(
              node("div", "quote-price", `¥ ${Number(last.close).toFixed(2)}`),
            );
            if (previous) {
              const change =
                (Number(last.close) / Number(previous.close) - 1) * 100;
              valueBox.append(
                node(
                  "span",
                  change > 0 ? "up" : change < 0 ? "down" : "meta",
                  `${change > 0 ? "+" : ""}${change.toFixed(2)}%`,
                ),
              );
            }
            card.append(
              node("p", "meta", `${t("收盘", "Close")} ${last.date}`),
            );
          } else card.append(badge(t("无行情", "No prices"), "warn"));
          card.append(
            button(
              t("查看资料 →", "View data →"),
              () => ctx.openDataset(source.key, "data"),
              "compact quiet",
            ),
          );
        })
        .catch((error) => card.append(notice(error.message, "error")));
    }
  }
  showQuotes(pageIndex);
  const current = panel(
    t("当前资料的收盘价曲线", "Closing prices for the current dataset"),
  );
  root.append(current);
  const data = await ctx.api(`/datasets/${d.key}`);
  current.append(
    lineChart(
      d.companies.map((c) => ({
        name: `${c.name} ${c.symbol}`,
        points: data.prices
          .filter((p) => p.symbol === c.symbol)
          .map((p) => ({ day: p.date, value: Number(p.close) })),
      })),
      t("收盘价", "Close"),
    ),
  );
}
