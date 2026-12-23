# ServingDSL · 请求调度与 KV 缓存回收的策略语言

[核心代码片段](docs/core.md) · [完整测试用例](docs/tests.md) · [在线播放（4 分 26 秒）](https://whu-xingyuqu.github.io/ServingDSL/) · [下载 MP4](https://github.com/WHU-XingyuQu/ServingDSL/releases/download/demo-v2/ServingDSL-demo.mp4)

高并发推理中，相邻两轮决策之间可能只改变一个请求或一个缓存块。ServingDSL 从策略语句中提取字段依赖，区分可在写入时维护的条件和必须在查询时判断的条件。以最近最少使用策略为例，执行以下命令即可看到扫描排序计划如何变为堆维护计划。

~~~sh
python -B check/selector.py --file policies/lru.dsl
python -B language/derivation.py
python -B check/selection_tests.py
python -B check/study.py
~~~

课程报告《编译原理、方法和技术在高并发大语言模型推理服务领域的应用》的完整 LaTeX 工程、CPU 原型、测试与测量资料。解压后在根目录操作。Python 代码依赖 CPython 3.10 标准库，保留断言开启。

## 复现视频中的五段终端操作

录屏使用公开提交 `762a849`、CPython 3.10 和 Windows PowerShell。录制脚本自动输入命令并选取重点行。以下命令均在项目根目录执行，第一条语句有意触发 `1:24 E08 expected cost`。改用 `budget` 后可查看完整语法树和两份计划。

~~~powershell
# 00:30
python -B check/selector.py --source "dispatch where need <= slots take slots;"
python -B check/selector.py --source "dispatch where need <= budget take slots;"

# 01:01
Get-Content policies/lru.dsl
python -B check/selector.py --file policies/lru.dsl

# 01:34
python -B check/run.py --rate 240
python -B check/run.py --check

# 02:35
python -B language/derivation.py | Select-Object -Skip 16 -First 16

# 03:51
python -B verify.py | Select-Object -Last 5
~~~

`Select-Object` 只用于截取画面中讲解的行。去掉管道即可查看完整输出。最后一段根据仓库内的 L40 记录复算配对指标，运行时无需 GPU。

## 第 2–7 章的语言示例

```sh
python -B language/walk.py
```

脚本直接调用随附的编译器，输出程序 D、E 的词素及位置、AST、逻辑表示、全量与自动计划，并逐项核对以下规则。它不改动原实验计时和测试。

- D0 为先到先服务，D 对单项代价先做预算过滤，Dlt 改成严格小于，Dn 指定按代价升序。预算为 5、名额为 2 时，四条规则分别返回 (1)、(1)、(2,3)、(3,2)。
- E 按最近访问时间回收。Ev 增加与回收名额有关的频次条件，Ep 要求已固定块。在宿主保护约束下，Ep 始终返回空序列。
- 三种执行计划核对七段程序共 21 次选择，另外检查五条错误的行列、类别及原始信息。完整记录在 `language/trace.json`。第 7 章直接加载 `language/results.tex`，用 `python -B language/walk.py --emit` 可重新生成这两个文件。

## 第 8 章的聚合依赖、增量 IR 与第 10 章的对照

~~~sh
python -B language/derivation.py
python -B check/counterexamples.py
~~~

第一条命令从第 6 章的简单表达式和第 9.2 节的程序 P 出发，打印 AST、栈指令、局部键与共享依赖。它重放初态、请求完成和名额减少，核对完成事件的两份计划与 `artifacts/before.ir`、`artifacts/after.ir` 一致。对 P，两个事件依次复用 Y 和 X。脚本还重放第 10.2 节浮点结合性、动态回收名额和迟到请求三个例子。第二条命令演示第 10 章的遍历域、候选序列和字段投影反例。

上述程序运行 CPU 参考编译器。在线实验使用 `check/incremental.py` 在固定策略上手工执行同一复用判据，未命中时调用宿主原求值函数。六条选择语句与编译器生成的堆函数均在 CPU 回放中验证。

## 第 9.3 节图 4 的四槽位示例

在项目根目录执行以下命令即可重放一批请求。仅需 CPU，命令不改写已有测试或实验数据。

~~~sh
python -B language/block_flow.py
~~~

程序读取表 5 的初始请求与块状态，组合用例 02 和 06 的两条语句。额外指定请求 3 使用前缀 4、请求 2 使用前缀 5。请求与逻辑块有各自的编号。先选中请求 3、2，再为命中的块 4 登记引用，移除块 3，写入块 5，最后释放这批请求的引用。表 5 单独运行用例 06 时尚未登记命中，因此返回 4。

脚本对照全量、通用索引和自动计划的每一步状态，另从初态分别只改动块 4 的访问时间或引用数，复核第 10.3 节的对照。计数从登记命中开始，到选出回收对象为止，不含初始化、安装或释放。这里只模拟前缀元数据，不运行 GPU。第 9.4 节的 64 槽位轨迹实验另行运行。

## 第 9.5 节表 6 的分阶段计数

~~~sh
python -B language/predicate_counts.py
~~~

脚本以 240 QPS 重放三对策略，将写入和查询期间的谓词调用分列。写入包含建立索引时的判定，查询包含扫描时的完整谓词和通用索引的延迟谓词。一次调用可能含多个短路比较。堆顶有效性检查、预算扣减和键移动均不计入谓词调用。每一步都核对有序输出，并与 `artifacts/events.csv` 中原始求值及探测计数交叉核验。脚本不参与计时。

表 6 直接加载 `language/predicate_counts.tex`。预算过滤的通用索引执行 2,048 次写入判断与 2,556 次延迟判断。自动计划在查询时对 2,556 行调用完整谓词。`check/paper_tables.py` 仍按原口径复核归档的 `artifacts/work.tex` 和表 7 的 `artifacts/cpu.tex`，前者只含原执行器的求值计数，不含索引的延迟判断。

## 一分钟演示

```sh
python -B check/selector.py --source "dispatch where need <= budget take slots;"
python -B check/selector.py --file policies/lru.dsl
python -B check/run.py --dispatch policies/fcfs.dsl --evict policies/lru.dsl --rate 240
```

前两条命令显示词素、AST、全量和自动计划。第三条让编译产物直接驱动模拟器，输出前几次调度、回收决策及全程摘要。预期 2,048 个请求完成，等待队列峰值 629，共请求回收 1,032 次、移除 1,509 块、命中 473 次。可将到达率改成 45 或 90，或替换两条策略。若使用自定义规则，须能逐步排空请求并提供足量回收候选，否则模拟器会报错。

| 策略文件 | 动作和顺序 |
|---|---|
| policies/fcfs.dsl | 就绪请求按到达顺序取前缀 |
| policies/small.dsl | 代价小的请求优先 |
| policies/fit.dsl | 先排除超过本轮初始预算的请求，再按到达顺序取前缀 |
| policies/lru.dsl | 最近访问时刻最早的块优先 |
| policies/fifo.dsl | 最早创建的块优先 |
| policies/lfu.dsl | 驻留期间访问次数最少的块优先 |

每个文件写一条语句。调度先排除未就绪请求，回收先排除有引用或固定的块。所有显式排序都保留默认时间与 ID 作为同值规则。取请求时遇到第一个超过剩余预算的合格项即停止。完整文法见报告第 2 章，类型与可见字段见第 5 章。聚合模块可独立用 `python -B check/selector.py --file check/score.expr` 查看。它没有参与六个选择程序的执行。

## 可独立重放的检查

```sh
python -B check/selection_tests.py
python -B check/replay.py
python -B check/run.py --check
python -B check/density.py
python -B check/paper_tables.py
python -B check/study.py
python -B check/counterexamples.py
python -B verify.py
```

- 选择程序有 26 条固定输入，另对八条规则各做 1,000 次变更。检查有序输出、索引、删除重插、完整和部分覆盖、密集更新、零名额、保护条件及错误定位。比较的是项目内的参考实现与测试。
- `replay.py` 由独立手写策略产生状态序列，对照全量、通用索引、自动计划和专用实现。表中每组在同一事件流上计时。`run.py --check` 重新用自动计划驱动全部九条轨迹，逐操作核对 76,040 个记录，其中 24,673 次有查询。两者使用同一个模拟器和资源生命周期模型。
- `density.py` 固定块池容量和 LRU 查询数，改变每轮写入的块数。对 1,536 次选择核验自动计划、禁用重置的计划、全量重算和手写堆，复算原始计时表。
- 聚合模块保留 24 项功能测试、6,000 次合成事件检查及反例。`verify.py` 运行既有 20 项回归检查，并复核原始两轮 L40 汇总数据及曲线。程序不连接远程服务。
- 默认命令在本机重新执行算法及验证归档数据。下列命令会在本机重新计时，结果放在 `tmp/`。不同主机、进程负载和解释器版本都会改变时间。

```sh
python -B check/replay.py --rounds 10
python -B check/density.py --measure
```

主实验使用 Intel Core i7-14700HX、Windows 和 CPython 3.10.0。每个配置先预热一次，五种实现按三种循环移位次序执行，每种实现计时十次。密度对照轮换四种方式，每种八次。专用对照对 FCFS 和预算过滤使用就绪且有序的宿主队列，对其他策略使用直接实现的堆。计时含写入、查询、维护及运行时计数，排除编译、模式校验、模拟器构造、I/O 和正确性比较。CPU 时间是每个决策模块独立重放的累计值。不能把这些值当作 GPU 端到端加速比。

## 实现与数据

| 位置 | 对应内容 |
|---|---|
| check/selector.py | 两个选择入口、聚合分派、词法、语法、类型检查、逻辑 IR 与计划选择 |
| check/runtime.py | 有序索引、全量解释、有序性检查和失序时回退 |
| check/heap_backend.py | 由检查后的字段、运算符与常量生成块维护代码。生成函数由后端绑定标准库操作 |
| check/run.py、check/replay.py | 编译程序和独立参考实现驱动同一 CPU 模型，分别记录每步写入、参数和结果 |
| check/score.py、check/plans.py | 聚合公式、栈式 IR、反向索引与组级复用 |
| check/incremental.py、check/audit.py | L40 案例中手工接入的复用逻辑与核对工具 |
| artifacts/*.txt、*.ir、*.generated.py | 记号、语法树、实际输出的前后 IR 与堆更新函数。生成片段需要运行时提供的环境 |
| artifacts/selection.csv、mutations.csv、cases.csv、differential.csv | 选择及聚合测试输入、期望、实测、差分统计 |
| artifacts/events.csv、simulation.csv | 主实验中各策略的工作量和资源统计 |
| artifacts/timings.csv、medians.csv | CPU 原始计时 900 行和中位数。hand 为独立判定器，special 为专用对照 |
| artifacts/density-times.csv、density.csv | 密度实验原始计时 192 行以及堆检查、重置、重建次数 |
| data/arrivals.csv | 从同批实验提取的计划到达纳秒、匿名文档组合序号、最后一个文档结束的词元位置 |
| data/initial.csv、audit_breakdown.csv | 第一轮在线计时与同状态校验 |
| data/runs.csv、pairs.csv、backlog_240.csv | 第二轮在线回放、配对和积压曲线 |
| data/same_gpu_repeats.csv、anchor_stability.csv | 同卡重复执行及输出差异 |

匿名输入的到达列逐项比对了 load1/7、load1/2、load1/1 的 45、90、240 QPS 计划到达记录。前缀编号沿用 Natural 测试池内的 256 个组合，每个出现八次，按种子 33067 打乱。CPU 模型将前缀长度除以 512 后向上取整 作为代价，假设一个前缀占一个逻辑块，池容量 64，最多每 10 毫秒选择两项，每四轮预算为 6、12、12、12，引用保持四轮。模型中的块状态由模拟器产生。原在线测量使用手工增量评分路径，保留原 KV-Cache Manager。压缩包不含在线引擎、模型权重、原始提示和视频。

## 重建论文

```sh
xelatex -no-shell-escape -interaction=nonstopmode -halt-on-error main.tex
xelatex -no-shell-escape -interaction=nonstopmode -halt-on-error main.tex
```

主文档为 `main.tex`，模板使用 ctexart、TikZ 和内置参考文献。验证环境为 MiKTeX 25.12，使用 ctex 默认中文字体以及 TeX Gyre Termes、TeX Gyre Heros、Latin Modern Mono。其他平台的字体可能改变断行与分页。优化前后计划、生成代码和表格均包含在包中。

如需重新生成归档材料，请在副本中运行。以下操作会替换原测量数据或编译产物，正文中的数值也须相应更新。

```sh
python -B check/selection_tests.py --emit
python -B check/replay.py --emit --rounds 10
python -B check/density.py --emit
python -B check/paper_tables.py --emit
python -B language/predicate_counts.py --emit
python -B check/study.py --emit
python -B plot.py
```

GitHub 发布版本为 [v1.0.0](https://github.com/WHU-XingyuQu/ServingDSL/releases/tag/v1.0.0)。课程提交压缩包另附 `REVISION.txt` 和 `SHA256SUMS`，记录报告哈希及各文件校验值。
