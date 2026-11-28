<p align="center">
  <img src="frontend/mark.svg" width="76" height="76" alt="JEVStock logo">
</p>
<h1 align="center">JEVStock · 回购研究台</h1>
<p align="center">用 JEVDB 读懂回购公告，把事件证据连接到模拟决策。</p>
<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-PolyForm%20Noncommercial-526783" alt="License: PolyForm Noncommercial 1.0.0"></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB" alt="Python 3.12">
  <img src="https://img.shields.io/badge/Runtime-Linux%20x86__64-546E7A" alt="Linux x86_64">
</p>
<p align="center">
  <a href="docs/demo/showcase/showcase.mp4"><img src="https://img.shields.io/badge/DEMO-%E8%A7%82%E7%9C%8B%E9%A1%B9%E7%9B%AE%E8%A7%86%E9%A2%91-405775?style=for-the-badge" alt="观看项目演示视频"></a>
  <a href="docs/usage-guide.md"><img src="https://img.shields.io/badge/GUIDE-%E5%8A%9F%E8%83%BD%E4%BD%BF%E7%94%A8%E6%8C%87%E5%8D%97-28786F?style=for-the-badge" alt="打开功能使用指南"></a>
</p>
<p align="center">
  <a href="#功能展示">功能截图</a> · <a href="#快速开始">快速开始</a> ·
  <a href="docs/demo/showcase/showcase.srt">中文字幕</a> · <a href="docs/architecture.md">技术架构</a>
</p>

**JEVStock 是面向 A 股回购事件的研究与模拟交易工具。** 导入或联网获取公司公告和行情，核对每轮回购的执行状态，再结合趋势、波动与资金限制生成买卖建议，用逐日回测比较公告对交易决策的影响。

当前适配**上交所普通主板 A 股**，已用于上汽集团、药明康德、海尔智家、伊利股份和贵州茅台等公司的资料研究。公司名称、地区与行业可以不同，公告、行情和账户都通过同一套数据与业务接口处理。

![JEVStock 工作台：公司资料、公开报价与功能入口](docs/demo/decision-workbench/home.png)

## 已实现的功能

| 功能 | 得到什么 |
| --- | --- |
| **资料库** | 按公司名称／代码联网获取，或导入 JSON、CSV、PDF＋元数据；保存来源、资料版本及缺项 |
| **公告研究** | 用 JEVDB 的 SQL 语义算子核对同一轮回购、实际执行与完成状态；查看原文、查询和模型调用 |
| **决策建议** | 按事件、均线趋势、历史波动、现金与仓位预算计算动作和数量；可选 AI 入场复核 |
| **决策回测** | 同一行情、费用与撮合规则下比较公告组、价格组、买入持有和现金；逐笔查看动作差异 |
| **模拟账户与记录** | 人工确认委托、撤单、逐日撮合、T+1、资金与持仓；恢复或导出研究、建议和实验 |

默认网页使用 HTML/CSS/JavaScript，分区异步加载；Python 业务 API、研究、模型与账本分层。公司、日期和策略参数由资料或输入决定。案例演示及公告配对评测提供额外的讲解与核对入口。

## 功能展示

| 公告研究：把公告整理成事件与证据 | 决策建议：查看动作、数量和计算依据 |
| --- | --- |
| <a href="docs/demo/decision-workbench/research.png"><img src="docs/demo/decision-workbench/research.png" width="440" alt="公告研究：历史截至日、回购状态与模型核验"></a> | <a href="docs/demo/decision-workbench/decisions.png"><img src="docs/demo/decision-workbench/decisions.png" width="440" alt="决策建议：事件、趋势、风险预算与买卖数量"></a> |
| **决策回测**：同条件比较权益、回撤与交易差异 | **模拟账户**：确认委托、推进交易日与查看持仓 |
| <a href="docs/demo/decision-workbench/backtest.png"><img src="docs/demo/decision-workbench/backtest.png" width="440" alt="决策回测：公告组、价格组与基准对照"></a> | <a href="docs/demo/decision-workbench/accounts.png"><img src="docs/demo/decision-workbench/accounts.png" width="440" alt="模拟账户：参考报价、委托、成交与持仓"></a> |

点击图片查看完整界面。[功能使用指南](docs/usage-guide.md)按“输入 → 操作 → 结果”说明每个步骤，并提供资料接入、证据阅读、模型配置与结果恢复的截图。

## 快速开始

### 1. 准备运行环境

推荐 **Ubuntu 24.04、Linux x86_64、Python 3.12**，完整模型模式至少预留约 4 GB 可用内存。核心 JEVDB 扩展当前面向 Linux x86_64。

| 电脑系统 | 使用方式 |
| --- | --- |
| Linux x86_64 | 直接在终端执行下方命令 |
| Windows x86_64 | 安装 WSL2／Ubuntu 24.04，在 Ubuntu 终端运行，Windows 浏览器访问网页 |
| macOS | 在 Linux x86_64 主机运行，通过 SSH 转发访问；原生 macOS／Apple Silicon 尚未适配 |

Windows 首次安装可在管理员 PowerShell 执行 `wsl --install -d Ubuntu-24.04`，重启后打开 Ubuntu 并完成用户初始化，见 [WSL 安装说明](https://learn.microsoft.com/en-us/windows/wsl/install)。以下均为 **Ubuntu Bash** 命令，使用仓库相对路径：

```bash
sudo apt update
sudo apt install -y git python3.12-venv
git clone https://github.com/ruaruarua111/JEVStock.git
cd JEVStock
```

### 2. 先体验软件流程

```bash
bash scripts/bootstrap.sh
bash scripts/start.sh fixture
```

打开 **http://localhost:8501**。`fixture` 用标明的合成资料和测试判定器演示完整流程，无需模型权重或 API 密钥。启动脚本分别运行网页 **8501**、业务 API **8000**、模型适配服务 **8765**。

### 3. 使用真实公告与模型

先在启动终端按 **Ctrl+C** 停止 `fixture`，再执行：

```bash
bash scripts/bootstrap.sh --models
.venv/bin/python scripts/prepare_real_demo.py
bash scripts/start.sh live
```

第一条安装 CPU 模型依赖并下载约 647 MB 的固定版本 Laya 权重；第二条下载并核对上汽真实公告与历史行情；第三条启动真实模式。首次模型加载需要等待，网页可先打开。

在左下角服务详情进入 **模型服务（8765）· 配置**，填写自己的 **DeepSeek API Key**，保存并点击 **发送请求测试连接**。新公告可选快速 DeepSeek 核验、Laya＋Codex 深度核验或配置后的自动级联。Codex 支持本机 CLI 登录或官方 API；云端请求使用相应账户额度。

密钥加密保存在本机，原始数据、模型和账户记录均不提交 Git。平台说明、逐终端命令及配置步骤见[运行清单](docs/usage-guide.md#命令行运行清单)和[模型配置](docs/usage-guide.md#deepseek-配置与连接测试)。

### 4. 查看状态与停止

在另一个已进入仓库的终端执行：

```bash
.venv/bin/python -m jevstock.cli doctor
.venv/bin/python -m jevstock.cli stop
```

`doctor` 检查环境和依赖，模型实际连通性在网页中测试；`stop` 停止本项目服务。也可在启动终端按 Ctrl+C。日志位于 `runtime/`，测试与开发命令见[开发与复现](docs/development.md)。

## 演示：公告如何改变决策

真实资料准备完成后，在网页顶部选择 **上汽集团（600104）**，按下表操作。首次使用需生成研究，已有记录可直接恢复。

| 步骤 | 操作与结果 |
| --- | --- |
| ① 核对事件 | 在**公告研究**分别核验 **2024-06-07** 与 **2024-06-14**：回购由“实施中”变为“已完成”；打开证据查看所属方案和完成公告 |
| ② 生成建议 | **决策建议**选择公告＋均线趋势＋波动风险预算、独立资金 **100000 元**、默认参数；**2024-06-12** 得到买入 **1200 股**、限价 **15.61 元**的建议 |
| ③ 人工执行 | 将建议带入起始日为 **6 月 12 日**的模拟账户，核对并提交；推进到 **6 月 13 日**尝试成交，继续查看可卖数量和资金 |
| ④ 比较规则 | **决策回测**选 **6 月 3—21 日**、初始资金 **10 万元**；查看权益、回撤和逐笔差异。完整研究准备及回放方式见指南 |

已保存的这次对照中，公告组净收益 **+196.93 元**，价格组 **−116.09 元**；完成公告使事件组在 6 月 14 日生成卖出建议，6 月 17 日成交。AI 复核组本次与公告组动作一致。这组结果说明该窗口中公告改变了哪些操作；其他公司、区间与参数可继续做同条件对照。

**完整输入、按钮、预期结果与截图统一在[功能使用指南](docs/usage-guide.md)。** [视频](docs/demo/showcase/showcase.mp4)按同一流程讲解；[分镜](docs/demo/showcase/storyboard.json)、[素材记录](docs/demo/showcase/manifest.json)与[视频复现步骤](docs/development.md#女声展示视频复现)供核对。更多当前结果与历史实验见[案例与验证记录](docs/real-demo.md)。

## 文档与许可

- 使用与配置：[功能使用指南](docs/usage-guide.md)；开发与接口：[技术架构](docs/architecture.md)、[开发与复现](docs/development.md)。
- 资料规范：[数据契约](docs/data-contract.md)、[模拟市场规则](docs/market-rules.md)；第三方来源：[组件与许可](docs/components.md)。
- 技术基础：[JEVDB](https://github.com/PDAIS/JEVDB) 在 SQL 查询中引入文本语义判断，供本项目核对公告归属和事件状态。

项目原创代码与文档采用 **[PolyForm Noncommercial 1.0.0](LICENSE)**：源码可供条款允许的非商业使用、修改与分发，商业用途需另获授权。这是带非商业限制的源码许可。第三方组件、模型、公告和行情继续遵循各自授权；原始公告及行情由用户下载到本地。项目面向历史研究和模拟交易。
