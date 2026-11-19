# 多公司真实公告评测

上汽单案例的两个候选都是真配对。新案例加入药明康德的两轮回购，形成跨公司、同公司不同轮次、同方案更新三种公告对。课上先指出可能错在哪一格，再演示 JEVDB 筛选保留了哪些格。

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

需要额外跑完整的四种模型方法时，在真实模型服务就绪后使用原有命令。Codex 请求会使用登录账户额度，多候选时运行时间长。

```bash
JEVSTOCK_PROFILE=live .venv/bin/python -m jevstock.cli benchmark \
  --snapshot data/local/evaluation/multi-issuer-2024/snapshot.json \
  --labels data/local/evaluation/multi-issuer-2024/labels-2024-09-30.json \
  --as-of 2024-09-30 --repeats 1
```
