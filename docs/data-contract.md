# 输入数据与来源

最小完整例子为 `data/demo/snapshot.json`，可通过 `init-demo` 再生。它完全是自编的合成测试数据：证券代码只用于格式演示，不代表真实上市公司事实、真实公告或价格。

```bash
.venv/bin/python -m jevstock.cli validate data/demo/snapshot.json
.venv/bin/python -m jevstock.cli import-csv \
  --manifest data/local/manifest.json \
  --announcements data/local/announcements.csv \
  --bars data/local/bars.csv --output data/local/snapshot-reviewed.json
```

JSON 快照的必填顶层字段为 `schema_version=1`、`id`、`kind`（synthetic/source）、`description`、`source_note`、`calendar`、`companies`、`announcements` 和 `bars`。CSV 导入的 manifest 包含除 announcements/bars 以外的字段，两个 CSV 提供对应行，`plan_keys` 列是 JSON 数组或空白（未知）。`Snapshot` 拒绝额外字段、重复主键、不明证券、无效 OHLC、哈希不一致和没有证据的剪枝键。

首版通用输入增加可选字段：`disclosure_calendar` 为完整披露交易日历，须覆盖 `calendar` 且不晚于最早公告开始；`data_issues` 为当前未解决的数据缺项或失败原因；`market_data_failures` 保存行情采集网络失败的 `symbol`、原请求 `sessions`、`kind`（http/connection）及 HTTP `status`。旧资料省略日历且缺项、失败记录为空时，摘要计算保持原样，旧报告和账户仍可匹配。

合并资料后，只有对应证券的全部失败日期已补齐行情，且四项历史市场状态均已核验，才从 `data_issues` 中解除该网络缺项。`market_data_failures` 及原采集记录仍保留供追踪。行情冲突、公告缺失、分页未完成和未知错误不会自动消除；旧资料仅兼容识别采集器原有的明确 HTTP／连接失败提示。

业务接口 `/api/v1/dataset-imports` 接收 `{"snapshot": {...}}`。网页“资料库”可上传相同 JSON、CSV 资料包或 PDF。PDF 另附资料清单及带 `filename` 的元数据数组，文件名必须与选择的 PDF 一致；每条 `metadata` 包含公告字段和 `source_url`，不包含程序从原件生成的 `text`、`extraction`。原件传输不改变正文校验、页数和 25 MB 上限。损坏、未完整下载、加密或无页面的 PDF 返回可读的输入错误，不发布新资料版本；校验失败的原件不写入缓存。

网页目录的 `purpose`、`account_days`、`disabled_trade_days` 和能力统计由仓储根据资料来源、行情、缺项及市场规则生成，不写回 `Snapshot`，也不改变旧资料摘要。`research` 用于研究与行情，`evaluation` 用于专门的公告配对，`test` 是合成测试。可研究不等于可交易；不支持日期和未知状态须同时在 UI 与 API 阻断。

## 公告

| 字段 | 含义 |
|---|---|
| id / symbol / role | 唯一公告标识、证券代码、plan 或 update。上传时由元数据提供；定向采集根据标题产生候选，归属仍需语义核验，不代表全市场发现 |
| title / text | 标题与完整提取正文，段落以换行分开 |
| published_at / precision | 时间如 `2026-10-14T08:00:00+08:00`；仅日期用 `2026-10-14` 和 `day` |
| plan_keys / key_evidence | 必要计划编号和逐字对应的证据。必须是本次披露主体，不是背景提及；未知填 null |
| source_url | source 模式要求 HTTPS 原始来源；fixture 使用 fixture:// |
| extraction | complete / partial / failed；后两者进入待处理，不被当作无事件 |
| sha256 | UTF-8 提取正文的 SHA256；省略时计算，提供时验证 |

超过 7,000 字符或空正文暂不进入语义查询；Laya 适配器还检查合并上下文的 8,192 token 预算，溢出时明确报错，不静默截断。该上限已用上汽 6,123 字完整方案与两份进展公告实际验证。不能裁掉后半部分、遗漏否定或终止段落；只摘取有利段落不能改标为 complete。更长公告仍需先扩展并验证长文处理机制。

PDF 解析器随基础依赖安装。拉取公开 PDF 时，为选定公告准备不含 text/source_url/extraction 的元数据 JSON，然后运行：

```bash
.venv/bin/python -m jevstock.cli fetch-announcement \
  --url 'https://static.sse.com.cn/指定公告.pdf' \
  --metadata data/local/announcement-metadata.json \
  --output data/local/announcement-extracted.json
```

这里只接受上交所和巨潮资讯指定的 HTTPS PDF，不跟随任意重定向。原 PDF 和来源哈希保留在 `data/local/raw/`。扫描件或部分页面无法提取时会明确标记，未接 OCR；网络错误不生成替代公告。

## 行情与时间

`companies` 提供 `symbol/name/board=SSE_MAIN`。`calendar` 是核验过的有序交易日列表，不用周一至周五代替中国节假日。`bars` 包含 `symbol/date/open/high/low/close/previous_close/volume`，价格为精确到分的未复权人民币字符串，成交量单位股。

每行另有 `suspended/special_treatment/price_limit_exception/corporate_action`，用于阻断当前规则不支持的情形。应来自对应历史日核验，不能用当前公司名称猜过去是否 ST。完整真实快照的编制者对这些元数据负责，结构验证不能证明来源事实无误。

真实资料须显式提供这四个字段。未核验允许填 JSON `null`，不能省略后默认成 `false`。`null` 或不支持的状态会阻止相应交易与回测。已有同证券、同日且 OHLC、前收盘与成交量完全相同的核验资料，可复用其状态标记；单靠双源价格一致不推断这些标记。

`calendar` 只决定行情回放和撮合窗口，`disclosure_calendar` 决定日期精度公告何时首次可见。旧资料缺完整披露日历时继续兼容读取，但旧公告不能冒充窗口首日的新信号。新增资料按内容摘要存为 `data/local/snapshot-<SHA256>.json`，修改后重新导入是新版本，不覆盖原账户。

定向采集的查询、获取时间、响应哈希、排除公告和行情失败保存在 `runtime/collections/<资料摘要>.json`，原件在 `data/local/raw/`。有冲突的行情不进入快照；合格公告可保留为含 `data_issues` 的研究资料。应分别检查“可研究”“有行情”“历史状态已核验”，不能把下载结束等同于可回测。

搜狐连接失败时可用独立新浪日线与腾讯重新核对，`source_fallbacks` 保存换源、`source_failures` 保存失败请求。OHLC 必须一致；新浪成交量为股，腾讯为四舍五入的整手，按此精度换算，快照沿用整手×100 股表示。不放宽价格差异，不用单源结果，未知市场状态仍是 null。快照摘要的 `data_status` 区分完整与部分保存，日历、行情、可交易日分别统计。

事件的 `plan_evidence_ids` 保留同轮方案原件。方案公告与后续报告书必须具有相同、唯一的首次披露日才归并；修订、冲突编号或不唯一匹配不归并。`event-facts-v3` 对金额与股数分别检查全部匹配；同句多值、数值格式或单位精度无法核验时，对应字段保持 null。公开报价缓存与历史快照隔离。

AKShare 是可选行情适配器：

```bash
.venv/bin/python -m jevstock.cli fetch-quotes --symbol 600000 \
  --start 2026-10-12 --end 2026-10-23 --output data/local/quotes-review.json
```

输出为 **待核验暂存文件**，不会直接覆盖快照或账户。使用 `adjust=''` 获取未复权数据，读取窗口前的实际成交日作为前收盘价，并把手转为股。ST、涨跌幅例外、公司行动默认阻断，需要核验后再编入快照。停牌缺行不能用未来数据填充。

公司池是显式选定的研究范围，未声称消除了幸存者偏差。固定历史可见性可以防止本软件将未来公告传入模型，但不能修复来源本身的回填、缺漏、错误时间戳或未记录的历史变更。
