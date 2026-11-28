# JEVStock · 回购研究台

**用 JEVDB 把回购公告连接成可核验的事件，再用真实历史行情检验交易规则。**

面向个人研究者的本地股票研究与模拟交易原型。输入研究问题、股票池和截至日期，查看 JEVDB 的查询、模型判断与公告证据，然后进入模拟交易或固定规则实验。目前覆盖上海普通主板 A 股，提供上汽集团（600104）2024 年回购事件的真实历史 demo。

本轮将主流程整理为 **资料库 → 公告研究 → 决策建议 → 历史验证 → 模拟账户**：通过业务 API 导入或定向采集资料，将模型核验的事件、历史行情和风险参数组合成动作及动态数量，再做逐日对照。默认网页为 HTML/CSS/JavaScript，分区异步加载；案例、市场规则与策略参数外置，新增公司不要求修改通用业务代码。原案例和固定规则继续保留。

```text
研究问题 + 股票池 + 截至日期
  → 时间边界校验 → JEVDB 查询与快慢模型 → 事件状态、原文与调用记录
  → 人工模拟委托 / 固定规则实验 → 成交、费用、权益与回撤
```

![真实历史研究界面](docs/demo/decision-workbench/research.png)

[使用指南](docs/usage-guide.md) · [真实案例与实测结果](docs/real-demo.md) · [开发与复现](docs/development.md) · [当前实现与架构](docs/architecture.md) · [开发约束](AGENTS.md)

[项目答辩展示视频（1080p，海星女声）](docs/demo/showcase/showcase.mp4) · [中文字幕](docs/demo/showcase/showcase.srt) · [分镜与配音稿](docs/demo/showcase/storyboard.json) · [素材与检查记录](docs/demo/showcase/manifest.json)

视频基于仓库已保存的真实运行界面与记录制作，使用 DeepSeek 海星女声合成旁白，展示资料接入、公告研究、决策建议、模拟账户和历史对照；不是本次实时录屏，也没有重新运行研究模型。

女声版的[合成与校对代码](scripts/showcase/audio.py)、[画面渲染代码](scripts/showcase/render.py)和[成片检查代码](scripts/showcase/verify.py)已纳入仓库。[视频复现步骤](docs/development.md#女声展示视频复现)说明依赖、凭据配置、缓存与输出位置。

## 已实现什么

| 能力 | 实现范围 |
|---|---|
| 真实历史数据 | 下载三份官方回购公告，提取完整 PDF 正文；两家行情源交叉核对历史日线，保存来源和 SHA256 |
| 研究与证据 | 解析回购追踪需求，按证券池和截至日期限制输入；分别展示进行中、已完成、已终止、证据不足和执行失败 |
| JEVDB 计算 | 原生 DuckDB 扩展执行键剪枝、语义连接、状态核验及展示分类；导出 SQL、参数、输入范围、输出和调用统计 |
| 快慢系统 | CPU Laya 提供快判断，Codex CLI 提供慢核验；默认全部 Boolean 判断升级，保留误判和分歧 |
| 模拟交易 | 整数分账本、现金与持仓冻结、限价校验、撤单、幂等提交、T+1、费用及滑点 |
| 策略实验 | 固定持有期规则、敏感性方案、买入持有和现金基准；独立账本、逐笔决策、权益曲线和回撤 |
| 记录恢复 | 研究、账户和实验持久化；通过页面记录或含运行编号的 URL 恢复，并可导出 JSON |
| 通用资料与业务接口 | JSON／CSV／PDF＋元数据导入，选定证券池的定向采集、版本化保存和缺项检查；新增流程通过本机 8000 API 调用 |
| 事件风险决策 | 事件条件、均线、历史波动和共享仓位预算产生买卖建议；按同一账本逐日比较公告组、价格组、买入持有和现金 |

这是独立实验项目，与 JEVDB 官方没有隶属关系。模拟委托仅写入本地账本；没有接入券商或实盘交易。

## 快速开始

推荐 **WSL2 / Ubuntu 24.04、Linux x86_64、Python 3.12、至少约 4 GB 可用内存**。以下 Bash 命令均在克隆后的项目根目录执行。

先体验合成数据的软件流程：

```bash
bash scripts/bootstrap.sh
bash scripts/start.sh fixture
```

打开 **http://localhost:8501**。`fixture` 使用明确标注的合成行情、公告和测试判定器，仍加载真实 JEVDB，但不计为真实模型验收。

原启动命令现在同时启动 HTML 网页 8501、模型适配 8765 和业务 API 8000。各工作区通过接口调用后端，切页不重跑模型。想分别启动、理解每条指令执行了哪个文件，见[命令行运行清单](docs/usage-guide.md#命令行运行清单)。原 `app.py` 保留手动启动的 Streamlit 兼容入口。

运行真实公告、历史行情与模型 demo：

```bash
bash scripts/bootstrap.sh --models
.venv/bin/python -m pip install pypdf==6.1.3
.venv/bin/python scripts/prepare_real_demo.py
.venv/bin/python -m jevstock.cli doctor
bash scripts/start.sh live
```

先停止已启动的 `fixture`，再启动 `live`。慢系统需要官方 Codex CLI 和有效登录：将 CLI 加入 `PATH`，或设置 `JEVSTOCK_CODEX_BIN`。项目配置 [jevstock.toml](jevstock.toml) 默认使用 `gpt-6.1-sol` / `low`，这是当前适配器支持的最低推理档；请按账户实际支持的模型调整。仅影响项目子进程，不修改全局设置。修改后重启模型服务，真实调用消耗已登录账户额度。

首次安装会下载 CPU PyTorch、Laya 和约 647 MB 的固定版本权重。模型冷加载可能需数分钟。研究新公告前，等侧栏显示 **模型服务已连接**，点击查看详情并确认 **Laya + Codex**。读取已有报告、快速回放和模拟账户不要求模型就绪。模型文件保存在 `models/`，日志在 `runtime/`。安装需要网络，已下载文件会校验后复用。数据准备、文件位置与复验流程见[功能使用指南](docs/usage-guide.md)。

Windows PowerShell 也可从项目根目录直接运行：

```powershell
wsl -d Ubuntu-24.04 --exec bash scripts/bootstrap.sh --models
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m pip install pypdf==6.1.3
wsl -d Ubuntu-24.04 --exec .venv/bin/python scripts/prepare_real_demo.py
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m jevstock.cli doctor
./run-wsl.ps1 live
```

WSL 下载权重受限时，可在 Windows 运行 `python scripts/download_model.py`，脚本会核对固定权重的官方 SHA256。来源冲突不作为完整成功案例导入。新定向采集可保留合格公告供研究，同时列明未导入的行情；未知历史状态保持 null，并阻断相应交易。

## 试一次真实 demo

1. 打开 [上汽公告研究](http://localhost:8501/?view=research&dataset=saic-repurchase-2024)，顶部确认研究资料为上汽集团。
2. 截至日期设为 **2024-06-07**，已有报告时点 **打开已核验报告**；首次研究点 **运行实时模型研究**。应看到“实施中”，完成公告尚不可见。
3. 改为 **2024-06-14** 再打开或运行，核对「已完成」及原文；展开 **JEVDB SQL 与实际模型调用** 查看真实执行记录。6 月 13 日公告只有日期精度，按保守规则从下一交易日才可见。
4. 进入 **决策建议** 设置资金和策略，再到 **历史验证** 比较四组结果；或在 **案例演示** 选上汽第三轮，点 **运行五种固定规则** 复现原实验。买卖、数据准备及恢复步骤见 [功能使用指南](docs/usage-guide.md)。

![固定规则与基准对照](docs/demo/2026-11-09/strategies.png)

已保存的真实案例使用 19 个交易日、每组 100 股、初始现金 100,000 元。扣除费用后，公告完成后持有 2 / 3 / 4 日分别亏损 **3.74 / 21.73 / 38.72 元**。它只是一个公司、一个事件的案例，仓位约 1.4%，不能据此认定策略有效或风险很低。

快模型对两份进展公告的展示分类均与原文标签不符，慢核验后才一致。因此默认保留全量慢核验，未把未经验证的置信度阈值用于减少调用。仓库的 [演示摘要](docs/demo/2026-11-09/summary.json) 和截图来自已完成的真实运行；它们是历史证据，重新执行研究会产生新的运行记录。

## JEVDB 与快慢系统

普通 SQL 先物化截至当日 15:00 可见的公告，`jev_keys_overlap` 执行必要条件剪枝，`jev_holds` 完成计划—进展的语义连接和状态核验，`jev_choose` / `jev_score` 给出展示分类及完整度分数。缺失计划键保留候选，不用 Python 匹配替代原生语义运算。

快模型是本地 CPU **Laya multilingual 0.4.17**，固定 checkpoint；它不是论文中的官方 Jev 权重。慢模型由 **Codex CLI** 实际调用。默认升级区间 `[0, 1.000001)` 覆盖所有 Boolean 判断；当前减少慢调用主要依靠剪枝和单次查询内的重复输入复用。

每次新研究建立新的 DuckDB 连接，没有跨任务隐式推理缓存。逐日实验在可见公告未变时复用本次研究；`--research-from` 可明确选择旧实验研究做参数回放，逐日核对可见性并标明零新增模型调用。恢复已保存报告不会调用模型，页面保留原生成时间。模型失败、范围内否定和证据不足分别展示。细节见 [架构](docs/architecture.md) 和 [模型对比记录](docs/acceptance.md)。

## 检查与停止

```bash
.venv/bin/python scripts/acceptance_checks.py --output runtime/checks
.venv/bin/python scripts/review_publication.py
.venv/bin/python -m jevstock.cli stop
```

软件检查包含 pytest、Ruff、依赖一致性和 Bash 语法检查。真实模型、浏览器验收和数据刷新需要额外服务，命令见 [开发与复现](docs/development.md)。停止命令只针对本项目的模型与网页进程；也可在启动终端按 Ctrl+C。

## 仓库内容

```text
frontend/               HTML/CSS/JavaScript 网页与 SVG 图表
app.py                  原 Streamlit 兼容入口
src/jevstock/           JEVDB 研究、模型服务、行情、账本和策略
scripts/               安装、启动、导入、验收和演示导出
tests/                 单元与真实 JEVDB 扩展集成测试
data/demo/             明确标注的合成测试数据
data/evaluation/       标注样例和固定策略协议
skills/                数据、研究和模拟交易工具契约
docs/                  架构、规则、组件审查与演示截图
```

`data/local/`、`runtime/`、`models/`、`.cache/`、`.venv/` 不进入 Git。代码从自身文件位置解析项目根目录，文档使用相对路径；外部 CLI 通过 `PATH` 或显式环境变量配置。迁移目录后应重新创建虚拟环境。

## 文档、来源与限制

- [数据契约](docs/data-contract.md)、[模拟市场规则](docs/market-rules.md)、[组件来源、许可与权限](docs/components.md)。
- [数据 Skill](skills/stock-data/SKILL.md)、[研究 Skill](skills/repurchase-research/SKILL.md)、[模拟交易 Skill](skills/paper-trading/SKILL.md)。
- [JEVDB 网站](https://www.jevdb.org/)、[JEVDB 源码](https://github.com/PDAIS/JEVDB)、[Prune First, Decide Fast 论文](https://arxiv.org/html/2610.02046v1)。

尚未实现全市场事件发现、OCR、公司行动处理、盘中或部分成交、实盘交易，以及多公司样本外策略评估。真实数据验证限于上述案例；通用 AKShare 接口尚未完成联网验收。日频成交、费用和 T+1 采用明确的简化假设，见市场规则。

原始公告和行情由脚本下载到本地，不随仓库再分发。第三方代码、模型与数据的许可分别见组件审查。**本仓库自编代码尚未附加开源许可证**；公开仓库不自动授予复用许可，发布前由维护者决定许可证。
