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

## 公告

| 字段 | 含义 |
|---|---|
| id / symbol / role | 唯一公告标识、证券代码、plan 或 update。此原型以人工或已核验索引确定角色，不自动从全市场公告发现方案 |
| title / text | 标题与完整提取正文，段落以换行分开 |
| published_at / precision | 时间如 `2026-10-14T08:00:00+08:00`；仅日期用 `2026-10-14` 和 `day` |
| plan_keys / key_evidence | 必要计划编号和逐字对应的证据。必须是本次披露主体，不是背景提及；未知填 null |
| source_url | source 模式要求 HTTPS 原始来源；fixture 使用 fixture:// |
| extraction | complete / partial / failed；后两者进入待处理，不被当作无事件 |
| sha256 | UTF-8 提取正文的 SHA256；省略时计算，提供时验证 |

超过 7,000 字符或空正文暂不进入语义查询；Laya 适配器还检查合并上下文的 8,192 token 预算，溢出时明确报错，不静默截断。该上限已用上汽 6,123 字完整方案与两份进展公告实际验证。不能裁掉后半部分、遗漏否定或终止段落；只摘取有利段落不能改标为 complete。更长公告仍需先扩展并验证长文处理机制。

如需拉取公开 PDF，先安装 `.[data]`，为选定公告准备不含 text/source_url/extraction 的元数据 JSON，然后运行：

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

AKShare 是可选行情适配器：

```bash
.venv/bin/python -m jevstock.cli fetch-quotes --symbol 600000 \
  --start 2026-10-12 --end 2026-10-23 --output data/local/quotes-review.json
```

输出为 **待核验暂存文件**，不会直接覆盖快照或账户。使用 `adjust=''` 获取未复权数据，读取窗口前的实际成交日作为前收盘价，并把手转为股。ST、涨跌幅例外、公司行动默认阻断，需要核验后再编入快照。停牌缺行不能用未来数据填充。

公司池是显式选定的研究范围，未声称消除了幸存者偏差。固定历史可见性可以防止本软件将未来公告传入模型，但不能修复来源本身的回填、缺漏、错误时间戳或未记录的历史变更。
