# 多公司真实公告评测

上汽单案例的两个候选都是真配对。新案例加入药明康德的两轮回购，形成跨公司、同公司不同轮次、同方案更新三种公告对。课上先指出可能错在哪一格，再演示 JEVDB 筛选保留了哪些格。

现场操作、命令实录、页面截图与矢量图见 [V1.1 与 V1.2 操作图解](pair-evaluation-walkthrough.md)。

## 版本路线

| 版本 | 交付 | 验收效果 |
| --- | --- | --- |
| V1 `saic-demo-v1` | 单个真实案例的两个截至日、四组对照与模拟回放 | 能恢复真实结果并逐份核对公告 |
| V1.1 `saic-demo-v1.1` | 固定真实来源、正文哈希、沪市日历与原文核对标注，由命令生成独立评测快照 | 9 月 27 日和 9 月 30 日分别得到 15 对和 18 对候选，新增完成公告从后一天进入评测 |
| V1.2 `saic-demo-v1.2` | 调用 JEVDB 的筛选算子，按公司和方案编号逐层检查，展示矩阵、误筛、耗时与明细 | 从任一公告对追溯去留依据，切换日期可复算整张矩阵，下载本次报告 |
| 后续 | 增加含模糊引用、终止、方案变更的未参与设计样本，再分组评测模型 | 核对漏配、错配、慢调用次数和重复耗时，积累证据后再讨论阈值 |

## 样本与标注

- 上汽集团第三轮使用原演示的三份公告。保留当前项目的编号缺失处理，方案和更新照常进入候选。参见[原版真实记录](real-demo.md)。
- 药明康德第二轮取方案、5 月进展和实施结果，进展和结果都回指 3 月的方案公告 `2024-021`。原文见[方案](https://static.cninfo.com.cn/finalpage/2024-03-09/1219267102.PDF)、[进展](https://static.cninfo.com.cn/finalpage/2024-05-07/1219984429.PDF)、[实施结果](https://static.cninfo.com.cn/finalpage/2024-05-24/1220144880.PDF)。
- 药明康德第三轮取方案、首次实施进展和实施结果。后两份公告在背景里提到前两轮，本次更新对应 9 月的方案 `2024-059`。原文见[方案](https://static.cninfo.com.cn/finalpage/2024-09-11/1221192420.PDF)、[进展](https://static.cninfo.com.cn/finalpage/2024-09-12/1221203590.PDF)、[实施结果](https://static.cninfo.com.cn/finalpage/2024-09-28/1221313786.PDF)。
- 使用沪市交易日历，并沿用日期精度公告从发布之后第一个交易日可见的规则。第三轮结果在 9 月 28 日披露，9 月 30 日才进入评测。 [上交所 2024 年休市安排](https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml)

[来源和标注清单](../data/evaluation/multi-issuer-2024.json)记录 PDF 与提取正文的 SHA256、确切出现在原文的方案编号证据，以及逐条确认的正确配对。负例覆盖选定日期的其余方案 × 更新组合。标签来自对原文的核对，本集合用于验证流程和解释筛选。模型准确率的统计验证需要额外样本与独立评审。

## 准备并复现

在 WSL 项目根目录运行。已校验的 PDF 可本地复用，带 `--refresh` 可重新下载并核对。

```bash
.venv/bin/python -m pip install pypdf==6.1.3
.venv/bin/python -m jevstock.cli prepare-evaluation
```

输出位于 `data/local/evaluation/multi-issuer-2024/`。其中 `snapshot.json` 包含公告，`labels-2024-09-27.json` 和 `labels-2024-09-30.json` 分别绑定同一快照和对应日期，原始 PDF 留在 `raw/`。该目录由 Git 忽略，供评测使用。上汽模拟账户继续使用原有行情快照。

## 展示候选矩阵

从侧栏打开「真实公告评测」或访问 [本机评测页](http://localhost:8501/?view=evaluation)。该页直接运行 JEVDB 的筛选算子，可以用合成测试服务启动界面。评测内容仍来自已核验的真实公告。选择日期后，点击矩阵下的「查看某一对公告」读去留原因和原文编号证据。

| 截至日 | 初始候选 | 按公司筛后 | 按方案编号筛后 | 标注正例 | 误筛正例 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2024-09-27 | 15 | 8 | 5 | 5 | 0 |
| 2024-09-30 | 18 | 10 | 6 | 6 | 0 |

9 月 30 日一行可讲成三步。三份方案与六份更新形成 18 对候选。证券代码条件排除 8 对不同发行人的候选；方案编号条件再排除 4 对同公司不同轮次的候选。上汽编号缺失的两对在筛选阶段保留，9 月的药明康德更新仍可以查到原文对 2024-059 的引用。

矩阵中的行对应方案，列对应更新。公司与方案编号条件作为两个布尔掩码逐格相乘，误筛正例是原文标注为真、筛选后被排除的格数。这两天的查询用时按 JEVDB 执行 SQL 并取回结果的区间计量。报告还包含每个公告可见时间、配对结论和源文件链接。

也可从命令行复现并导出报告。

```bash
.venv/bin/python -m jevstock.cli audit-evaluation --as-of 2024-09-27 \
  --output runtime/multi-issuer-evaluation/screening-2024-09-27.json
.venv/bin/python -m jevstock.cli audit-evaluation --as-of 2024-09-30 \
  --output runtime/multi-issuer-evaluation/screening-2024-09-30.json
```

## 模型评测

本机另用 Laya 独立检查了 9 月 27 日的药明康德子集。JEVDB 送出 6 对，Laya 将 6 对都判为匹配。既有时间校验拦截 2 对在更新之后发表的方案，返回记录仍有 1 对同公司不同轮次的错配，因此标记为部分完成。这个例子可以接在矩阵后讲，说明日期约束和明确的方案编号各自拦住什么。

需要额外跑完整的四种模型方法时，在真实模型服务就绪后使用原有命令。Codex 请求会使用登录账户额度，多候选时运行时间长。

```bash
JEVSTOCK_PROFILE=live .venv/bin/python -m jevstock.cli benchmark \
  --snapshot data/local/evaluation/multi-issuer-2024/snapshot.json \
  --labels data/local/evaluation/multi-issuer-2024/labels-2024-09-30.json \
  --as-of 2024-09-30 --repeats 1
```

评测页可恢复同一快照、截至日、证券池及标注的模型运行，展示错配、漏配、Codex 批次和耗时。版本间改动可用 `git diff saic-demo-v1..saic-demo-v1.1` 与 `git diff saic-demo-v1.1..saic-demo-v1.2` 查看。
