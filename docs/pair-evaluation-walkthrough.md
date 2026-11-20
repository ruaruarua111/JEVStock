# JEVStock V1.1 与 V1.2 操作图解

这份图解用上汽集团和药明康德的 9 份真实公告，演示怎样从原文得到带标注的配对数据，再看 JEVDB 如何筛掉不可能的公告对。

| 版本 | 演示重点 | 对应 Git 标签 |
| --- | --- | --- |
| V1.1 | 准备原文、校验哈希，生成两个历史截至日的候选和标注 | `saic-demo-v1.1` · `dbfe121` |
| V1.2 | 在网页切换截至日，逐格查筛选结果和编号证据，导出报告 | `saic-demo-v1.2` · `a9bfac8` |

下面的 V1.1 命令图按该标签的实测输出排版。V1.2 界面图来自实际网页。两部分使用同一快照，SHA256 前 12 位是 `93d9183c0cac`。复核日期为 **2026 年 11 月 20 日**。

## 先看两个日期的结果

![两天的候选筛选结果和 9 月 30 日的配对矩阵](demo/multi-issuer/screening-results.svg)

[打开 SVG 矢量图](demo/multi-issuer/screening-results.svg) · [下载可编辑的 Draw.io 源图](demo/multi-issuer/screening-results.drawio)

| 研究截至日 | 起始候选 | 证券代码筛后 | 方案编号筛后 | 误筛正例 |
| --- | ---: | ---: | ---: | ---: |
| 2024-09-27 15:00 | 15 | 8 | 5 | 0 |
| 2024-09-30 15:00 | 18 | 10 | 6 | 0 |

## 演示前准备

打开 PowerShell 并进入本机项目根目录。其他电脑使用自己的仓库路径。

```powershell
Set-Location -LiteralPath 'F:\college\UCAS\yan1\course\matirx_analysis\project\JEVStock'
git status --short --branch
git log -4 --oneline --decorate
```

用 V1.2 或包含 V1.2 的开发分支，可以顺着做完下列全部步骤。V1.2 已包含 V1.1 的数据准备命令。如果机器还没有项目虚拟环境，先运行第一条。第二条检查当前项目环境里的 PDF 提取版本。

```powershell
wsl -d Ubuntu-24.04 --exec bash scripts/bootstrap.sh
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m pip show pypdf
```

本次复现使用 `pypdf 6.1.3`。第二条没有输出包信息或显示其他版本时，在项目目录安装该版本。

```powershell
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m pip install pypdf==6.1.3
```

## V1.1 · 生成可复核的评测数据

### 1. 准备公告和配对标注

在项目根目录运行。默认复用已下载的 PDF 并重新校验。需要演示重新下载时，将 `--refresh` 加在命令末尾。

```powershell
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m jevstock.cli prepare-evaluation
```

**在输出中看三处。** `companies: 2` 和 `documents: 9` 给出数据规模。`cutoffs` 分别列出两个历史时间点的候选数和原文确认配对数。`snapshot_sha256` 是下一步和网页都要核对的快照标识。

**这一步的效果。** 三轮回购各取一份方案和两份更新公告。9 月 27 日可见 3 份方案、5 份更新，所以生成 **15 对候选、5 对正例**。9 月 30 日多出一份完成公告，所以生成 **18 对候选、6 对正例**。这里的正例是根据公告实际对应的方案登记的。这是后续判断有没有误筛的依据。 [来源和标注清单](../data/evaluation/multi-issuer-2024.json)

![V1.1 准备数据的实测命令输出，包含 9 份公告与两个日期的候选和正例](demo/multi-issuer/01-v11-prepare.png)

### 2. 校验快照并查看两份标注

接着运行下列两条命令。第一条由项目校验快照，第二条查看生成目录。

```powershell
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m jevstock.cli validate data/local/evaluation/multi-issuer-2024/snapshot.json
wsl -d Ubuntu-24.04 --exec ls -1 data/local/evaluation/multi-issuer-2024
```

**在输出中看** `valid: true`、`kind: source`，以及和上一步完全相同的哈希。工作目录会生成以下结果。

| 文件 | 打开后看什么 |
| --- | --- |
| `snapshot.json` | 两家公司、公告来源、正文哈希和交易日历 |
| `labels-2024-09-27.json` | 对应当天的 15 条候选和原文标注 |
| `labels-2024-09-30.json` | 对应当天的 18 条候选和原文标注 |
| `raw/` | 程序用于核验的本机原始 PDF |

在任一标注文件里查 `plan_id`、`update_id`、`truth` 与 `reason`，可以跟着一条标注回查公告。两个日期使用同一快照，但按 `as_of` 各自确定候选范围。

![V1.1 快照校验成功，目录有两个日期的标注文件](demo/multi-issuer/02-v11-verify.png)

## V1.2 · 看每一层筛选的效果

### 3. 打开评测页并选择 9 月 30 日

如果本机展示服务已经启动，打开 [当前评测页](http://localhost:8502/?view=evaluation)。从应用首页进入时，点击左侧「真实公告评测」。需要重新启动时，在项目根目录执行下列命令，保持该窗口运行，再打开 [常规端口的评测页](http://localhost:8501/?view=evaluation)。用 `fixture` 启动应用时，评测页仍读取第 1 步生成的真实公告快照。筛选计算在本机 JEVDB 中完成。

```powershell
.\run-wsl.ps1 fixture
```

打开「截至日（上海 15:00）」下拉框，选 **2024-09-30**。看上方四个数字和「逐对看筛选结果」的彩色矩阵。

1. **18 对候选**来自 3 份方案和 6 份更新的全部组合。
2. **按公司筛后 10 对**，因为证券代码条件排除了 8 对不同公司的公告。
3. **按方案编号筛后 6 对**，因为同公司候选里又排除了 4 对不同轮次的公告。
4. **误筛正例 0 对**，因为这次按原文确认的 6 对配对全部保留。按候选数算，这一天减少了 12 对，约占 66.7%。

页面的毫秒数是当次筛选 SQL 的用时。展示时用三组候选数解释筛选量，再用误筛数核对保留效果。

![截至 9 月 30 日，页面展示 18、10、6、0 以及 3 行 6 列的矩阵](demo/multi-issuer/03-v12-sept30.jpg)

### 4. 对同一份进展公告，分别选择第二轮和第三轮方案

保持 **2024-09-30**，向下找到矩阵下方的「查看某一对公告」。展开下拉框后，先选择 **药明康德 2024 年第二轮回购方案 → 药明康德 2024 年第三轮首次回购进展**。页面默认选中这一对时，可以直接指给观众看。

**这一步看排除。** 原文区域左侧的方案编号是 `2024-021`，右侧的进展引用 `2024-059`。两份公告的证券代码都是 `603259`。同公司这一关保留它，方案编号条件随后将它排除。对应矩阵里是「药明 24-03-09」这一行与「药明 09-12」这一列的橙色格。点击「方案原文」或「更新原文」可以复核引文。 [第二轮方案](https://static.cninfo.com.cn/finalpage/2024-03-09/1219267102.PDF) · [第三轮进展](https://static.cninfo.com.cn/finalpage/2024-09-12/1221203590.PDF)

![选择第二轮方案和第三轮进展，页面显示不同编号以及两处原文证据](demo/multi-issuer/04-v12-rejected-pair.jpg)

然后在同一个下拉框选择 **药明康德 2024 年第三轮回购方案 → 药明康德 2024 年第三轮首次回购进展**。

**这一步看保留。** 右侧仍是同一份进展公告，左侧换成了第三轮方案。两边都指向 `2024-059`，对应的格变成「药明 24-09-11」与「药明 09-12」交叉处的绿色「保留正例」。还可以指一下上汽的两个绿色格。未确认可用编号时，程序保留该候选供后续判断。 [第三轮方案](https://static.cninfo.com.cn/finalpage/2024-09-11/1221192420.PDF)

![选择第三轮方案与第三轮进展，两个编号一致，页面显示保留正例](demo/multi-issuer/04-v12-kept-pair.jpg)

### 5. 切回 9 月 27 日验证可见时间

回到顶部，展开「截至日（上海 15:00）」并选择 **2024-09-27**。看到指标刷新后，再看矩阵最后一列。

**这一步的效果。** 候选数变为 **15 → 8 → 5**，误筛仍为 **0**。「药明 09-28」整列已经消失，因为该完成公告在 9 月 28 日披露，按本案例的日期精度规则，从披露之后的第一个交易日 **9 月 30 日**起可见。列标题写的是披露日，上方下拉框决定当时可以用哪些公告。 [完成公告](https://static.cninfo.com.cn/finalpage/2024-09-28/1221313786.PDF) · [上交所交易日历依据](https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml)

![截至 9 月 27 日，矩阵只有五列更新，指标变为 15、8、5、0](demo/multi-issuer/05-v12-sept27.jpg)

### 6. 查公式、SQL 和导出的报告

保持 **2024-09-27**。在「查看某一对公告」下方展开「查看筛选公式与 SQL」，可以看到执行用的 `jev_keys_overlap`。再点击同一区域的「下载本次筛选报告」，文件名为 `pruning-2024-09-27.json`。这两个按钮的位置见第 4 步的保留正例截图。

矩阵上可以把筛选理解为 `M = A ⊙ C ⊙ K`。`A` 是这个日期形成的候选矩阵，`C` 是证券代码条件，`K` 是确切方案编号条件，`⊙` 表示逐格相乘。把筛选后的矩阵与原文标注比较，就能统计原文确认的配对中有多少被误删。

也可以用同一评测入口在终端生成 JSON。下面是此次复核用的命令。

```powershell
wsl -d Ubuntu-24.04 --exec .venv/bin/python -m jevstock.cli audit-evaluation --as-of 2024-09-27 --output runtime/multi-issuer-evaluation/walkthrough/export-proof-2024-09-27.json
```

**打开 JSON 后看** `as_of` 是否为 `2024-09-27`。在 `counts` 下核对 `initial` 为 15、`after_company` 为 8、`after_plan_key` 为 5、`positive_removed` 为 0。`pairs` 有 15 条，可以逐条核对 `truth`、`retained` 与 `removed_by`。`documents` 保存当时可见的公告和原文链接，`sql` 记录筛选查询。下图摘录自本次命令行导出，图里的 `pairs_count` 是读取 `pairs` 后算出的条数。

![9 月 27 日实际导出的 JSON 摘录，含 15 条候选记录和筛选计数](demo/multi-issuer/06-v12-export.png)

## 答辩时的讲法

> V1.1 把 9 份公告核成带时间边界和原文标注的快照。V1.2 用同一份数据逐层筛选。9 月 30 日的 18 对候选中，先去掉 8 对不同公司的，再去掉 4 对同公司不同轮次的，6 对原文配对都保留下来。切回 9 月 27 日，完成公告那一列会消失。

这组实测覆盖了 JEVDB 的候选筛选。带标注的四种模型运行另有一套记录，可进一步检查模型错配、漏配与实际调用耗时。 [模型评测方式](pair-evaluation.md#模型评测)

## 对照各版本的代码

```powershell
git diff --stat saic-demo-v1..saic-demo-v1.1
git diff --stat saic-demo-v1.1..saic-demo-v1.2
```

- V1.1 的入口生成快照和两个标注文件。 [数据准备代码](../src/jevstock/evaluation_data.py)
- V1.2 的查询记录两条筛选条件的判断结果。 [筛选代码](../src/jevstock/pruning_evaluation.py)
- V1.2 的页面负责日期选择、矩阵、逐对证据和下载。 [界面代码](../src/jevstock/evaluation_page.py)
