# JEVStock · 回购事件研究与模拟交易

面向个人研究者的本地原型：**网页需求 → 时间/证券池校验 → 真实 JEVDB 查询 → 原文证据 → 人工模拟下单 → 日频撮合与账本**。范围是上海普通主板 A 股回购事件。默认公告、公司和行情均为明确标注的合成数据。

本次逐项结果、真实模型对比及浏览器证据见 [验收报告](docs/acceptance.md)。`docs/validation.*` 是旧版记录，不替代本次验收。

## WSL 启动

需要 WSL Ubuntu 24.04、Linux x86_64、Python 3.12、约 4 GB 可用内存，以及安装依赖/权重的磁盘空间。在 **Windows PowerShell 项目根目录**运行：

```powershell
wsl -d Ubuntu-24.04 --exec bash scripts/bootstrap.sh --models
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m jevstock.cli doctor
wsl -d Ubuntu-24.04 --exec bash scripts/start.sh live
```

打开 **http://localhost:8501**，保持启动终端运行。也可用 `./run-wsl.ps1 live`；在 WSL 项目目录直接用 `bash scripts/start.sh live`。网页监听本机 8501，推理服务监听 8765。

首次安装需联网下载 CPU PyTorch、Laya 和约 647 MB 权重，均放在项目 `.venv/`、`.cache/`、`models/`，无需 sudo。若 WSL 无法下载 Hugging Face 权重，可在 Windows 运行 `python scripts/download_model.py`，它固定版本并核对官方 LFS SHA256。已有权重校验后复用。

慢系统需要官方 Codex CLI 和有效登录。当前机器从 WSL 调用 Windows 原生 CLI，复用现有登录；其他机器可安装官方 CLI 并 `codex login`，或设置 `JEVSTOCK_CODEX_BIN`。`doctor` 只报告登录类型，不导出凭据。项目 [jevstock.toml](jevstock.toml) 选择 `gpt-6.1-sol` + `max`，只作用于项目子进程，不改全局配置。真实调用消耗已登录账户额度。

模型冷加载可能需要数分钟。网页先启动，侧栏显示服务状态；待“推理服务已连接”和“本地 Laya + Codex”出现后再运行研究。查看保存报告不调用模型。日志为 `runtime/ui.log`、`runtime/server-live.log`。端口占用或修改模块后出现导入错误时，先按下文停止本项目服务，再启动。

## 从新研究到一次买卖

1. 在“研究工作台”展开研究表单。侧栏账户选择“不选择账户（独立研究）”。输入 **整理 600100 的回购计划、进展和终止证据**，证券池只选 **600100 · 虚构样本甲**，截止日 **2026-10-14**，点击运行并等待。真实模式可能需几分钟。完成后下载本次 JSON。
2. 点击“查看公告原文与核验差异”，核对计划、进展、日期、来源、正文和哈希。本例包含进行中/已终止事件，保留重复来源行。快分类与 Boolean 核验不一致会提示。
3. 从 600100 证据点击“带入模拟委托”，创建账户，开始日 **2026-10-14**，初始现金 100,000 元。新账户自动选中。
4. 买入 **100 股**，限价 **11.00 元**，冻结 **1,105.01 元**。同一页面/交易日重复提交相同内容返回原订单，并更新提交确认时间；确需另一笔相同委托，先点“准备另一笔相同委托”，等草稿编号更新后提交。可先撤单，等待“已撤销”计数更新并检查资金释放。页面金额为元，导出账本为整数分。
5. 推进至 **10 月 15 日**，开盘 10.11 元加 5 bp 滑点后以 **10.12 元**成交，费用 **5.01 元**。当日可卖为 0；尝试卖出会报 T+1 错误且账本不变。
6. 推进至 **10 月 16 日**，卖出 100 股、限价 **10.00 元**，再推进至 **10 月 19 日**，以 **10.28 元**成交，费用 **5.52 元**。仅这两笔成交时，现金 **100,005.47 元**、持仓清零；盈亏仅来自虚构行情。
7. 查看费用与现金流水、导出账本。订单保存研究编号/日期/快照哈希。刷新当前地址或把含 `account`、`run` 参数的地址在新会话打开，恢复对应记录。“运行记录”可载入其他报告，包括失败报告。

日期选择框也支持键盘操作：聚焦后按 **↓** 展开选项，再选择所需日期。本机 Chromium 下鼠标首次点击可能只聚焦，实际浏览器验收使用了上述键盘路径。

选中账户后，研究日期锁定为账户回放日；独立研究其他日期前先取消账户选择。文本中的代码/日期须与表单一致。需求解析仅支持回购追踪及“只看已完成/已终止/进行中”等明确条件；超范围报错，不生成任意 SQL、不自动下单。

## JEVDB、快慢系统和结果边界

实际加载 JEVDB 0.1.0 Linux 原生扩展。普通 SQL 先物化截止当日 15:00 的可见公告，再用 `jev_keys_overlap` 剪枝、`jev_holds` 做计划—进展语义连接及状态核验，`jev_choose`/`jev_score` 提供展示用分类和完整度分数。未知计划键使用 NULL，保留候选。没有 Python 匹配替代实现。

快模型是 CPU **Laya multilingual 0.4.17**，权重固定到 `1720e3e3357cfe1e281542e223f8273b0890ca34`，并非论文里的官方 Jev 权重。慢模型为 **Codex Sol Max**。Laya 尚未在真实回购语料上校准，默认区间 `[0, 1.000001)` 使所有 Boolean 判断升级；当前减少慢调用主要依靠必要条件剪枝与相同输入复用。

每次研究新建 DuckDB 连接，无应用层推理结果缓存。JEVDB 缓存仅在单次查询内复用。页面恢复的是带生成时间的持久报告，不冒充新查询。报告包含 `input_scope`、`boundary_queries`、`configuration`、`queries`（SQL、参数、EXPLAIN、统计、输出行）、带运行编号的 `model_calls` 和证据。

界面区分匹配、范围内否定、证据不足、模型/工具失败。日期精度仅到日的公告延至下一交易日可见；未来公告、未选公司、提取失败/超长正文不会发送给模型。缺失资料不能解释为没有事件。

## 重跑验收

在 **WSL 项目目录**执行以下软件检查；这些测试使用明确的测试判定器，仍加载真实 JEVDB：

```bash
.venv/bin/python -m pytest -q --junitxml=runtime/acceptance/pytest.xml
.venv/bin/ruff check app.py src tests scripts
.venv/bin/ruff format --check app.py src tests scripts
.venv/bin/python -m pip check
bash -n scripts/start.sh
bash -n scripts/bootstrap.sh
bash -n scripts/install_models.sh
```

也可一次执行 `.venv/bin/python scripts/acceptance_checks.py`，运行以上全部检查，并把命令、输出、JUnit 和检查前后的源码 SHA256 保存到 `runtime/acceptance/`。

保持 `live` 服务运行，**依次**运行真实验收（慢服务单批串行，并发会明确报繁忙）：

```bash
.venv/bin/python scripts/acceptance_models.py --repeats 2
.venv/bin/python scripts/acceptance_browser.py
.venv/bin/python scripts/component_inventory.py
```

模型对比使用同一组 **24 个来源配对，6 正例/18 负例**，[标注文件](data/evaluation/repurchase-labels.json)在本次对比前固定，由实现代理按合成正文编写，独立于模型预测，**不是独立人工专家评测**。四组只比较相同语义连接，记录原始质量、耗时、HTTP 批次和慢判定数。重复来源与去重后输入分开计数。小样本不用于调整阈值或宣称真实语料精度。

浏览器验收需要 Playwright 和 Chromium，可额外安装：

```bash
.venv/bin/python -m pip install playwright==1.64.1
PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/ms-playwright" .venv/bin/python -m playwright install chromium
PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/ms-playwright" .venv/bin/python scripts/acceptance_browser.py
```

若浏览器报告缺少 Linux 共享库，先按 Playwright 官方依赖说明安装。本机使用项目内独立 Playwright 与 Chrome for Testing 156.0.8078.4，启用 Chromium 沙箱。脚本访问真实端口，所有研究/账户/订单操作通过网页；读取 SQLite 仅用于断言。输出在 `runtime/acceptance/`，失败也保存截图和步骤。

`fixture` 启动模式可离线验证软件流程，但**不计为真实模型验收**。命令行研究可用 `JEVSTOCK_PROFILE=live .venv/bin/python -m jevstock.cli research`；其余命令见 `--help`。

## 停止与交付

启动终端按 Ctrl+C，或在 Windows 项目目录运行：

```powershell
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m jevstock.cli stop
```

命令仅停止工作目录为本项目的模型/Streamlit 服务，不关闭其他 WSL/VS Code 任务。再次运行应返回空列表。账本 `runtime/ledger.sqlite`、报告 `runtime/runs/`、审计 `runtime/model-calls.jsonl` 不进入 Git；交付只包含经过检查的合成验收导出及截图，不含凭据、私有原始数据或权重。

## 资料和限制

- [架构](docs/architecture.md)、[数据契约](docs/data-contract.md)、[市场规则](docs/market-rules.md)、[组件许可与权限](docs/components.md)。
- [数据 Skill](skills/stock-data/SKILL.md)、[研究 Skill](skills/repurchase-research/SKILL.md)、[模拟交易 Skill](skills/paper-trading/SKILL.md)：项目内工具契约说明，权限由代码实施。
- 原论文 [Prune First, Decide Fast](https://arxiv.org/html/2610.02046v1)、[JEVDB 网站](https://www.jevdb.org/)、[源码](https://github.com/PDAIS/JEVDB)。本项目不声称复现论文的性能倍数。

尚未完成真实语料独立评测、自动全市场发现、OCR、真实源在线采集验收、公司行动处理、盘中/部分成交或实盘交易。AKShare/PDF 为可选接口。模拟费用、滑点和保守日频 T+1 的限制见市场规则。
