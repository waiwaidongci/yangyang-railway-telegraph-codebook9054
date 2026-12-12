# 号册抽签查错印（十二签筒）

恢复初版号册后，稽核员对恢复的那一版开一局：全局只有 **4 条或 6 条**报码，
交来 **1–6 组**线索，每组圈定一条或多条可能错印的报码，组间允许重叠。
服务配一筒 **12 张编号签**，公证员等概率抽一张（每张概率 `1/12`），
稽核员照签交回逐条验印结果，服务报出全局估计错印条数。

端到端可运行样例：

```sh
python3 -m service --db state/lottery.sqlite3 demo --scenario fixtures/lottery-demo.json
python3 -m unittest tests.test_lottery
```

## 1. 签筒的硬约束

设全局条目数为 `n ∈ {4,6}`，每张签写 `n/2` 条（4 条局每签 2 条，6 条局每签 3 条）：

1. 同一条在一张签上最多写一次；
2. 全筒 12 张签合计 `12 · n/2 = 6n` 个签位；
3. 每条在整筒里**正好出现 6 次**（于是每条被抽中的边际概率恒为 `6/12 = 1/2`）；
4. 不同签可以写相同条目；签号 1–12 固定，抽签对签号均匀。

可能的签型只有 `C(n,n/2)` 种（n=4 时 6 种“对”，n=6 时 20 种“三”）。
满足上述约束的整筒是一个**多重集**：n=4 共 **28** 种，n=6 共 **49 755** 种。
完整目录由 `scripts/build_cylinder_catalog.py` 离线枚举，生成
`service/domain/data/cylinder_catalog.json`；运行时只加载一次并缓存，
`service.domain.lottery.plan_cylinder` 对每局做穷举优选。

## 2. 报数规则是唯一确定的

设抽中那张签上验出 `k` 条错印（`0 ≤ k ≤ n/2`）。要求：

- 报数是 `0..n` 的整数；
- 查出同样多（同样的 `k`）就报同一个数，与错印落在哪些条目无关；
- 对任意真实错印集 `E`，12 张签报数的平均等于真数 `|E|`。

由于每条错印恰好出现在 6 张签上，唯一满足无偏的确定性规则是

```text
report(k) = 2k
```

证明要点：空集迫使 `report(0)=0`；单条错印时 6 张签 `k=1`、6 张 `k=0`，
无偏要求 `report(1)=2`；对任意一对共同出现 `c` 次的条目，计数
（两签皆含 `c`、恰含一条 `12-2c`、皆不含 `c`）代入均值等式可得
`report(2)=4`；n=6 时取任意一张三签本身作为错印集，同理得 `report(3)=6`。
因此报数只可能是 `0,2,4`（n=4）或 `0,2,4,6`（n=6），始终在界内。
对任意 `E`：`Σ_t report(k_t) = 2 · Σ_t |T_t∩E| = 2 · 6|E| = 12|E|`，均值恰为真数。

## 3. 两边各自的最优与本筒的落点

两个目标：

- **稽核员侧（覆盖）**：第 `g` 组线索被签 `T` 命中当且仅当 `T∩G_g ≠ ∅`。
  记 `c_g(D)` 为筒 `D` 中命中第 `g` 组的签数，稽核员要最大化最难组的覆盖
  `μ(D) = min_g c_g(D)`。其全局最优记为 `A* = max_D μ(D)`。
- **编审侧（损耗）**：偏差 `d = 报数 - 真数` 的扣分表
  `1,4,9,16,25,36` 正好是 `d²`。对真实错印集 `E`，十二签平均扣分

  ```text
  L(D,E) = (1/12) Σ_t (2|T_t∩E| - |E|)²
  ```

  编审要在最不利错印分布下最小化 `L(D) = max_E L(D,E)`，其全局最优记为 `B*`。

`L` 只依赖条目对在签筒中的共现次数 `c_ij`：

```text
Σ_t (…)² = 24r + 8 · Σ_{i<j∈E} c_ij - 12r²,   r = |E|
```

再利用补集对称 `L(D,E)=L(D,Eᶜ)`，n=6 只需枚举 r=1,2,3（r=4↔2、r=5↔1、r=6↔0）。
目录中每个筒都预存精确的扣分分子（12 张签扣分总和），测试用 `2^n` 个错印集
暴力复核全部 n=4 筒与 n=6 抽样筒，以及每局选中筒与编审最优筒。

### 标准例：甲乙丙丁，两组 {甲,乙}、{丙,丁}

若图省事把签都配成 `{甲,丙}` 或 `{乙,丁}`（各 6 张），每张签都同时命中两组，
稽核覆盖达到满分 12；但当错印恰为 `{甲,丙}` 时，抽到 `{甲,丙}` 的签报 4、
抽到 `{乙,丁}` 的签报 0，相对真数 2 每张都偏差 ±2、每张扣 4 分，
**十二签平均损耗 4.0**（报数在 0 与 4 之间跳）。

穷举结果（条目顺序 甲=0、乙=1、丙=2、丁=3）：

| 方案 | 最难组覆盖 | 最不利平均扣分 | 说明 |
| --- | --- | --- | --- |
| 稽核员单边最好 `A*` | **12/12** | 2.0（分子 24） | 跨组对 `甲丙/甲丁/乙丙/乙丁` 各 3 张 |
| 本服务定下的签筒 | **12/12** | **2.0** | 在覆盖满分中把 `max c_ij` 压到 3 的唯一配法 |
| 编审单边最好 `B*` | 10/12 | **4/3 ≈ 1.333**（分子 16） | 六对各 2 张（加倍完全图 K4） |
| 朴素 `甲丙×6 + 乙丁×6` | 12/12 | 4.0（分子 48） | 只优化覆盖，损耗最差 |

本筒的 12 个签号（规范排序）为：

```text
1-3  {甲,丙}      4-6  {甲,丁}      7-9  {乙,丙}      10-12 {乙,丁}
```

最不利错印集是四个跨组对（`{甲,丙}`、`{甲,丁}`、`{乙,丙}`、`{乙,丁}`），
每个的平均扣分都是 2.0；以 `{甲,丙}` 为例：3 张 `甲丙` 报 4（扣 4）、
3 张 `乙丁` 报 0（扣 4）、其余 6 张各含一条错印报 2（扣 0），
总分 `6·4 = 24`，平均 `24/12 = 2.0`。

权衡前沿（非支配点）为 `(覆盖 12, 损耗 2.0)` 与 `(覆盖 10, 损耗 4/3)`；
覆盖 11 的方案损耗同为 2.0，被覆盖 12 的本筒支配，不会出现在 Pareto 前沿。

### 定筒规则与“改配”条款

服务按**字典序**定筒：先最大化最难组覆盖 `μ`（稽核员的业务目的），
再在所有 `μ=A*` 的筒中最小化最不利平均扣分 `L`，仍并列时按编码后的规范
向量顺序取第一个（确定性、可复现）。该落点必为 Pareto 最优：

- 任何支配它的筒都要满足 `μ' ≥ A*`，而 `A*` 已是全局最大，故 `μ'=A*`；
- 而本筒已是 `μ=A*` 中损耗最小者，不可能再严格改善。

响应 `objectives` 同时回传：`auditor.best/achieved`（两边各自最好的稽核数）、
`editor.best_mean/best_num` 与 `editor.achieved_mean/achieved_num`（两边各自最好
与本筒实际损耗，均带精确分子/分母）、`editor_optimal`（编审最优筒的十二签与
它在本局线索下的覆盖）、`pareto_frontier`（非支配权衡点）、`selected` 与
`design_space_size/exhaustive_catalog`。只要存在让一方得益而另一方不吃亏的改配，
穷举选择就不会停在当前筒上。

n=6 的若干边界（由测试固定）：六个单条目组时每组覆盖恒为 6（=每条出现次数），
此时直接取编审全局最优 `B* = 28/12 = 7/3`；两组三元划分
`{0,1,2}|{3,4,5}` 时存在覆盖 12 且损耗达 `7/3` 的筒；环形六对线索等强约束
会把覆盖 12 下的最小损耗抬高（响应中的前沿如实给出全部权衡）。

## 4. 服务动作与持久化

所有动作与既有业务动作一样，经同一 SQLite 事务分发、写审计，CLI 子命令与
HTTP `POST /v1/actions/<action>` 自动可用。

| 动作 | 作用 |
| --- | --- |
| `configure-lottery-cylinder`（别名 `configure-codebook-cylinder`、`configure-tag-cylinder`、`build-lottery-cylinder`、`prepare-codebook-cylinder`） | 选定一局、交线索，定筒并持久化；返回完整签筒与两边指标 |
| `draw-lottery-tag`（别名 `open-lottery-cylinder`、`open-codebook-cylinder`、`draw-codebook-tag`、`draw-cylinder-tag`） | 公证员报签号（`tag_number` 1–12）；省略时用 `secrets.randbelow(12)+1` 均匀代抽，`draw_source` 标明来源 |
| `submit-lottery-verification`（别名 `record-lottery-verification`、`record-codebook-verification`、`submit-codebook-verification`、`verify-lottery-tag`） | 交回该签逐条验印结果，算 `2k` 报数并登记错印原件 |
| `read-lottery-cylinder`（别名 `read-codebook-cylinder`、`read-tag-cylinder`、`get-lottery-cylinder`、`cylinder-detail`） | 凭筒号回读原版次、十二签、抽中的原件与当时报数 |
| `list-lottery-cylinders` | 筒清单（可按 `round` 过滤） |
| `list-misprint-originals` | 已判定错印、停止日常引用的原件清单 |

配筒输入两种来源：

- **直接给条目**：`entries` 为 4 或 6 个对象，至少含 `id`，可带 `code`、
  `edition`（出版批次）、`revision`（修订号）、`record`；
- **引用已发布版本**：给 `generation`（可加 `scope`、`entry_ids`），
  服务从该代次的持久投影读取恰好 4/6 条在用记录，条目身份自带
  `(entity, edition, revision)`。

线索 `groups` 接受 `[["jia","yi"], ...]` 或 `[{"ids":[...]}]`；
验印结果接受 `verifications:[{"id":..,"misprinted":bool}]`（必须恰好覆盖
抽中签上的全部条目）、`results` 的 id→布尔映射，或简写 `misprinted_ids`
（签上其余条目视为验净）。

表：`lottery_round`（局：条目快照、线索、来源代次）、
`lottery_cylinder`（筒：十二签与完整方案 JSON、状态、抽中签号、验印 JSON、
报数、时间戳）、`misprint_original`（错印原件主键
`(entity, edition, revision)`）。**每筒只开一次**：已记录抽签后再次
`draw` 返回 409 `cylinder_already_opened`；未抽签就交验印返回
409 `cylinder_not_opened`；同一筒重复提交相同完成结果幂等返回。

## 5. 恢复初版的缺陷修复与修订栅栏

旧 `restore-publication` 在恢复较早代次时，对“载荷文本与当前头相同”的实体
直接 `continue` 不写恢复行。档案室把其中一条**照原文重印**（同文字、新批次、
更高修订号，例如 `first-edition` 的 `jia` rev1 被 `reprint-batch` 以 rev2
重印）后，恢复初版代次时该实体在新代次没有锚点行，`latest(generation)`
仍取到重印批次那一行——于是“初版名下只剩三条”，第四条挂在重印批次下。

修复（`service/domain/projection.py`）：

1. 恢复时对目标版本快照中的**每个实体**都在新代次写一行，属性锚定到
   当时的 `edition`（出版批次）与 `revision`（修订号），即使文字逐字相同；
   目标中已撤回的实体继续传播墓碑。
2. 把“归属修订号”与“高水位修订栅栏”拆成两列：`source_revision.revision`
   表示该恢复行所代表版本的批次修订号；新增 `fence_revision` 保存该实体
   历来见过的最高修订号（旧库启动时用 `revision` 回填）。发布投影的晚到
   旧记录仍与 `fence_revision` 比较，`revision_fence` / `duplicate_revision`
   判定与 `import_omission.current_revision` 都报高水位。
3. 因此“每条对得上当时的出版批次和修订号”与“后来见过的最高修订号仍然算数、
   晚到旧记录顶不掉原件”同时成立；既有栅栏回归测试全部保持通过。

## 6. 错印原件的引用边界与并发

验印确认某条错印后，服务把该签条目的**不可变原件键**
`(entity, edition, revision)` 写入 `misprint_original`。此后所有日常读模型
（`projection.view`，供 `resolve-telegraph-origin`、`browse-source-scope`、
覆盖核对、办公时段查询等使用）过滤掉键命中的原件；再次恢复旧版同样经过该
读模型，不会把它引回来。

边界刻意按**批次+修订号**而不是条目 id 或文字内容划线：

- 同一实体在新发布中以**新修订号**（即使文字一模一样）出现时，键不同，
  照常可查；测试 `test_concurrent_verification_and_identical_text_new_revision_remain_queryable`
  用线程池让验印提交与新版发布并发，验证新修订可查、旧错印键仍在隔离表中；
- 已经存下的查号单（`reading_trace.result` 是捕获时的完整 JSON 快照）
  永不重写，`read-reading-trace` 仍能看到当日引用的错印原件；只有新的
  查号/重放走过滤后的读模型。

写事务仍由 `Application` 的 `BEGIN IMMEDIATE` 串行化，SQLite WAL 允许
只读快照与业务写并行；HTTP 服务为 `ThreadingHTTPServer`，验印与发布并发
不会产生半提交。

## 7. 性能

配筒的穷举扫描只在加载目录后的内存结构上进行：n=6、最多 6 组线索时，
进程内单次 `configure-lottery-cylinder`（含事务与审计）实测 p95 约
120 ms（200 次随机配置，本机 Python 3.11.2）；冷启动 CLI 单次配筒
（含解释器启动与目录加载）约 196 ms。`tests/test_lottery.LatencyTests`
以 60 次配置断言 p95 `< 500 ms`。目录加载与解码每进程仅一次（约 130 ms）。

## 8. 验证

```sh
python3 -m unittest                 # 94 个测试全绿（含 19 个抽签/证据测试）
pytest -q                           # 同样 94 个全绿
python3 -m service --db state/lottery.sqlite3 demo --scenario fixtures/lottery-demo.json
python3 scripts/build_cylinder_catalog.py   # 重新生成签筒目录
```

关键回归：`tests/test_lottery.py`（目录完备性、损失公式暴力复核、标准例精确
数值、全错印集无偏性、随机组字典序最优/Pareto、生命周期与校验、中文 id 与
别名、恢复叙事、查号单证据保留、并发同文新修订、p95、HTTP/CLI、场景夹具）与
`tests/test_projection.py::test_verbatim_reprint_is_reanchored_to_original_batch_on_restore`。
