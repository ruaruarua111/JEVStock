# 组件、许可和权限审查

历史组件清单记录于 2026-11-03，后续变化按日期补充；原始版本和依赖树见[组件清单](acceptance/2026-11-03/components.json)，当前依赖约束见 [pyproject.toml](../pyproject.toml)。项目内三个 Skill 说明数据、研究与模拟操作的契约。代码、模型、公告行情与云服务分别遵循其各自许可和条款。

| 组件 / 来源 | 选用与职责 | 输入 → 输出 | 许可与权限 / 风险 |
|---|---|---|---|
| [JEVDB](https://github.com/PDAIS/JEVDB) / [项目](https://www.jevdb.org/) / [论文](https://arxiv.org/html/2610.02046v1) | 0.1.0，原生语义 SQL、必要条件剪枝、批量、复用、级联 | 文档与固定谓词 → Boolean/enum/score 和统计 | MIT；Linux 原生二进制扩展，固定 wheel/DuckDB 版本；仅环回推理端点，无实盘权限 |
| [DuckDB](https://github.com/duckdb/duckdb) | 1.4.3，关系过滤与临时分析连接 | 经过时间边界的数据 → 候选和结果 | MIT；临时表每次独立，读取指定快照 |
| [Laya](https://github.com/NandhaKishorM/laya) / [multilingual checkpoint](https://huggingface.co/convaiinnovations/laya-multilingual) | 0.4.17，322M 多语种类型化快判断 | Jev systemone 请求 → 有类型答案 | Apache-2.0；checkpoint 固定到 `1720e3e3357cfe1e281542e223f8273b0890ca34`；CPU、safetensors，不执行模型仓库远程代码；未校准和长文风险需单独实测 |
| [官方 Codex CLI](https://github.com/openai/codex) / [非交互文档](https://learn.chatgpt.com/docs/non-interactive-mode) | 本次实测 CLI 0.165.0，`gpt-6.1-sol` + `max` 慢系统结构化核验，项目参数隔离 | 有序判定批次 + schema → 严格 JSON + 实际用量 | CLI Apache-2.0，模型与服务受账户条款约束；使用官方登录，远程推理消耗额度；不读取 OAuth token、不把它当 API Key |
| [AKShare](https://github.com/akfamily/akshare) | 可选，公开行情抓取暂存 | 证券/日期 → 未复权行情待核验文件 | MIT；上游接口可变、可能限流，数据再分发需另核；不调用券商 |
| [pypdf](https://github.com/py-pdf/pypdf) | 可选，公开公告 PDF 文本提取 | 指定 PDF → 文本及来源哈希 | BSD-3-Clause；仅限文件大小/页数范围，扫描件不会自动 OCR |
| [Streamlit](https://github.com/streamlit/streamlit) 1.66.1 | 本机界面与人工动作入口 | 任务表单/委托 → 证据和账户展示 | Apache-2.0；监听 127.0.0.1，遥测关闭，无公开托管 |
| [FastAPI](https://github.com/fastapi/fastapi) 0.162.0 / [Uvicorn](https://github.com/encode/uvicorn) 0.54.0 | 本地协议适配和请求限额 | 环回请求 → 推理结果或明确错误 | MIT / BSD-3-Clause；随机 bearer，不对外暴露 schema 页面 |
| [pandas](https://github.com/pandas-dev/pandas) 2.3.3 / [SQLite](https://sqlite.org/copyright.html) 3.45.1 | 表格展示 / 独立模拟账本 | 结构化记录 → 视图 / 事务状态 | BSD-3-Clause / public domain；费用使用 Decimal/整数，不用 pandas 浮点做权威记账 |
| 项目 `stock-data` / `repurchase-research` / `paper-trading` Skills | 数据、研究、模拟操作约束 | 明确输入 → 已验证输出 | 项目自编；可执行边界由应用代码实施。未复制第三方 Skill 指令包或安装到全局目录 |

补充依赖：

| 组件与来源 / 实测版本 | 职责与输入输出 | 许可、依赖和权限 |
|---|---|---|
| [PyTorch](https://github.com/pytorch/pytorch) 2.9.1+cpu | 权重/张量 → CPU 推理 | BSD-3-Clause；本地 CPU/RAM，不依赖 CUDA |
| [Transformers](https://github.com/huggingface/transformers) 4.57.6 / [HF Hub](https://github.com/huggingface/huggingface_hub) 0.36.2 / [safetensors](https://github.com/huggingface/safetensors) 0.8.0 | 分词/加载/下载 → 模型对象、文件 | Apache-2.0；下载联网，固定 checkpoint，校验 SHA256；模型目录不进 Git |
| [HTTPX](https://github.com/encode/httpx) 0.28.1 | URL/请求 → 响应 | BSD-3-Clause；推理限环回，禁用代理环境继承；可选来源下载另有域名/大小约束 |
| [Pydantic](https://github.com/pydantic/pydantic) 2.14.1 / [jsonschema](https://github.com/python-jsonschema/jsonschema) 4.26.0 | 数据/输出 → 严格类型校验 | MIT；不获取交易或网络权限 |
| [pytest](https://github.com/pytest-dev/pytest) 8.4.2 / [Ruff](https://github.com/astral-sh/ruff) 0.17.3 | 测试/源码 → 断言与静态检查 | MIT；开发依赖；测试在临时目录写账本并启动本机测试服务 |
| [Playwright](https://github.com/microsoft/playwright-python) 1.64.1 / [Chromium](https://chromium.googlesource.com/chromium/src/+/main/LICENSE) 156.0.8078.4 | 浏览器动作 → 真实截图、下载和验证记录 | Apache-2.0 / BSD 主许可及第三方许可；仅开发验收，隔离在 `.cache/`，启用浏览器沙箱；不连接证券账户 |

项目自编代码和 Skills 尚未单独授予对外开源许可，不能因为集成了 MIT/Apache 组件就推断整个项目已经以相同许可发布。第三方依赖按各自许可使用；本次不重新分发原生扩展、模型或浏览器二进制。

2026-11-03 实测边界：JEVDB、Laya、Codex、Streamlit、协议适配、模拟账本、类型验证和浏览器驱动已有执行证据。2026-11-09 真实历史案例新增 **pypdf 6.1.3（BSD-3-Clause）** 提取三份官方 PDF 全文，以及 **HTTPX 0.28.1（BSD-3-Clause）** 通过固定公开 HTTPS 地址下载腾讯/搜狐历史日线、上交所日历和发行人分红表。职责为来源文件 → 完整文本、校验后行情和哈希；依赖为 Python/Pydantic，权限只涉及公开网络读取及 `data/local/` 写入，无券商或账户凭据。源码为 `jevstock.historical`，输入来源固定，不执行下载内容；PDF 有哈希/大小/页数检查。公共数据接口可变、可失效，数据再分发权不由代码许可授予。实际复核范围见 [真实案例](real-demo.md)。

AKShare 仍是可选接口，本案例没有执行它；下载该可选依赖时速度过慢，已中止安装并采用明确记录的 HTTPX 来源适配器。不能把 AKShare 文档调研算作已验证调用。当前 Codex CLI 实测为 0.167.0，模型仍为项目限定的 `gpt-6.1-sol` / `max`。JSON/CSV 导入由本地验证测试覆盖，不表示数据来源已获授权。模型判断不授予下单权限，网页操作由用户显式触发。远程 Codex 会接收本次可见公告正文；私有数据使用前需评估此传输。

`requirements.lock.txt` 保存本机实际验证的 Python 依赖版本；官方 Codex 二进制与模型 checkpoint 另记录。模型下载后的文件哈希在 `models/laya-multilingual/jevstock-manifest.json`。运行目录、原始数据、权重和凭据均不进入 Git。

2026-11-25：默认页面改为项目自编 HTML/CSS/JavaScript 和 SVG 图表，由现有 FastAPI/Starlette 静态服务发送，经同源代理调用业务 API。没有新增浏览器运行库、远程字体或 CDN，也不复制第三方图标资产。Streamlit 保留为兼容入口。Codex 项目子进程当前配置为 `gpt-6.1-sol` / `low`，前述 `max` 为历史实测配置。

开发机使用 `oil-ui`、Anthropic `frontend-design`、`ui-ux-pro-max` 和 Web Interface Guidelines 辅助界面设计与审查，存放于开发机技能目录，不是应用运行依赖，不随项目分发。`ui-ux-pro-max` 的检索建议按研究台场景筛选，未直接采用营销站模板。Prettier 3.6.2 仅用于本次源码格式化，未增加 npm 安装或构建要求。

这里使用 Laya 是因为官方 Jev 的公开文档主要提供托管接口，未找到可直接取得的官方自托管权重。Laya 并非论文中的 Jev，不能以名称兼容或协议兼容推断质量相同。Laya 模型卡报告的过度自信和零样本能力限制已体现在默认全量慢核验设计中。

Skill 格式遵循 [Agent Skills specification](https://agentskills.io/specification)。应用使用固定路由执行实际工具，Skill 文件提供给开发/操作代理参考，不假装已经存在一个会自主选择任意工具的交易代理。

本轮增加 [cryptography](https://github.com/pyca/cryptography)（本机 50.0.2，Apache-2.0 OR BSD-3-Clause），仅用 Fernet 加密本地模型配置。密文和解密文件都排除 Git；不上传密钥。OpenAI API 由已有 httpx 调用官方 Responses 接口，独立于 CLI 认证。新增新浪备用日线和腾讯公开报价只下载到本机，保留来源、时间及摘要，不随仓库分发原始数据。

2026-11-28：项目原创代码与文档采用 [PolyForm Noncommercial 1.0.0](../LICENSE)，用于条款允许的非商业研究、学习、测试和分发；商业用途须另获授权。第三方组件和模型保留原许可，原始公告与行情的使用、存储和再分发依各来源条款处理。

2026-11-29 视频制作：Pillow 13.0.0（HPND）与 NumPy 2.5.4（BSD-3-Clause）绘制分镜与合成音频；FFmpeg／FFprobe 7.0.2 静态构建用于 H.264／AAC 编码、完整解码与音画检查，该构建采用 GPLv3，工具留在本机缓存。DeepSeek TTS／ASR 使用官方语音服务和用户配置的 API 凭据，按公开台词合成配音并定位字幕；正文、配音缓存和中间文件保存在忽略目录，交付成片、字幕与校验清单。字体由运行环境提供。
