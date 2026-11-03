# 设计与作业要求对应

目标用户是需要复盘公司公告的个人研究者和课程演示者。核心问题是把同一公司的不同回购方案、进展、完成和终止公告对应起来，并在当时可见的信息下体验一次人工决策和模拟交易。界面以任务、证据与账户为中心，不提供无限制股票聊天。

## 一条核心工作流

1. 选择数据快照和账户回放日，输入“整理所选公司的回购进展”以及证券池。
2. `compile_task` 检查需求、证券、日期和支持的固定意图；与表单冲突时返回明确错误，不让模型生成 SQL。
3. `snapshot.visible_at` 选择截至上海时间 15:00 的已发布公告。精度仅到日的公告下一个交易日才可见。不可见公告不进入分析连接，也不会传给模型。
4. DuckDB 普通过滤先物化 `plan_candidates` 和 `update_candidates`，再执行原生 JEVDB 语义连接。用证券代码列表及核验过的计划编号列表作为必要条件。未知编号为 SQL NULL，保留候选。
5. `jev_holds` 判断两份文档是否对应；JEVDB 自己完成索引候选生成、查询内复用、批请求与不确定区间升级。之后用三个 Boolean 谓词核验状态；相互冲突或均无证据时待核验。原文及段落号由数据层提供，不由模型编造。
6. `jev_choose` 提供展示分类，`jev_score` 评价证据完整度。两者不自动升级，也不是收益概率；不能覆盖 Boolean 核验结果。
7. 用户从证据页把代码带入模拟委托，手动选择方向、数量、限价。账本接受并冻结资金/证券；下一交易日开盘撮合，再更新现金、持仓、盈亏和净值。

```mermaid
flowchart LR
    U[需求与历史时点] --> T[受限任务编译]
    T --> D[可见公告快照]
    D --> J[JEVDB 原生 SQL]
    J --> K[必要条件剪枝与查询内复用]
    K --> F[本地 Laya 类型化判断]
    F --> C{JEVDB 阈值区间}
    C -->|需核验| S[本地适配器 → 官方 Codex CLI]
    C -->|可直接决定| R[事件与原文证据]
    S --> R
    R --> M[用户手动模拟委托]
    M --> L[SQLite 事务账本]
    L --> P[现金 持仓 净值]
```

## 真实 JEVDB 集成

JEVDB 0.1.0 是 DuckDB 1.4.3 的 Linux x86_64 原生扩展，使用发布 wheel，未改写扩展或以 Python UDF 代替。`research.py` 中有实际 `jev_holds`、`jev_keys_overlap`、`jev_choose`、`jev_score` 调用。诊断页保存原生 `JEV_INDEXED_SEMANTIC_JOIN` 查询计划。

快系统说 Jev 的 `/v1/systemone` 协议，但本地权重是独立项目 Laya multilingual，不是官方 Jev 权重。论文的官方 Jev/Flash 数字不适用于本实现。

慢系统 `/v1/chat/completions` 接收 JEVDB 的严格 schema 和有序 items，使用官方 `codex exec --output-schema --json --ephemeral --sandbox read-only`，校验类型、数量及顺序，返回 JEVDB 所需结构。并发为 1、批量 4、超时有界。禁止工具调用的提示、只读执行环境和返回审计共同约束分类用途，Skill 文本本身不是沙箱。

本机已验证可由 WSL 调用 Windows 安装的官方 Codex 原生可执行文件；路径用 `wslpath` 转换，登录继续由官方 CLI 管理，不读取或复制 auth.json。也支持 Linux CLI 或显式 `JEVSTOCK_CODEX_BIN`。`--ignore-user-config` 隔离全局 MCP 和项目定制。按用户对本任务的选择，`jevstock.toml` 固定 `gpt-6.1-sol` 与 `max`，通过单次 CLI 参数传入，不修改全局配置。`JEVSTOCK_CODEX_MODEL/JEVSTOCK_CODEX_EFFORT` 是本应用的可选环境覆盖。

Laya 已公开说明未经场景校准、可能过度自信。真实模式默认 `low=0, high=1.000001`：所有 Boolean 判断，包括概率恰好等于 1 的情况，都升级核验。该阈值范围由此版本 JEVDB 支持。此模式先验证集成和剪枝收益，不承诺快模型独立判定的质量或延迟改善。

Laya 固定 checkpoint 和运行时，CPU 推理，最大上下文 8192。JEVDB 的 pack/star 会把正文放在问题结构中；Laya 原生 question head 默认只有 256 token。适配层无损地将正文移到逐项 state，再用共享短谓词批量推理，保留原问题 ID 和顺序，并检查 state、条件及选项的实际 token 预算。超过文档范围限制、提取不完整、模型报告截断或输出错误均显式失败/待核验，不设 `on_error=reject`。原文仍会在 live 模式下作为 Codex 输入发送给 CLI 的服务提供方。

## 存储与边界

- `data/demo/`：自编合成快照，可复现，可提交；不映射真实公司事实。
- `data/local/`：本地导入公告、行情及原文件，忽略 Git。来源代码许可不等于数据再分发权。
- DuckDB：每次研究独立连接和临时表，承担语义分析。
- SQLite：模拟账户 ACID 账本；`BEGIN IMMEDIATE` 序列化写入，订单/推进分别幂等。用分计价，避免浮点财务误差。
- `runtime/runs/`：原子写入报告，含源快照 SHA256、实际可见原文、排除原因、物化 SQL/参数、语义 SQL/输出、EXPLAIN 和每阶段统计。
- `runtime/model-calls.jsonl`：记录运行编号、模式、模型、耗时、条数、实际用量、类型化答案和请求哈希，不记录访问令牌或原文；按带运行编号的环回端点关联，避免靠时间窗口推测归属。
- 研究和账户编号保存到网页 URL；刷新/新会话恢复相应持久记录，未指定报告时仅恢复同快照/模式/账户时点下的完整研究。错误报告也能用书签或运行记录找回。
- 订单保存研究出处；相同页面/交易日的同一表单使用稳定幂等键。修改订单参数或显式准备新委托才能成为新请求。
- 每个账户绑定数据快照和规则版本。换源或换规则必须创建新账户，避免静默改写历史。

模拟账户与推理服务没有互相调用交易的接口。LLM 没有订单函数、数据库写权限或实盘经纪商连接。服务监听环回地址，推理请求需要本地随机令牌，正文有大小上限。

## 实验与评价

四组对照在相同快照、证券池、截止时间和语义连接上运行：Codex-only、Laya-only、Laya→Codex、必要条件剪枝+级联。每次新建 DuckDB 连接，不跨查询缓存结果。报告逐次记录原生请求数、判定对数、缓存复用、升级条数、索引访问次数及端到端耗时。索引 posting visits 不等于实际模型判定对数。

实验排除所有配置的展示 enrichment；首次调用不冒充冷启动，模型加载时间需另计，重复运行单独列出。与慢模型一致率不是人工真值准确率，合成判定器的结果也不能作为 Laya 的准确率。

本次增加了 [固定标注](../data/evaluation/repurchase-labels.json) 与 `acceptance_models.py`：对同一组完整来源配对，以真实 JEVDB/Laya/Codex 分别运行四组两次，记录原始判断和经过公司/时间不变量过滤后的指标。参考标注由实现代理按合成原文事先编写，不使用慢模型输出当真值，也不冒充独立人工专家评测。实际数据和限制见 [本次验收](acceptance.md)。

`experiments.calibrate` 按回购计划划分校准/测试组，拒绝同组泄漏，报告错误拒绝率、错误接受率与升级比例。每个集合正负类至少各 20 例才可进入阈值复核；小样本不会自动启用窄阈值。真实中文公告的人工标注集仍需用户整理，本项目不伪造这一验证。

可先用真实服务采集 `jev_probability` 原生输出，再补人工真值和分组：

```bash
JEVSTOCK_PROFILE=live .venv/bin/python -m jevstock.cli probabilities \
  --snapshot data/local/snapshot-reviewed.json --as-of 2026-10-23 \
  --output runtime/annotations.jsonl
.venv/bin/python -m jevstock.cli calibrate \
  --observations runtime/annotations-labeled.jsonl --output runtime/calibration.json
```

每行包含 `plan_group/probability/condition/model_revision` 与原文。人工补 `split=calibration|test`、Boolean `truth` 和 `evidence`。合成数据、未标注数据、模型/谓词版本混用及分组泄漏不能成为可用的真实质量证明。校准报告不会自动改变生产阈值。

验收通过原生扩展集成测试、协议类型与错误测试、历史可见性检查、完整研究交易流程、事务回滚、T+1、费用及幂等验证，并用 Streamlit 的实际页面状态测试检查交互。
