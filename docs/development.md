# 开发与复现

所有 Bash 命令均在 WSL / Linux 的项目根目录执行；Windows 用户可以加 `wsl -d Ubuntu-24.04 --exec` 前缀。安装与启动见 [README](../README.md)。迁移目录后请重新创建 `.venv/`，不要搬运含旧解释器路径的虚拟环境。

## 开发约定

当前功能、模块职责和接口以[架构说明](architecture.md)为准，用户操作以[功能使用指南](usage-guide.md)为准。先明确输入、输出与验收结果，再修改实现和运行相关检查。

- **分层**：`frontend/` 展示并调用 API；`api.py`／`application.py` 编排任务；研究、策略、数据适配和账本各自维护业务逻辑。页面不另写一份决策或记账规则。
- **数据驱动**：公司、日期、案例来源和策略参数来自用户输入、资料或配置。新增支持范围内的公司通过资料接入，避免在通用代码中按公司名分支。
- **可核对**：研究保留当时可见范围、模型路线和证据；策略保留动作与数量依据；账本记录真实模拟成交。明确区分测试判定器、已保存报告和新模型请求。
- **文件管理**：更新已有指南与架构，临时运行、截图和调试产物放在被忽略的 `runtime/`。Git 保存历史，源码不另建备份；真实验证记录按日期归档。
- **提交前**：检查差异，运行与改动相关的测试；功能变更同步操作和预期结果。保留他人的未提交工作，凭据、模型、原始公告行情及用户账本留在忽略目录。

`tests/` 是项目的自动化检查，覆盖 JEVDB、时间边界、交易账本、任务隔离和网页行为，随源码保留。`skills/` 是本项目数据、研究和模拟交易的操作契约。个人助手约束可放本地 `AGENTS.md`（已忽略），团队约定维护在本节。

## 软件检查

```bash
.venv/bin/python scripts/acceptance_checks.py --output runtime/checks
.venv/bin/python scripts/review_publication.py
```

第一条执行 pytest、Ruff 检查及格式检查、`pip check` 和三份 Bash 脚本语法检查，记录命令、输出、JUnit 以及检查前后的源码 SHA256。测试使用测试判定器，并在集成测试中加载真实 JEVDB 扩展；不计作真实模型效果验证。第二条审查 Git 待交付文件中的个人路径、敏感文件、凭据特征、大文件和 Markdown 相对链接，结果保存在 `runtime/publication-review.json`。

2026-11-09 发布整理后的 [软件检查记录](demo/2026-11-09/publication-checks.json)：63 项测试通过，Ruff、依赖和 Bash 语法检查通过，检查期间源码未变化。本次没有重跑真实模型和交易浏览器；演示截图与模型结果仍标注其原执行时间。公开检查副本将本机目录前缀改为相对路径，保留原始记录哈希。

## 浏览器验收

默认网页为 `frontend/` 中的原生模块，8501 的 `web.py` 发送静态文件并代理本机 8000 API。手动启动 `python -m jevstock.cli api --profile live --port 8000` 和 `python -m jevstock.cli web --port 8501` 即可看记录和账本；新公告研究另开 `serve --profile live --port 8765`。完整环境、资料准备和指令解释见[功能使用指南](usage-guide.md#命令行运行清单)。

当前界面按指南验收，重点检查资料与结果隔离、日期灰显、后台任务切页、报告恢复、账户 T+1／幂等和深浅色图表。前端无 npm 构建步骤或 CDN 依赖。JavaScript 修改后可用 `node --check` 检查各模块；实际浏览器验收不能由语法检查替代。

已安装 Playwright 和 Chromium 时，可显式启用默认 HTML 网页的浏览器回归；它使用真实页面和本地接口替身，检查跨资料建议隔离与失败诊断恢复，不调用模型或修改用户账户。未设置浏览器路径时，普通 pytest 会跳过该项。

```bash
JEVSTOCK_BROWSER_EXECUTABLE="$PWD/.cache/browser-bin/chrome-headless-shell-linux64/chrome-headless-shell" \
  .venv/bin/python -m pytest tests/test_web.py -k browser_isolates_decisions -q
```

下列浏览器脚本用于复验 2026-11-09 的演示档案，页面选择器对应首版 Streamlit（`81a0caa`），不适用于新的 HTML 网页。在对应首版环境启动 `live`、导入真实数据后再执行；当前仓库保留的 `app.py` 也可手动以 Streamlit 启动于独立端口，避免覆盖 8501。

```bash
.venv/bin/python -m pip install playwright==1.64.1
PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/ms-playwright" .venv/bin/python -m playwright install chromium
PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/ms-playwright" .venv/bin/python scripts/acceptance_browser.py --case saic --output runtime/real-demo/browser-final
PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/ms-playwright" .venv/bin/python scripts/verify_strategy_browser.py
```

脚本访问实际端口，在网页新建研究、查看证据、创建账户、下单、撤单和恢复记录。最后一条使用上一条产生的研究，在网页重新执行策略实验。一次只运行一个模型任务；慢服务按批串行。若 Chromium 缺少共享库，按 Playwright 的依赖提示安装后重试；不要关闭浏览器沙箱。

脚本优先使用项目 `.cache/browser-bin/` 中已存在的独立 Chromium，否则使用 Playwright 的标准浏览器安装位置。失败会保存截图与运行记录。只需要合成流程时，可省略 `--case saic` 并使用 `fixture`；这不验证真实模型。

## 命令行研究、策略和模型对比

```bash
JEVSTOCK_PROFILE=live .venv/bin/python -m jevstock.cli research \
  --snapshot data/local/saic-repurchase-2024.json --symbols 600104 --as-of 2024-06-14
# 将 run-id 替换为上一步输出的运行编号
.venv/bin/python scripts/backtest_real_demo.py --research runtime/runs/run-id.json
.venv/bin/python scripts/acceptance_models.py --repeats 2
.venv/bin/python scripts/component_inventory.py
```

命令行研究会输出运行编号，也可以把对应的 `runtime/runs/` 报告路径传给 `backtest_real_demo.py --research`。CLI 参数见 `python -m jevstock.cli --help`。模型对比使用 [24 个配对的合成标注集](../data/evaluation/repurchase-labels.json)，对相同语义连接比较仅慢、仅快、全量慢核验以及剪枝后的级联，记录质量、耗时和调用数量。标签由实现者按正文编写，不是独立专家评测，不可据此校准真实公告阈值。

每次新研究建立新 DuckDB 连接，JEVDB 在单次查询内复用重复输入。新历史实验对相同可见集合复用本次研究；用户可用 `--research-from` 明确沿用旧研究做参数回放，检查日期与覆盖并记录零新增调用。不会跨实验隐式替换结果。

新 CLI 研究推荐 `research --dataset ... --profile live --wait --output ...`，与网页共用业务队列；旧 `--snapshot` 直连入口保留。Codex 默认 `low`，修改后重启模型服务，详情和已实测命令见使用指南。

### 评测真实公告的归属决策

按[使用指南](usage-guide.md)准备两组真实公告后，在项目根目录运行以下命令。默认使用该组已登记的最晚截止日，也可以用 `--as-of` 指定其中一个已登记日期。

```bash
.venv/bin/python -m jevstock.cli audit-decisions --study multi-issuer-2024 --output runtime/decisions-multi-issuer.json
.venv/bin/python -m jevstock.cli audit-decisions --study haier-2025-2026 --output runtime/decisions-haier.json
```

同一截止日的三种规则共用 JEVDB 计算的同公司、时间顺序候选。比较最近披露日的唯一方案、正文引用编号，以及缺少编号时加查结构化的首次披露日。首披日须指向唯一可见方案，日期冲突、编号待核验或有多个方案时保留为待核验。

报告按更新公告计正确、错配、待核验和自动覆盖率，保存每次选择的公告、依据和快照校验值。海尔智家 2026-03-30 的三条更新中，最近方案有一次错配，编号规则确认一条，加入首次披露日后确认两条，其余一条待核验。

## 刷新数据与导出演示

```bash
.venv/bin/python scripts/prepare_real_demo.py --refresh
.venv/bin/python scripts/acceptance_checks.py --output runtime/real-demo/checks-final
.venv/bin/python scripts/export_demo.py --output docs/demo/my-run
```

刷新会重新请求来源并校验固定公告哈希、两源日线、前收盘和交易日；失败时保留诊断。原始数据位于被忽略的 `data/local/`。

导出脚本需要前述真实浏览器、策略浏览器和软件检查记录均成功，且研究编号一致。它仅复制三张界面截图并生成测量摘要及来源文件哈希，不发布原始行情响应、公告全文、完整账本或本机路径。导出不是重新推理，摘要保留原始执行时间。发布前仍应查看截图，确认它们属于准备公开的演示。

`docs/acceptance/` 保存按日期归档的原始检查与最终浏览器记录；旧控件定位失败的重复调试截图已清理。当前结果和各轮历史证据统一从[案例与验证记录](real-demo.md)进入，历史计数与源码哈希对应各自的执行日期。

## 女声展示视频复现

当前成片约 **4 分 48 秒**，包括 11 个章节、33 段字幕。旁白按“功能作用 → 用户操作 → 示例结果”组织，画面与字幕跟随语音句界延长。修改台词后依次执行合成、对齐、预览与成片检查，再替换原交付文件。

展示视频只使用仓库已有的实测截图、[分镜配音稿](demo/showcase/storyboard.json)和历史结果。生成代码在 [`scripts/showcase/`](../scripts/showcase/)，只保留 DeepSeek `stella`（海星女声）流程；它不调用研究、决策或交易接口。

使用 Python 3.11 或以上版本，安装项目的视频可选依赖，并让 `ffmpeg`、`ffprobe` 可从 `PATH` 运行。Windows 默认寻找系统微软雅黑，Linux 默认寻找 Noto Sans CJK；也可用渲染命令的 `--font`、`--bold-font` 指定有中文字符的字体文件。字体和 FFmpeg 由运行环境提供，不打包进仓库。

```bash
python -m pip install -e '.[video,dev]'
python scripts/showcase/audio.py synth
python scripts/showcase/audio.py align
python scripts/showcase/render.py
python scripts/showcase/verify.py \
  --video runtime/showcase-video/showcase.mp4 \
  --subtitle runtime/showcase-video/showcase.srt --frames
```

`synth` 使用 `DEEPSEEK_API_KEY` 环境变量或项目已有的本地加密配置，按完整镜头生成旁白，保留原生语速；`align` 将生成的旁白上传 DeepSeek ASR，结合静音段确定句界。这两条命令会请求官方语音服务并使用相应账户额度，不会打印密钥。ASR 转写仅用于校对和句界定位，字幕保留人工审定的原稿；日期、金额、股数仍须对照原记录。合成文档见 [DeepSeek TTS](https://api-docs.deepseek.com/zh-cn/guides/tts/)，识别文档见 [DeepSeek ASR](https://api-docs.deepseek.com/zh-cn/guides/asr/)。

默认工作目录为被忽略的 `runtime/showcase-video/`：`deepseek-audio/stella/` 保存语音及校对缓存，`deepseek-stella-alignment.json` 保存对齐记录，`timeline.json`、`showcase.srt` 和 `showcase.mp4` 是时间轴、字幕和成片。缓存绑定文本、音色及音频哈希；只有一致时才复用。两条音频命令可加 `--offline` 禁止请求网络，不完整或失效的缓存会报错。渲染只读取本地材料；`--preview-only` 先输出全部镜头预览。

新输出不会自动覆盖 `docs/demo/showcase/` 的已审定成片。核对音色、字幕、关键事实和抽帧后，才更新交付文件及其哈希清单。由于语音服务与字体环境可能变化，重新合成不保证产生相同音频字节或相同时长。查看当前交付的媒体和历史素材校验：

```bash
python scripts/showcase/verify.py --manifest docs/demo/showcase/manifest.json --frames
python -m pytest --noconftest tests/test_showcase.py -q
```

第二条只执行视频工具的离线检查，不加载研究模型或业务测试环境。生成代码、分镜和媒体检查不能替代新的策略效果验证。

## 路径与 GitHub 发布

运行路径由项目文件位置推导，不依赖开发者的磁盘、用户名或项目文件夹名称。文档链接相对于所在文档。外部 CLI 通过 `PATH` 或 `JEVSTOCK_CODEX_BIN` 配置；服务 URL、数据来源 URL、Linux 系统路径不应改成项目相对路径。运行时日志可能包含实际绝对路径，属于本地诊断，不进入 Git。

建议仓库名称 **`jevstock`**，展示名称 **JEVStock · 回购研究台**。GitHub 简介可用：

> Auditable A-share buyback research and paper trading with JEVDB, a fast/slow model cascade, and reproducible historical demos.

上传前运行软件检查和发布审查，查看 `git status` 与 `git diff --check`。提交代码、文档、合成样例和经检查的演示摘要/截图；保留 `.env`、账户凭据、权重、原始公告/行情和运行账本在忽略目录中，不使用 `git add -f`。

项目原创代码与文档采用 [PolyForm Noncommercial 1.0.0](../LICENSE)，商业用途须另获授权。第三方代码、模型与数据的许可见[组件与许可](components.md)。
