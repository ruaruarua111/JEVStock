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
} from "../ui.js";
import { lineChart } from "../charts.js";

export async function render(ctx) {
  const { root, dataset: d, draft } = ctx;
  heading(
    root,
    t("公司资料库", "Company data library"),
    t(
      "先确认公告、行情和交易状态是否齐全。资料导入后自动生成公司和日期选项。",
      "Check announcements, prices and market flags. Imported data drives company and date choices.",
    ),
  );
  const companyName = d.companies.map((c) => c.name).join(" / ");
  const info = panel(
    `${companyName} · ${d.companies.map((c) => c.symbol).join(" / ")}`,
  );
  info.classList.add("data-summary");
  info.append(
    metrics([
      [t("公告", "Announcements"), d.announcement_count],
      [
        t("行情记录", "Price rows"),
        Object.values(d.bar_counts).reduce((a, b) => a + b, 0),
      ],
      [
        t("已核验交易日", "Reviewed sessions"),
        `${d.account_days.length}/${d.sessions.length}`,
      ],
    ]),
  );
  const capabilities = node("div", "grid");
  for (const [title, available, text] of [
    [
      t("公告研究", "Announcement research"),
      d.research_available,
      t("核对回购轮次、执行与状态", "Audit rounds, execution and state"),
    ],
    [
      t("策略与模拟交易", "Strategy and paper trading"),
      !!d.account_days.length,
      t(
        `可用 ${d.account_days.length} 个交易日；未核验行情 ${d.unreviewed_bars} 条`,
        `${d.account_days.length} eligible sessions; ${d.unreviewed_bars} unreviewed price rows`,
      ),
    ],
  ]) {
    const item = node("div", "capability");
    const titleRow = node("div");
    titleRow.append(
      node("strong", "", title),
      badge(
        available ? t("可用", "Available") : t("缺少资料", "Missing data"),
        available ? "good" : "warn",
      ),
    );
    item.append(titleRow, node("p", "hint", text));
    capabilities.append(item);
  }
  info.append(capabilities);
  if (d.unreviewed_bars)
    info.append(
      notice(
        t(
          "行情已下载，但停牌、特殊处理、涨跌停例外或公司行动标记仍未知。可以研究公告，补齐真实核验依据后才开放交易。",
          "Prices are downloaded, but historical market flags are unknown. Research is available; trading needs reviewed evidence.",
        ),
        "warning",
      ),
    );
  for (const text of d.warnings) info.append(notice(text, "warning"));
  info.append(
    button(t("导出资料 JSON", "Export dataset JSON"), (event) =>
      busy(
        event.currentTarget,
        async () =>
          download(
            `${d.id}.json`,
            await ctx.api(`/datasets/${d.key}/snapshot`),
          ),
        info,
      ),
    ),
  );
  const acquisition = panel(t("添加或补齐资料", "Add or complete data"));
  acquisition.classList.add("import-panel");
  const modal = node("dialog", "import-dialog");
  modal.setAttribute("aria-label", t("添加或补齐资料", "Add or complete data"));
  const modalHeader = node("div", "dialog-heading");
  modalHeader.append(
    node("h2", "", t("添加或补齐资料", "Add or complete data")),
    button("×", () => modal.close(), "icon-button"),
  );
  acquisition.querySelector("h2").remove();
  modal.append(modalHeader, acquisition);
  root.append(modal);
  const mode = node("div", "input-methods");
  mode.setAttribute("role", "tablist");
  mode.setAttribute("aria-label", t("获取方式", "Input method"));
  const methods = [
    ["collect", t("🌐 联网获取", "🌐 Collect online")],
    ["json", t("📦 JSON 资料包", "📦 Snapshot JSON")],
    ["csv", t("▦ CSV 表格", "▦ CSV tables")],
    ["pdf", t("📄 PDF 公告", "📄 PDF filings")],
    ["merge", t("＋ 合并资料", "＋ Merge datasets")],
  ];
  draft.method ||= "collect";
  const target = node("div");
  target.id = `import-${d.key.slice(0, 8)}`;
  target.setAttribute("role", "tabpanel");
  acquisition.append(mode, target);
  const infoHeader = node("div", "section-heading");
  const infoActions = node("div", "actions");
  infoActions.append(info.querySelector("button"));
  infoActions.append(
    button(
      t("＋ 添加／联网获取", "＋ Add / collect data"),
      () => modal.showModal(),
      "primary",
    ),
  );
  infoHeader.append(info.querySelector("h2"), infoActions);
  info.prepend(infoHeader);
  const overview = node("div", "library-overview");
  overview.append(info);
  root.append(overview);
  const renderMethod = () => {
    const method = draft.method;
    mode.querySelectorAll("button").forEach((b) => {
      b.setAttribute("aria-selected", String(b.dataset.method === method));
    });
    target.setAttribute("aria-labelledby", `method-${method}`);
    target.replaceChildren();
    const form = node("form", "import-form");
    if (method === "collect") {
      form.append(
        input(
          t(
            "上海主板证券代码（逗号分隔）",
            "Shanghai main-board symbols, comma-separated",
          ),
          "symbols",
          draft.symbols || d.companies.map((c) => c.symbol).join(","),
          { required: true, placeholder: "60xxxx,60xxxx" },
        ),
      );
      const row = node("div", "grid");
      row.append(
        input(
          t("行情开始日期", "Price start date"),
          "start",
          draft.start || d.sessions[0],
          { type: "date", required: true },
        ),
        input(
          t("行情结束日期", "Price end date"),
          "end",
          draft.end || d.sessions.at(-1),
          { type: "date", required: true },
        ),
      );
      form.append(
        row,
        input(
          t("向前补查公告天数", "Announcement lookback days"),
          "lookback_days",
          draft.lookback_days || 60,
          { type: "number", min: "0", max: "730" },
        ),
        input(
          t("行情预热交易日数", "Warmup sessions"),
          "warmup_sessions",
          draft.warmup_sessions || 5,
          { type: "number", min: "2", max: "250" },
        ),
      );
      form.append(
        notice(
          t(
            "按证券代码查询公告目录，下载官方 PDF，并交叉核对两家行情。此步骤不调用大模型搜索；不会自动假定市场状态正常。",
            "Fetches official PDFs and cross-checks two price sources. No model search is used and unknown market flags stay unknown.",
          ),
        ),
      );
    } else if (method === "merge") {
      ctx
        .api("/datasets")
        .then((data) => {
          const options = data.datasets.map((s) => [
            s.key,
            `${s.companies.map((c) => c.name).join(" / ")} (${s.key.slice(0, 8)})`,
          ]);
          form.prepend(
            select(t("补充资料", "Additional dataset"), "right", options),
          );
        })
        .catch((error) => target.prepend(notice(error.message, "error")));
      form.append(
        notice(
          t(
            "把当前资料与补充资料合并；真实与合成数据不能混合，相同主键冲突会拒绝。",
            "Merges the current and additional dataset. Conflicting rows and mixed real/synthetic data are rejected.",
          ),
        ),
      );
    } else {
      form.append(
        input(
          method === "json"
            ? t("资料 JSON 文件", "Snapshot JSON file")
            : t("资料清单 manifest.json", "Dataset manifest.json"),
          "manifest",
          "",
          { type: "file", accept: ".json", required: true },
        ),
      );
      if (method === "csv")
        form.append(
          input(
            t("公告 announcements.csv", "announcements.csv"),
            "announcements",
            "",
            { type: "file", accept: ".csv", required: true },
          ),
          input(t("行情 bars.csv", "bars.csv"), "bars", "", {
            type: "file",
            accept: ".csv",
            required: true,
          }),
        );
      if (method === "pdf") {
        form.append(
          input(
            t(
              "PDF 元数据清单（每项含 filename、metadata）",
              "PDF metadata JSON (filename and metadata per item)",
            ),
            "metadata",
            "",
            { type: "file", accept: ".json", required: true },
          ),
          input(
            t("公告 PDF（最多 8 份）", "Announcement PDFs (up to 8)"),
            "pdfs",
            "",
            { type: "file", accept: ".pdf", multiple: true, required: true },
          ),
        );
        form.append(
          node(
            "p",
            "hint",
            t(
              "元数据要包括证券代码、披露日期精度、角色和来源链接；PDF 本身不能确定历史可见时间。",
              "Metadata must identify symbol, disclosure precision, role and source URL. A PDF alone cannot establish availability.",
            ),
          ),
        );
      }
    }
    const submit = button(
      method === "collect"
        ? t("获取并校验资料", "Collect and validate")
        : t("校验并保存资料", "Validate and save"),
    );
    submit.type = "submit";
    submit.className = "primary";
    form.append(submit);
    watchForm(form, draft);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        submit,
        async () => {
          const values = new FormData(form);
          let result;
          if (method === "collect") {
            await ctx.runJob("/collections", {
              symbols: String(values.get("symbols"))
                .split(",")
                .map((s) => s.trim()),
              start: values.get("start"),
              end: values.get("end"),
              lookback_days: Number(values.get("lookback_days")),
              warmup_sessions: Number(values.get("warmup_sessions")),
            });
            modal.close();
            return;
          } else if (method === "merge")
            result = await ctx.post("/datasets/merge", {
              left: d.key,
              right: values.get("right"),
            });
          else {
            const manifest = JSON.parse(await values.get("manifest").text());
            if (method === "json")
              result = await ctx.post("/dataset-imports", {
                snapshot: manifest,
              });
            else if (method === "csv")
              result = await ctx.post("/dataset-imports/csv", {
                manifest,
                announcements: await values.get("announcements").text(),
                bars: await values.get("bars").text(),
              });
            else {
              const metadata = JSON.parse(await values.get("metadata").text());
              const files = [];
              for (const file of values.getAll("pdfs")) {
                const item = metadata.find((m) => m.filename === file.name);
                if (!item)
                  throw new Error(
                    `${file.name}: ${t("缺少对应元数据", "missing metadata")}`,
                  );
                const bytes = new Uint8Array(await file.arrayBuffer());
                let binary = "";
                for (let i = 0; i < bytes.length; i += 16384)
                  binary += String.fromCharCode(
                    ...bytes.subarray(i, i + 16384),
                  );
                files.push({
                  metadata: item.metadata,
                  data_base64: btoa(binary),
                });
              }
              result = await ctx.post("/dataset-imports/pdf", {
                manifest,
                files,
              });
            }
          }
          ctx.toast(
            t(
              "资料已保存，可从顶部选择新版本。",
              "Dataset saved. Select the new version above.",
            ),
          );
          modal.close();
          target.append(
            details(
              t("获取与校验结果", "Collection and validation result"),
              jsonView(result),
              true,
            ),
          );
          await ctx.reload();
        },
        acquisition,
      );
    });
    target.append(form);
  };
  for (const [id, title] of methods) {
    const tab = button(title, () => {
      draft.method = id;
      renderMethod();
    });
    tab.id = `method-${id}`;
    tab.dataset.method = id;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", target.id);
    mode.append(tab);
  }
  renderMethod();
  if (draft.open_import) {
    draft.open_import = false;
    modal.showModal();
  }
  const inventory = panel(t("公告与历史行情", "Announcements and prices"));
  root.append(inventory);
  inventory.append(
    node("p", "hint", t("正在读取当前资料…", "Loading dataset…")),
  );
  const data = await ctx.api(`/datasets/${d.key}`);
  inventory.replaceChildren(
    node("h2", "", t("公告与历史行情", "Announcements and prices")),
  );
  inventory.append(
    table(
      [
        t("公司", "Company"),
        t("公告", "Announcement"),
        t("首次可见", "First available"),
        t("角色", "Role"),
      ],
      data.announcements.map((a) => [
        a.symbol,
        a.title,
        a.available_at.slice(0, 10),
        badge(
          a.role === "plan"
            ? t("回购方案", "Repurchase plan")
            : t("后续公告", "Follow-up filing"),
        ),
      ]),
    ),
  );
  const priceBox = panel(
    t("历史行情与交易条件", "Historical prices and trading eligibility"),
  );
  root.append(priceBox);
  const companyByCode = new Map(d.companies.map((c) => [c.symbol, c.name]));
  priceBox.append(
    lineChart(
      d.companies.map((c) => ({
        name: `${c.name} ${c.symbol}`,
        points: data.prices
          .filter((p) => p.symbol === c.symbol)
          .map((p) => ({ day: p.date, value: Number(p.close) })),
      })),
      t("收盘价", "Closing price"),
    ),
  );
  priceBox.append(
    table(
      [
        t("日期", "Date"),
        t("证券", "Symbol"),
        t("收盘价", "Close"),
        t("当日交易条件", "Session trading eligibility"),
      ],
      data.prices.map((p) => [
        p.date,
        `${companyByCode.get(p.symbol) || ""} ${p.symbol}`,
        node("strong", "price-value", p.close),
        badge(
          d.account_days.includes(p.date)
            ? t("可用于模拟", "Eligible")
            : t("待核验", "Needs review"),
          d.account_days.includes(p.date) ? "good" : "warn",
        ),
      ]),
    ),
  );
  priceBox.querySelector(".table-wrap")?.classList.add("price-table");
}
