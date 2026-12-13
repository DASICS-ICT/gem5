# 从 s0 到全部标量寄存器的 SAVE 提前放行

**2026-12-12 至 12-13，gem5 RISC-V O3。** 在完整 `v5_full` 的 H.264 色度预测中，
历史定位的 228 条 `c.add` 都在自己的 SAVE 退休前完成写回。与仅 `s0` 提前放行相比，
这 228 次调用的门内时间合计缩短 36,866 拍，整个测量区间缩短 42,216 拍（0.216%）。
八组负载中，全标量方案相对仅 `s0` 有 3 组更快、2 组持平、3 组更慢。
`fallbackSort` 反而多用 482,656 拍。单条借用者能够提前发射，不能保证整次调用缩短。

[离线核验](2026-12-13-scalar-capture/verify.py) ·
[八组五方案](2026-12-13-scalar-capture/five/overview.csv) ·
[228 条原样本配对](2026-12-13-scalar-capture/chroma/paired228.csv) ·
[功能回归](2026-12-13-scalar-capture/functional/verification.txt)

## 比较对象与测量边界

| 代号 | 保护与借号策略 | 模拟器版本 |
|---|---|---|
| sw | 软件保存、清零、恢复 | `ff52eb7e5a` |
| off | 硬件门，禁借 | `ff52eb7e5a` |
| retire | 硬件门，立即借，借用者等待自己的 SAVE 退休 | `95af0ffce5` |
| s0 | 立即借，只有 x8 在 SAVE 锁存后解除等待 | `4ee632e1d8` |
| all | 立即借，x1–x31、f0–f31 各自锁存后解除等待 | `ff52eb7e5a` |

模拟使用各版本对应的构建。全标量版在功能和性能测量完成后提交，提交钩子调整了源码排版。
测试对应 `102705b696`。此前的[单笔与并发 SAVE 实验](2026-12-11-concurrent-save.md)
讨论的是可同时在途的笔数。本轮沿用分池限额 `[0, 0]`，不额外限制活动借号数，
每笔独立决定何时解除 IQ 中的 SAVE 等待。候选、ROB、IQ、SQ 和流水线带宽仍有限。

真实函数采用 SE 单线程、2 GHz、每拍 500 tick，ROB 96，整数/浮点物理寄存器 128/160，
LQ/SQ 56/32，整数借号候选 31。每组五种方案分别启动，同组固定输入、客体可见路径、
参数、函数体机器码和计时标记。bzip2 三个 `mainSort` 分别用 `input.program 5`、
`dryer.jpg 2`、`byoudoin.jpg 5`，`fallbackSort` 用 `dryer.jpg 2`。
H.264 使用 Foreman QCIF 与 `foreman_test_encoder_baseline.cfg`。
借号组的 GPR 均立即借。各 ELF 的显式配置或默认配置、标记地址见[运行参数](2026-12-13-scalar-capture/replay/protocol.json)。

- **门内周期**取一次调用的 `start` 到 `end` 标记退休之差，包含门开销与受保护函数。
- **ROI 周期**从首次 `start` 退休到客体正常退出，包含门间工作和末次返回后的检查。
  每行 `period` 延伸到下次入口，最后一行延伸到退出。所有 `period` 之和等于 ROI。
  门外周期等于 ROI 减去门内周期之和。
- 节省量等于基线周期减候选周期，百分比以基线为分母。每项为一次确定性模拟；
  多次动态调用共享执行历史，不能按独立重复实验解释。ROI 也不代表完整 SPEC 程序运行时间。

## 完整 v5_full 的八组配对

表中为 ROI 周期，最后一列为 `s0 − all`。八组、五方案均为本轮重跑。
[40 项退出状态](2026-12-13-scalar-capture/five/status.csv)均为零，
[原始验收摘要](2026-12-13-scalar-capture/five/audit.txt)记录 110 份客体输出与 QEMU 参考逐字节一致，
32 个可比较的历史结果与本轮一致。

| 函数或输入 | 调用 | sw | off | retire | s0 | all | s0 − all |
|---|---:|---:|---:|---:|---:|---:|---:|
| mainSort · program | 1 | 83,575,647 | 83,534,902 | 83,515,134 | 83,446,547 | 83,419,562 | +26,985 |
| mainSort · dryer | 1 | 187,244,666 | 187,335,997 | 187,155,530 | 187,165,881 | 187,200,143 | −34,262 |
| mainSort · byoudoin | 1 | 48,141,585 | 47,945,719 | 47,911,255 | 47,914,271 | 47,892,549 | +21,722 |
| fallbackSort · dryer | 1 | 437,789,918 | 437,201,702 | 437,310,459 | 437,095,083 | 437,577,739 | −482,656 |
| find_distortion | 1 | 217,777 | 214,642 | 214,389 | 214,372 | 214,375 | −3 |
| dct_luma_16x16 | 256 | 129,980,738 | 130,019,256 | 130,019,256 | 130,019,256 | 130,019,256 | 0 |
| SetupFastFullPelSearch | 4 | 11,244,942 | 11,285,130 | 11,236,826 | 11,237,164 | 11,237,164 | 0 |
| OneComponentChromaPrediction4x4 | 256 | 19,562,374 | 19,547,443 | 19,572,128 | 19,582,048 | 19,539,832 | +42,216 |

| all 的比较基线 | 更快 / 相同 / 更慢 | chroma 门内节省 | chroma ROI 节省 |
|---|---:|---:|---:|
| sw | 7 / 0 / 1 | 22,337（4.683%） | 22,542（0.115%） |
| off | 6 / 1 / 1 | 8,076（1.745%） | 7,611（0.039%） |
| retire | 4 / 1 / 3 | 32,465（6.665%） | 32,296（0.165%） |
| s0 | 3 / 2 / 3 | 39,318（7.960%） | 42,216（0.216%） |

硬件禁借相对软件门的差值反映保护实现的变化。在相同硬件门下，用 `off` 衡量开启借号的净效果，
用 `retire` 或 `s0` 衡量不同放行与恢复实现的差异。例如 `fallbackSort` 的 `all`
比软件门省 212,179 拍，却比禁借多 376,037 拍。单看软件门会得出错误的借号决策。
`dct` 四种硬件方案 ROI 相同，且软件门更快。当前数据支持按函数和输入选择策略，
尚未隔离造成 `fallbackSort` 回退的具体流水线事件。

[40 项原始计数](2026-12-13-scalar-capture/five/measurements.csv) ·
[每方案 521 次调用](2026-12-13-scalar-capture/five/calls.csv) ·
[80 组两两对照](2026-12-13-scalar-capture/five/comparisons.csv) ·
[备份计数](2026-12-13-scalar-capture/five/backup_summary.csv)

`program` 与 `byoudoin` 在 `all` 下分别有 9 和 7 笔已转移恢复来源、随后被冲刷并保留的 SAVE，
退休 SAVE 均为零，恢复 LOAD 分别退休 9 和 7 条。仅统计退休 SAVE 会漏掉这类活动。
`five/backup_events-*.csv` 按方案记录 8,787 笔退休或撤销的尝试，时间字段单位为 tick。
调试采集在最后一次触发后只跟踪有限的年轻指令，空白 ACK 表示该窗口内未观察到应答。
八组均无退休的 FPR SAVE，真实函数部分不能量化浮点提前放行的性能收益。

## chroma 的 228 条动态加法

### 如何固定样本

最初的[双方案 profiling](2026-12-13-scalar-capture/profile/overview.csv)发现，
`chroma` 的门内总时间从 `retire` 的 487,107 拍增到 `s0` 的 493,960 拍。
先按历史 [chroma_add.csv](2026-12-13-scalar-capture/profile/chroma_add.csv)
的 `capture_saved_arch == 18` 确定调用编号，再检查五方案。256 次调用中，旧依赖分析
未选中第 1、3 次，余下 254 次中有 26 次分配普通号，228 次借用为 x18（s2）保留的物理号。

匹配键为调用序号和函数体内退休的客体指令顺序，排除内部 SAVE/LOAD。
五种方案各核对 256 × 1,884 条客体指令的 PC、微操作序号与操作类型。
目标是体内从零起算偏移 193 的 `0xb754e c.add a2,a3`，该 PC 在同一函数体中已出现过一次。
`s2` 标识旧值的归属，目标寄存器是 `a2`。跨方案不以物理号或动态序号配对。
在 `sw/off` 中这 228 条全部用普通号，在三种借号方案中全部借到 s2 的旧物理号。

### 第 4 次调用

时间均相对各自调用的入口标记退休，单位为拍。对应
[s0 明细](2026-12-13-scalar-capture/chroma/instructions-s0.csv)与
[all 明细](2026-12-13-scalar-capture/chroma/instructions-all.csv)的 `call=4`。

| 事件 | s0 | all |
|---|---:|---:|
| SAVE(s2) 插入 / 借用者 Rename | 549 / 550 | 549 / 550 |
| SAVE 数据进入 SQ / 解除等待 | 552 / 646 | 552 / 552 |
| `0xb754c c.slli` 写回普通源 | 579 | 579 |
| `0xb754e c.add` 发射 / 写回 | 646 / 647 | 579 / 580 |
| SAVE(s2) 退休 / 借用者退休 | 645 / 649 | 622 / 623 |
| `0xb7550 c.ld` 发射 | 647 | 580 |
| `0xb7554 c.add` 汇合后发射 | 650 | 597 |
| `0xb75ce divw` 发射 | 700 | 622 |
| 门内周期 | 2,042 | 1,878 |

`s0` 中加法读取 P4 和 P71，结果写 P105。P4 在第 579 拍就绪，仍须等到第 646 拍。
`all` 中对应关系为 P76、P98 → P120。第 552 拍 IQ 解除这笔 SAVE 的约束，
仍需等 `c.slli` 写回 P76，故第 579 拍才发射。随后 `c.ld` 使用 P120 计算地址。
第 596 拍另一条移位写回 P70，下一拍 P30 和 P70 共同送入 `0xb7554`。
这条时间线区分了 SAVE 许可、普通源就绪和后续路径汇合。

### 从借用者到整段调用

- `retire`、`s0` 的 228 条加法均在对应 SAVE 退休后 1 拍发射。
  `all` 的 228 条均在锁存当拍解除等待，此时普通源尚未就绪。222 条再等 27 拍，6 条再等 26 拍，
  均与 `0xb754c` 写回同拍发射。相对各自 SAVE 退休，平均提前 45.48 拍发射、44.48 拍写回。
- 以门入口对齐，`all` 比 `s0` 平均提前 69.49 拍发射和写回、26.01 拍退休。
  与 `off` 比，发射拍有 222 次相同、5 次更早、1 次更晚，218 次门内时间更短，合计省 7,422 拍。
- 旧样本中有 [168 次调用](2026-12-13-scalar-capture/profile/chroma_34.csv) 在 `s0`
  下恰比 `retire` 多 34 拍。改为 `all` 后，这 168 次均比 `retire` 少 129–131 拍。
- 相对 `s0`，228 个门内窗口全部缩短，合计省 36,866 拍，占门内总节省的 93.76%。
  其余 28 次省 2,452 拍，门外省 2,898 拍，三者合计 42,216 拍。若把门外也分到每次调用，
  228 次中有 4 次 `period` 反而变长。

![228 条加法的发射、退休及门内周期配对差值](2026-12-13-scalar-capture/chroma/chroma_228.png)

[分组差值](2026-12-13-scalar-capture/chroma/intervals.csv) ·
[14 个位置的逐级差值](2026-12-13-scalar-capture/chroma/milestones.csv) ·
[五方案目标汇总](2026-12-13-scalar-capture/chroma/five_modes.csv) ·
[独立路径核对](2026-12-13-scalar-capture/chroma/crosscheck.txt)

**归因边界**　36,866 拍是包含这些动态加法的窗口所节省的时间。目标之前的
`0xb752c` 也平均提前约 84.46 拍写回。全标量版同时改变了其他借用者、恢复、
冲刷和普通 LOAD 等待行为。当前证据能确认 s2 的退休等待已解除，不能把 36,866 拍全部归因于这一条加法。

## 先导实验与机制解释

### 为什么提前发射 109 拍几乎没有收益

[依赖链微基准](../../riscv-dasics-save-prefix/dependency_chain/chain.S)只保护 s0。
采用定向压力配置 ROB 128、整数 56、浮点 160，2 GHz。用 10 条串行 `fdiv.d` 拖住退休，
另用 22 条整数写制造压力。借用者为 `addi t2,zero,0x61a`，之后是 L 条 `addi t2,t2,1`。
从 PROREG 前的 `li s0,0x401` 退休计到 LEAVE 后 `add t3,s0,t2` 退休。
两组扫描分别比较 `retire` 与 `s0`，各档预热 4 次，保留随后 32 次配对，单位为周期。

| L | retire | s0 | 节省 |
|---:|---:|---:|---:|
| 0 | 143 | 141 | 2 |
| 8 | 147.03125 | 147.03125 | 0 |
| 16 | 155 | 155 | 0 |
| 32 | 171 | 171 | 0 |
| 64 | 203 | 203 | 0 |
| 128 | 267 | 267 | 0 |

借用者平均从第 135 拍提前到第 25–26 拍发射。它获得一个借来的目的号，但后续加法
每条仍需一个新目的号。非空链 160 对的首条依赖指令两版 Rename 和发射时刻逐对相同，
均值分别为 134 和 136 拍。空链 32 次新方案均有 SQ 转发，恢复后首用提前 2 拍。
[逐次记录](2026-12-13-scalar-capture/chain/calls.csv) ·
[六档均值](2026-12-13-scalar-capture/chain/paired.csv)

### 提前回收 R 个普通号能换来多少周期

固定 32 条依赖加法，把部分整数写移到两组各 5 条除法之间，保持压力写总数、借用者 PC 与运算不变。
设 S 为本次 SAVE 的退休拍。这里的 R 是从借用者 Rename 起，因提交回收且能在 S 之前供 Rename
使用的普通整数号数。该配置下，回收在当拍分配之后发生，入队拍 t 必须满足 `t + 1 < S`。
例如 R=0 时可有 7 个号在 S 前入队，但它们到 S 才能使用。R 与借出受保护寄存器的笔数分别统计。

| R | retire | s0 | 平均节省 | S 前完成写回的依赖加法，retire → s0 |
|---:|---:|---:|---:|---:|
| 0 | 171 | 171 | 0 | 0 → 0 |
| 1 | 171 | 170 | 1 | 0 → 1 |
| 2 | 171 | 169 | 2 | 0 → 2 |
| 4 | 171 | 167.5 | 3.5 | 0 → 4 |
| 8 | 170 | 163 | 7 | 0 → 8 |
| 16 | 169 | 155 | 14 | 0 → 16 |

每档两版均有 R 条依赖加法在 S 前完成 Rename。R=8 时第 8 条在 `s0` 下平均第 84 拍写回，
第 9 条仍到第 134 拍才完成 Rename。提前执行只能推进有目的号的那部分指令。
`R−1` 在 192 对中精确命中 48 对，平均绝对误差 0.75 拍，最大 1 拍。
对这批数据逐次分解，节省量等于 R 减去第 R+1 条加法相对 S 的 Rename 延迟，再减去从该条到链尾的额外发射空拍。
前项随六档为 0、0、0、0、1、2 拍，后项仅 R=4 时半数调用出现 1 拍。
这个关系依赖本组的串行加法和空拍分布，不能直接外推为真实函数的预测公式。
R=16 首次预热没有借号，未计入均值。

[逐次记录](2026-12-13-scalar-capture/split/calls.csv) ·
[六档均值](2026-12-13-scalar-capture/split/paired.csv) ·
[假设检验](2026-12-13-scalar-capture/split/hypothesis.csv)

### 真实函数里是否有可利用的普通号

独立的 `retire/s0` 两方案 profiling 使用完整 `v5_full`。
`profile/` 中的 `capture` 指仅 s0 提前放行。退休的 s0 SAVE 分别为 371 和 365 笔。
按工作负载、客体序号、路径摘要和指令匹配得到 365 对。沿物理寄存器生产者和消费者
追踪正确路径上的依赖，写回严格早于自己的 SAVE 退休才计入。指标未覆盖纯内存依赖。

以借用者 Rename 为起点，`s0` 的 365 个窗口共观察到 27,897 次普通号入队、27,447 次
可在 S 前使用，平均 76.43、75.20 次。提交和 LEAVE 的回收从下一拍可用，冲刷回收可在当拍使用。
若从 SAVE 插入起算，可用次数为 28,023。次数包含同一个物理号反复回收，不能当成同时空闲的容量。
365 个借用者自身都在 S 前写回，280 个窗口至少有一条依赖写回，共 1,119 条，
其中直接依赖 520 条、间接依赖 599 条。退休等待版对应数为零。

其中 1,041 条来自 `chroma`，但该函数的 ROI 反而比 `retire` 多 9,920 拍。
这促使后续分析沿依赖追踪到另一笔仍等待 SAVE(s2) 的借用者。
[回收和写回窗口](2026-12-13-scalar-capture/profile/owners.csv) ·
[配对借用者](2026-12-13-scalar-capture/profile/matched.csv) ·
[提前写回的子集](2026-12-13-scalar-capture/profile/early_writers.csv)

## 正确性与限制

`all` 在首次锁存时将恢复来源切换到对应备份。已进入 IQ 的借用者可在同拍解除 SAVE 等待；
若借用者尚未派发，稍后进入 IQ 时再取得许可。放行不代表普通源就绪，也不表示目的物理号已写回。
翻译重试复用锁存值。需要保留的备份可跨冲刷继续翻译和排空。转发须核对线程、SAVE 身份、
帧槽与翻译后的地址，普通错路存储仍撤销。

模型采用单层、512 B 固定可信帧。自允许借号至最后的活槽恢复或被覆盖且在途写入完成，
软件须保证原物理页、映射和读写权限稳定，防止其他写者和不可信域访问。允许 TLB 未命中。
本轮未验证页迁移、撤销映射、向量寄存器、RTL 时序或面积。

| 证据 | 结果 |
|---|---|
| [旧版 s0 的 14 项对照](2026-12-13-scalar-capture/functional/s0-summary.tsv)与[冲刷时序](2026-12-13-scalar-capture/functional/s0-timing.csv) | 锁存前从 P47 恢复 0x401。锁存后、写 P47 前从 SQ 转发至 P35。P47 已写成 0x315 时仍在写应答前正确转发 0x401。 |
| [全标量测试清单](2026-12-13-scalar-capture/functional/status.tsv)与[逐寄存器时序](2026-12-13-scalar-capture/functional/registers.csv) | 97 项顶层任务全部通过。63 个单寄存器用例逐笔核对锁存、放行、写回、退休及恢复值。20 个限额与 15 个保护子例已包含在顶层任务中。 |
| [并发、冲刷、异常和恢复](2026-12-13-scalar-capture/functional/verification.txt) | 混合用例同时观察到 7 笔整数和 12 笔浮点预订。分支及异常路径均恢复了已撤销借用的 4 个整数和 3 个浮点旧值。同拍逆序回调由探针注入，只检查事件顺序。 |
| [非分支冲刷旧版复现](2026-12-13-scalar-capture/functional/s0-nonbranch.txt)与[定向回归](../../riscv-dasics-save-prefix/regressions/retained/check.py) | 旧版对照正常，触发重定向时报 `check=07`。新版在翻译完成前保留已锁存的 1 笔整数和 7 笔浮点 SAVE，撤销未锁存的 7 笔。独立普通 LOAD 用例发射由 17 次降到 2 次。 |
| 三源与反压 | FMA 的 3 个恢复值来自不同的尚未发出写请求的 SQ 项。另用 SQ 16 项的压力配置观察到 6 笔受阻 SAVE，每笔仅发送并应答一次。 |

## 复核和重跑

从仓库根目录执行。离线核验只需 Python 标准库，不依赖原始轨迹或 SPEC 文件。
它检查已入库的计数、时序与样本配对。客体输出比对和完整控制流核验由运行时完成，离线保留验收记录。

```bash
reg=tests/test-progs/dasics/riscv-dasics-reg-protection
prefix=tests/test-progs/dasics/riscv-dasics-save-prefix
archive="$reg/experiments/2026-12-13-scalar-capture"
runs="$reg/build/runs"
python3 -B "$archive/verify.py"
```

末行应为 `All archive checks passed.`。原始批次在本机 `build/runs/`，下表给出精确对应关系。
归档保留派生 CSV、必要的验收摘要、绘图及复现代码。未打包模拟器、ELF、SPEC 输入、QEMU 输出或大体积轨迹。

| 归档 | 本机原始目录 |
|---|---|
| functional 下的 s0-summary 和 s0-timing | `20261212-s0-capture-release-01/verified-B86Hc7IX/` |
| chain | `20261212-s0-dependency-chain-01/measured/` |
| split | `20261213-s0-split-pressure-01/six-levels/` |
| profile | `20261213-s0-real-profile-01/results/` |
| functional 的旧非分支复现及最终回归 | `20261213-all-scalar-capture-01/{baseline,test06}/` |
| five、chroma | `20261213-scalar-five-way-01/{results,chroma-results}/` |

如保留原始轨迹，下面的命令可重新提取 63 行时序并与归档逐字节比较。
`profile/analyze.py` 可重算旧的 16 项 profiling，输出目录必须尚不存在。
`early_writers.csv` 选取其 `matched_writers.csv` 中 `wb_before=1` 的行。

```bash
set -euo pipefail
python3 -B "$archive/functional/timelines.py" \
    "$runs/20261213-all-scalar-capture-01/test06" | cmp - "$archive/functional/registers.csv"
python3 -B "$archive/profile/analyze.py" profile-recheck
```

功能与微基准重跑需要 RISC-V Linux 交叉工具链、对应版本的 DASICS 构建和空的批次目录。
微基准的 `analyze.py` 在各自新目录内生成 `calls.csv` 和 `paired.csv`。
限额和冲刷回归的单独入口见[测试说明](../../riscv-dasics-save-prefix/regressions/README.md)。

```bash
set -euo pipefail
retire="$runs/20261212-s0-capture-release-01/baseline/gem5.opt"
s0="$runs/20261213-all-scalar-capture-01/baseline/gem5.opt"
PYTHON_CONFIG=/usr/bin/python3-config python3 -B "$archive/functional/run.py" "$runs/scalar-recheck"
python3 -B "$prefix/dependency_chain/run.py" --retire "$retire" --capture "$s0" \
    --output "$runs/chain-recheck"
python3 -B "$prefix/dependency_chain/analyze.py" "$runs/chain-recheck"
python3 -B "$prefix/dependency_chain/run.py" --retire "$retire" --capture "$s0" \
    --output "$runs/split-recheck" --lengths 32 --early-writes 0 1 2 4 8 16
python3 -B "$prefix/dependency_chain/analyze.py" "$runs/split-recheck"
```

五方案重跑还需要完整的本地负载环境。将 [replay](2026-12-13-scalar-capture/replay/)
复制到新的批次目录。脚本使用当前 `build/RISCV_DASICS/gem5.opt` 和上面两份旧构建，
分别按版本头文件编译观测插件。`protocol.json` 的 `@RUNS@` 指测试目录的 `build/runs`，
`@SPEC@` 指本地授权的 SPEC 数据目录。需保留对应 ELF、参考输出、输入文件和实际存在的客体工作目录。
更改客体路径可能影响 SE 的栈布局，跨主机照搬参数时须重新核对。以下为原批次的目录布局，
重跑会并行执行 40 项，命令在具备相应资源和依赖的主机上使用。

```bash
set -euo pipefail
SPEC_DIR="$(cd ../gem5-dasics/tests/test-progs/spec && pwd)"
export SPEC_DIR
batch="$runs/five-way-recheck"
mkdir "$batch"
cp -R "$archive/replay/." "$batch/"
bash "$batch/build.sh"
bash "$batch/launch.sh"
python3 -B "$batch/compare.py"
python3 -B "$batch/account.py"
python3 -B "$batch/cohort.py" chroma-results
python3 -B "$batch/crosscheck.py"
```

`verify.log` 应报告 40 项通过，`exit-code` 为 0。
`results/backup_events.csv` 和 `chroma-results/instructions.csv` 在归档中按 `mode`
无损分表，分别为 3 份和 5 份。可选用 `python3 -B "$batch/draw.py"` 重画同一批数据，
需 Matplotlib、Pillow 和 Noto Sans CJK。复现脚本仅用于该组输入与对应 PC 布局。
