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

export async function render(ctx) {
  const { root, dataset: d, draft } = ctx;
  heading(
    root,
    t("准备研究资料", "Prepare research data"),
    t(
      "先确认公告、行情和交易状态是否齐全。资料导入后自动生成公司和日期选项。",
      "Check announcements, prices and market flags. Imported data drives company and date choices.",
    ),
  );
  const info = panel(t("当前资料可用范围", "Dataset capabilities"));
  info.append(
    metrics([
      [t("公司", "Companies"), d.companies.length],
      [t("公告", "Announcements"), d.announcement_count],
      [
        t("行情记录", "Price rows"),
        Object.values(d.bar_counts).reduce((a, b) => a + b, 0),
      ],
      [t("可模拟交易日", "Eligible sessions"), d.account_days.length],
    ]),
  );
  info.append(
    table(
      [t("功能", "Capability"), t("状态", "Status"), t("说明", "Details")],
      [
        [
          t("公告研究", "Research"),
          badge(
            d.research_available
              ? t("可用", "Available")
              : t("缺公告", "No documents"),
            d.research_available ? "good" : "warn",
          ),
          t(
            "提取正文后，由 JEVDB 和模型核验事件。",
            "JEVDB and models audit the extracted text.",
          ),
        ],
        [
          t("策略与模拟", "Strategy and paper trading"),
          badge(
            d.account_days.length
              ? t("部分或全部日期可用", "Eligible dates available")
              : t("暂不可交易", "Trading unavailable"),
            d.account_days.length ? "good" : "warn",
          ),
          `${t("未核验行情", "Unreviewed rows")}: ${d.unreviewed_bars}; ${t("规则不支持日", "Unsupported rule days")}: ${d.unsupported_rule_days.length}`,
        ],
        [t("资料用途", "Purpose"), d.purpose, d.description],
      ],
    ),
  );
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
  root.append(info);
  const acquisition = panel(t("添加或补齐资料", "Add or complete data"));
  const mode = select(
    t("获取方式", "Input method"),
    "method",
    [
      ["collect", t("联网获取指定公司", "Collect selected companies")],
      ["json", t("导入完整 JSON", "Import snapshot JSON")],
      ["csv", t("导入清单与 CSV", "Import manifest and CSV")],
      ["pdf", t("导入清单与 PDF", "Import manifest and PDFs")],
      ["merge", t("合并已有资料", "Merge saved datasets")],
    ],
    draft.method || "collect",
  );
  const target = node("div");
  acquisition.append(mode, target);
  root.append(acquisition);
  const renderMethod = () => {
    const method = mode.querySelector("select").value;
    draft.method = method;
    target.replaceChildren();
    const form = node("form");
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
            result = await ctx.runJob("/collections", {
              symbols: String(values.get("symbols"))
                .split(",")
                .map((s) => s.trim()),
              start: values.get("start"),
              end: values.get("end"),
              lookback_days: Number(values.get("lookback_days")),
              warmup_sessions: Number(values.get("warmup_sessions")),
            });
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
  mode.querySelector("select").addEventListener("change", renderMethod);
  renderMethod();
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
        a.role,
      ]),
    ),
  );
  inventory.append(
    details(
      t("行情与核验字段", "Prices and review flags"),
      table(
        [
          t("日期", "Date"),
          t("证券", "Symbol"),
          t("收盘价", "Close"),
          t("公司行动", "Corporate action"),
        ],
        data.prices.map((p) => [
          p.date,
          p.symbol,
          p.close,
          p.corporate_action === null
            ? t("未知", "Unknown")
            : String(p.corporate_action),
        ]),
      ),
    ),
  );
}
