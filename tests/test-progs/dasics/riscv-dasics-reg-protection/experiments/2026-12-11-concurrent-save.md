# 允许多条 SAVE 同时在途，能省多少周期？

在单 hart gem5 O3 上，允许并发借号消除了一条压力测试指令的 97 拍重命名等待，但这条指令晚了 4 拍退休。生产模型的 11 组真实函数及策略配对中，4 组加快、6 组变慢、1 组持平。按首次进门到调用者校验退出的周期选等待阈值，七个负载中只有 `mainSort(dryer.jpg)` 的最优值改变，由立即借号变为等待 8 拍。即便取新模型最快的一档，该输入仍比同批软件门多用 17,397 拍。

## 同一条指令为何能早重命名、晚退休

普通物理号用尽时，Rename 可以插入 SAVE 并为借用指令预订一个受保护的物理号。SAVE 把该号中调用者的旧值保存到上下文帧。旧模型全核只有一个预订项，整数和浮点池共用。SAVE 退休后可放行借用指令，正常执行时须等借用指令退休、Rename 清理其历史项，才能开始下一笔借号。并发模型允许多条指令预订不同的物理号，各指令分别等待自己的 SAVE 退休及普通源操作数就绪后发射。普通空闲号始终优先。[寄存器借用和恢复语义](../README.md#上下文保存帧)

在两份轨迹中，PC `0x80003374`、动态序号 81696 都对应第 19,237 条退休的客体指令。两者也在同一拍首次缺号。

| 观测点（从程序启动计，单位为周期） | 旧模型 | 并发模型 |
|---|---:|---:|
| 首次缺少普通号 | 22,447 | 22,447 |
| 完成 Rename | 22,544 | 22,447 |
| 这条指令对应的 SAVE 退休 / 借用者发射 | — | 22,554 / 22,555 |
| 这条客体指令退休 | 22,554 | 22,558 |
| 整程序结束 | 23,541 | 23,550 |

全程的 Rename 缺号阻塞日志也从 572 条降至零。日志计数可以包含重试，不能当作整程序节省的拍数。[逐指令配对](2026-12-11-concurrent-save/functional/matched-rename.csv)

把观察点移到调用者首次读取结果，方向依然取决于负载。整数压力用例均允许借 `s0/s1`。使用 56 个整数物理号时，最终退休的 SAVE 在途峰值从 1 升至 2，调用者首次消费从 460 拍提前到 458 拍。改成 57 个号，峰值仍由 1 升至 2，消费却从 458 拍推迟到 460 拍。48 个浮点物理号的用例中，峰值从 1 升至 3，首次 FMA 消费在两模型上都是第 1,033 拍。这些相对时间从各自用例的退休标记起算。[24 组压力结果](2026-12-11-concurrent-save/pressure/pressure-summary.csv) · [逐条 SAVE/LOAD 时序](2026-12-11-concurrent-save/pressure/matched-prefix-timing.csv)

## 真实函数的生产模型对照

旧生产模型取自 `605c9f456a`。并发列使用当时在该基线上编译的工作树二进制，尚未加入按池限额。对应的并发 O3 源码后来归入 `2514fa85bf`。后续加入限额的实现用相同短用例验证了默认行为，验证范围见下文。真实函数使用完整 `v5_full`，2 GHz、96 项 ROB、128 个整数及 160 个浮点物理号、31 个可借整数候选。每一对新旧运行都固定客体 ELF、输入、客体可见的工作目录和命令行。

下表中，独立函数的测量区间（ROI）从首个测量门入口到调用者校验退出，包含实际发生的恢复和调用者后续执行。H.264 联合实验测 Foreman 第 2 帧宏块 0 入口到宏块 7 入口间的七个宏块，包含 14 次 setup 和 280 次 chroma。表中的“节省”均用对应基线周期减当前周期，正值表示更快。SW 指软件保护门，off 指硬件保护开启但关闭借号。

| 工作负载及借号策略 | 调用数 | 旧 ROI | 并发 ROI | 较旧节省 | 并发较 SW 节省 | 并发较 off 节省 |
|---|---:|---:|---:|---:|---:|---:|
| mainSort · input.program | 1 | 83,488,303 | 83,510,621 | −22,318 | +65,026 | +24,281 |
| mainSort · dryer.jpg | 1 | 187,195,309 | 187,174,415 | +20,894 | +70,251 | +161,582 |
| mainSort · byoudoin.jpg | 1 | 47,866,124 | 47,878,189 | −12,065 | +263,396 | +67,530 |
| H.264 · find_distortion | 1 | 214,413 | 214,389 | +24 | +3,388 | +253 |
| H.264 · dct_luma_16x16 | 256 | 130,019,256 | 130,019,256 | 0 | −38,518 | 0 |
| H.264 · setup | 4 | 11,234,956 | 11,236,664 | −1,708 | +8,278 | +48,466 |
| H.264 · chroma | 256 | 19,618,549 | 19,572,128 | +46,421 | −9,754 | −24,685 |
| bzip2 · fallbackSort | 1 | 437,157,348 | 437,326,383 | −169,035 | +463,535 | −124,681 |
| H.264 联合 · 立即借 | 294 | 39,381,206 | 39,400,297 | −19,091 | −25,265 | +153,591 |
| H.264 联合 · AUTO | 294 | 39,494,741 | 39,406,185 | +88,556 | −31,153 | +147,703 |
| H.264 联合 · setup 立即借，chroma 关借号 | 294 | 39,363,607 | 39,383,089 | −19,482 | −8,057 | +170,799 |

前八行均为立即借。三个 mainSort 输入退休的 SAVE 数各自保持 8、9、7，只有 dryer.jpg 加快。chroma 的 SAVE 峰值从 1 升至 5，两笔及以上重叠 78,492 拍。fallbackSort 的峰值从 1 升至 4，重叠 154 拍，ROI 却变慢。这里从 Rename 注入计至 Commit 退休，只计最终退休的 SAVE。联合用例缺少 Rename 轨迹，无法用退休条数还原峰值。[29 组生产配对，含 18 组周期完全复现的 SW/off 对照](2026-12-11-concurrent-save/real/paired-cycles.csv) · [重叠时长](2026-12-11-concurrent-save/real/successful-save-overlap.csv) · [缺少 Rename 轨迹的配置](2026-12-11-concurrent-save/real/no-rename-trace.json)

联合用例说明了门内外的差别。立即借号时，chroma 调用窗口合计节省 16,042 拍，setup 窗口多用 12,121 拍，门内净省 3,921 拍。七个宏块内的门外代码多用 23,012 拍，故 ROI 共多用 19,091 拍。整程序包含其余宏块及校验，合计只多用 2,667 拍。恢复 LOAD 可能延迟到 A 首次读旧值。若 A 先覆盖该寄存器，旧值无需恢复，例如新模型的 fallbackSort 退休了 5 条 SAVE 和 4 条 LOAD，返回后 A 用已恢复的 x8 改写了 x20，三个结果数组均与 QEMU 匹配。[按函数](2026-12-11-concurrent-save/real/joint-functions.csv) · [按宏块](2026-12-11-concurrent-save/real/joint-macroblocks.csv) · [全程计数](2026-12-11-concurrent-save/real/process-wide-counters.csv) · [x20 的退休指令与槽记录](2026-12-11-concurrent-save/real/discarded-slot.json)

## 固定等待阈值 x 的七组扫描

`x` 表示符合借号条件后等多少拍才尝试 SAVE，0 表示立即借。独立实验模型对整数和浮点两池施加相同阈值。每个负载扫描 0–8，另跑 SW 和 off 两个对照。下表只在九档 x 中选最快值，包含所有并列。ROI 计至 A 退出，门窗口只累计各次入口到返回的周期，含函数本体。

| 工作负载 | 调用数 | 同协议 SW 周期 | 最快 ROI 的 x，旧→新 | 最快 ROI 周期，旧→新 | 较 SW 节省，旧→新 | 最快门窗口的 x，旧→新 |
|---|---:|---:|---|---:|---:|---|
| mainSort · input.program | 1 | 83,466,594 | 6→6 | 83,503,325→83,503,325 | −36,731→−36,731 | 6→6 |
| mainSort · dryer.jpg | 1 | 187,223,677 | 0→8 | 187,186,586→187,241,074 | +37,091→−17,397 | 0→8 |
| H.264 · find_distortion | 1 | 219,512 | 0→0 | 218,786→218,786 | +726→+726 | 0→0 |
| H.264 · dct_luma_16x16 | 256 | 129,980,738 | 0–8→0–8 | 130,019,256→130,019,256 | −38,518→−38,518 | 1–8→1–8 |
| Huffman 回放 · input.program | 256 | 23,242,948 | 0–8→0–8 | 23,236,999→23,236,999 | +5,949→+5,949 | 0–8→0–8 |
| Huffman 回放 · dryer.jpg | 256 | 18,897,739 | 0–8→0–8 | 18,889,743→18,889,743 | +7,996→+7,996 | 0–8→0–8 |
| SoPlex · strtok | 9,596 | 36,861,641 | 0–8→0–8 | 36,355,779→36,355,779 | +505,862→+505,862 | 0–8→0–8 |

63 组同 x 新旧配对中，3 组加快、7 组变慢、53 组持平。dryer.jpg 在新模型上由 x=0 改用 x=8，可追回 45,813 拍。DCT 在 x=0 退休 106 对 SAVE/LOAD，x≥1 时为零。九档 ROI 相同，x=0 的门窗口合计却多 73 拍。Huffman 和 strtok 在所有 x 下都没有退休的 SAVE/LOAD，表中的软件门差额也出现在硬件关借号对照中。[77 组逐档周期、每调用均值和 SAVE/LOAD](2026-12-11-concurrent-save/x/x-sweep.csv) · [七组并列最优值](2026-12-11-concurrent-save/x/x-summary.csv)

![七个负载在不同等待阈值下，相对各自软件门的 ROI 周期节省百分比](2026-12-11-concurrent-save/x/x-sweep.png)

图中正值表示快于同协议 SW。各面板纵轴刻度不同，off 为关闭借号的独立对照。安装 Matplotlib 后可用[绘图脚本](2026-12-11-concurrent-save/x/plot.py)从同目录 CSV 重绘。

## 累计借号预算 K 与自适应等待

独立预算实验限定每个保护代累计成功借出的整数号数 K，取 0、1、2、4 或不限。注入 SAVE 时预留名额，SAVE 退休后计入累计次数，取消 SAVE 时退回预留。三组 mainSort 的最优 K 均随并发改变。下表只比较硬件档，保留并列结果。

| 工作负载 | 最快 K，旧→新 | 新模型最快 ROI 周期 | 新模型最快档较同协议 SW 节省 |
|---|---|---:|---:|
| H.264 联合 | 不限→不限 | 39,400,297 | −31,304 |
| mainSort · input.program | 2→4 | 83,504,414 | +71,233 |
| mainSort · dryer.jpg | 2→4 | 187,165,319 | +79,347 |
| mainSort · byoudoin.jpg | 不限→1 | 47,876,473 | +265,112 |
| H.264 · find_distortion | 4、不限→4、不限 | 214,389 | +5,123 |

历史 AUTO 实验对整数池自适应等待、浮点池立即借号。下表在立即借（0）、等一拍（1）、AUTO 三档中选取最快值。同用 AUTO 时，chroma 在新模型上快了 23,105 拍，最优策略却变成固定等一拍。fallbackSort 在新模型上等一拍和 AUTO 都退休 4 对 SAVE/LOAD，等一拍快 631,287 拍。

| 工作负载 | 旧模型最快档 | 并发模型最快档 | 并发 AUTO 较旧 AUTO 节省 |
|---|---|---|---:|
| mainSort · input.program | 1、AUTO | 1 | −14,168 |
| mainSort · dryer.jpg | 0 | AUTO | −34,782 |
| H.264 · dct_luma_16x16 | 三档并列 | 三档并列 | 0 |
| H.264 · find_distortion | 0 | 0 | +699 |
| H.264 · setup | 0 | 0 | +8,743 |
| H.264 · chroma | AUTO | 1 | +23,105 |
| bzip2 · fallbackSort | 三档并列 | 1 | −420,424 |

[134 组 x、K、AUTO 及对照的结果](2026-12-11-concurrent-save/compare/comparison.csv) · [全部最优档](2026-12-11-concurrent-save/compare/winners.csv) · [30 组 K 的预订、撤销和成功次数](2026-12-11-concurrent-save/compare/budget-accounting.csv)

**跨协议计算软件相对收益会得出错误的差值。** 固定 x 和历史 AUTO 使用各自的门 ELF 和客体可见路径。生产对照则对同一负载的各策略统一了客体路径。例如 input.program 固定 x 的 SW 为 83,466,594 拍，K 实验为 83,575,647 拍。H.264 联合立即借和 K 不限同为 39,400,297 拍，但两批 SW 分别为 39,375,032 和 39,368,993 拍。历史 AUTO 的前四项没有同协议 SW。独立模型复跑全部 134 个新配置，另在对应的历史模拟器上抽查 7 项，其余旧值来自既有验收记录。[复跑计数](2026-12-11-concurrent-save/compare/completed.json) · [客体路径控制实验](2026-12-09-loan-budget-argv.csv)

## 零借号对照与后续按池限额验证

零借号对照覆盖三个 SPEC 程序以及 14 组 glibc 用例（printf 和六种长度的 memcpy，各测 1,024 和 4,096 次）。旧模型开启借号、新模型开启借号、新模型关闭借号三组均无 SAVE 注入。对每个负载，这三组的 ROI、整程序周期和每次调用的三个窗口均相同。每个负载另跑了一组软件门，不同保护门本身仍有成本差异。glibc 的 ROI 是整批 workbegin/workend，SPEC 的 ROI 是各次调用者至返回后首条指令的窗口之和。[17 个负载的逐项差值](2026-12-11-concurrent-save/pressure/zero-deltas.csv) · [各配置的绝对值](2026-12-11-concurrent-save/pressure/zero-summary.csv)

提交 `5053592d4b` 加入生产参数 `dasicsMaxPendingBorrows=[G,F]`，分别限制整数、浮点池已占的预订数。0 表示该池不限。`[1,1]` 允许两池各有一笔同时活动，旧模型全核最多一笔。预订从 Rename 注入开始，正常情况下持续到借用指令退休、Rename 清理其历史项。SAVE 已退休而借用指令仍在途时，名额仍被占用。这里的上限与等待 x、每一保护代的累计预算 K、ROB 中尚未退休的 SAVE 峰值分别计量。

在 56 个整数物理号、48 个浮点物理号和 128 项 ROB 下，用混合写、分支冲刷及异常三个客体重放了默认值和显式 `0,0`。各自均逐条复现限额加入前的 PRF/FPR 事件和 ROB 插入，分别匹配 45,406、44,992、45,500 条，整程序各为 21,732、21,540、21,753 拍。混合用例的 ROB 同时容纳 7 条整数和 12 条浮点 SAVE。三个客体各跑六种配置，加一组双池限 1、将异常提前至写入对索引 4 的用例，共 19 项通过。最后一组观察到先前借用者因异常释放唯一浮点名额，后续指令重新取得名额并退休。真实程序和策略扫描未在有限额配置下重测。[19 项限额汇总](2026-12-11-concurrent-save/cap/summary.csv) · [异常后复用证据](2026-12-11-concurrent-save/cap/fault-reuse.json) · [新旧模型功能配对](2026-12-11-concurrent-save/functional/paired-short.csv)

## 从归档核对数据、从源码重跑

在仓库根目录运行归档检查器即可复核结果表，无需模拟器或 SPEC 输入。

```sh
suite=tests/test-progs/dasics/riscv-dasics-reg-protection
python3 -B "$suite/experiments/2026-12-11-concurrent-save/verify.py"
```

在已配好 gem5 构建依赖及 `riscv64-linux-gnu-` 交叉工具链的环境中，可从同一根目录重跑混合压力回归。首次命令编译启用 DASICS 的模拟器，后两条使用同一客体，先按默认不限运行，再设整数限 2、浮点限 4。

```sh
make riscv-dasics
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=concurrent
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=concurrent MAX_PENDING_BORROWS="2 4"
```

检查退出码为零，默认组与有限额组应分别为 21,732 和 21,733 拍。限额组在 `config.ini` 的 `[system.cpu]` 下应记录 `dasicsMaxPendingBorrows=2 4`，两池最大的预订数分别为 2 和 4。[压力客体](../../riscv-dasics-save-prefix/src/riscv-dasics-save-concurrent.S) · [按动态序号和物理号检查轨迹](../../riscv-dasics-save-prefix/src/check_concurrent.py)

要验证全部 19 种组合，在已有上述构建的环境中可运行[限额回归驱动](../../riscv-dasics-save-prefix/regressions/run_limits.py)。`--run` 需要一个尚未创建的输出目录。`--replay` 可对保留的同一目录重新检查，无需调用 gem5。完整的轨迹检查和运行条件见[回归说明](../../riscv-dasics-save-prefix/regressions/README.md)。

```sh
prefix=tests/test-progs/dasics/riscv-dasics-save-prefix
python3 -B "$prefix/regressions/run_limits.py" --run "$prefix/build/limit-reproduction"
python3 -B "$prefix/regressions/run_limits.py" --replay "$prefix/build/limit-reproduction"
```

若有原始运行目录，可从其退休记录、配置和客体输出来复核全部 134 个独立模型配置。以下命令沿用原始目录名，不会启动仿真。

```sh
model="$suite/experiments/2026-12-11-concurrent-save/sweep-model"
runs="$suite/build/runs"
python3 -B "$model/replay.py" check --runs "$runs" \
    --cases "$runs/20261211-concurrent-save-01/sweep/cases/concurrent"
```

要重新运行这些负载，还需取得对应版本的 SPEC 输入、门 ELF 和输出参考，恢复各批次的客体可见路径、参数及退休标记。[独立策略模型复现说明](2026-12-11-concurrent-save/sweep-model/README.md)给出用于重放历史 ELF 的实验模型，生产二进制不包含这些额外的策略控制。可从[固定等待实验](2026-12-07-borrow-delay-sweep.md)、[自适应实验](2026-12-07-adaptive-borrowing.md)和[预算实验](2026-12-09-loan-budget.md)定位历史负载和配置。归档表支持离线重算，未附完整 gem5 轨迹、模拟器二进制或 SPEC 输入。本文各配置取一次确定性模拟的周期，未测量 RTL 的时序、面积或功耗。
