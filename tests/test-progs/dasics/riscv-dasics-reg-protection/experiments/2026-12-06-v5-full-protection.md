# v5_full 上五个真实函数的全组寄存器保护开销

在相同的客体 ELF 上，借号开发前的 `dasics-proreg-v1.2` 和支持按需借号的版本运行五个真实函数，17 项对照的每次调用节省量逐项相同。相对纯软件门，`printf` 每次节省 39 周期，六档 `memcpy` 均节省 45 周期，三个 SPEC 函数分别节省 47.0193、49.1702 和 46.0863 周期。完整方案在这些正式运行中全程注入和退休的 SAVE、LOAD 均为零；本组记录的是寄存器在物理池中足以保留时的保护收益。[17 项五组测量](2026-12-06-v5-full-protection.csv)

## 平台与对照

RV64 Linux SE，单 hart `v5_full` O3，2 GHz，ROB 96 项，整数物理寄存器 128 个，浮点物理寄存器 160 个。旧模拟器由标签 `dasics-proreg-v1.2`（`540f9242b0`）构建，当前模拟器由 `7c3a30c523` 构建。每个负载使用同一输入、同一对分别对应软件门和硬件门的 512 字节可信帧 ELF。两版均运行软件门和硬件门。当前版的硬件门分别关闭、开启借号，共五组。开启时设置 `dasicsSaveProbe=True`、`dasicsNumBorrowCandidates=31`，整数和浮点候选分别覆盖 x1–x31、f0–f31。

五组都保护 `s0–s11`、`fs0–fs11`，清零 `t0–t6`、`ft0–ft6`。软件门显式保存、清零、恢复。硬件门执行两条 PROREG、两条 CLR 和一条 LEAVE。节省量取同一模拟器、同一负载内软件门减硬件门，降幅以软件门周期为分母。

## 调用周期

glibc 两个负载在预热 128 次后对连续调用计时，下表列 4,096 次的结果；1,024 次的测量包含在 CSV 中。SPEC 从调用指令退休计到返回 A 的续点退休，按调用点及动态出现序号配对。单位均为周期/次。

| 负载 | 计时调用数 | 软件门 | 完整硬件门 | 节省 | 降幅 |
|---|---:|---:|---:|---:|---:|
| glibc printf | 4,096 | 677.0105 | 638.0105 | 39.0000 | 5.76% |
| glibc memcpy，1 B | 4,096 | 330.0103 | 285.0103 | 45.0000 | 13.64% |
| glibc memcpy，2 B | 4,096 | 332.0127 | 287.0127 | 45.0000 | 13.55% |
| glibc memcpy，15 B | 4,096 | 358.0103 | 313.0103 | 45.0000 | 12.57% |
| glibc memcpy，16 B | 4,096 | 346.0103 | 301.0103 | 45.0000 | 13.01% |
| glibc memcpy，64 B | 4,096 | 349.0103 | 304.0103 | 45.0000 | 12.89% |
| glibc memcpy，4,096 B | 4,096 | 982.0103 | 937.0103 | 45.0000 | 4.58% |
| CalculiX beampic，1 字节 LEN_TRIM | 93,148 | 269.4697 | 222.4504 | 47.0193 | 17.45% |
| SoPlex test.mps，数据行 strtok | 9,596 | 425.9217 | 376.7516 | 49.1702 | 11.54% |
| BWaves，原网格一个时间步的 pow | 139,392 | 344.0288 | 297.9425 | 46.0863 | 13.40% |

三个 SPEC 负载共 242,136 个窗口，在每个窗口内，五组中同一门策略的周期完全相同。CalculiX 的 `SPECtestformatmodifier_z.txt`、`beampic.dat` 和 SoPlex 的 `test.out`、`test.stderr` 均通过 SPEC 输出核验。BWaves 的三个输出均通过与同一单步参考的比对。[整程序周期与逐窗核对](2026-12-06-v5-full-protection-windows.csv)

## 借号观测与历史数据

在当前版开启借号的组中，探针在 O3 Rename 和 Commit 分别统计合成 SAVE/LOAD 的注入和退休。计数器用既有 FP48、FP160 裸机轨迹校准，分别匹配三笔 SAVE 加三笔 LOAD、以及零事件。正式五种负载的结果均为零。每次调用的软件门与硬件门相差 81 条退休客体指令、24 条退休加载和 24 条退休存储。

11 月的记录使用当时的客体构建与布局。例如 BWaves 归档为 45.8386 周期/次，此次两版使用同一对 ELF 后均为 46.0863 周期/次。CSV 中 `current_minus_old_saved` 表示本次同 ELF 的版本差额，`current_minus_archived_nov_saved` 表示相对 11 月记录的差额。[BWaves 历史记录](../../../spec/riscv-bwaves/experiments/2026-11-26-pow.md)

## 复现

准备 RISC-V Linux 工具链、本工作树构建的 DASICS 版 gem5、具备使用授权的 SPEC 源码、普通版构建对象、输入和 specdiff 运行环境。`V5_SPEC_ROOT` 指向包含普通版 `riscv-calculix`、`riscv-soplex`、`riscv-bwaves` 和 `tools` 的目录，默认是本仓库的 `tests/test-progs/spec`。`V5_GEM5_OLD` 可指向已构建的 v1.2 模拟器。可用 `V5_SOPLEX_TOKEN_REFERENCE` 和 `V5_BWAVES_REFERENCE` 复用已有的分词参考和单步 QEMU 参考。[测量入口](../v5_full_comparison/run.sh)

在仓库根目录运行，批次名应为新目录名。

```bash
make riscv-dasics
cd tests/test-progs/dasics/riscv-dasics-reg-protection
bash v5_full_comparison/run.sh v5-full-repeat-01
```

批次目录 `build/runs/v5-full-repeat-01/` 的 `final.exit` 为 0 表示测量和离线复核完成。`combined.csv` 记录五组周期及 SAVE/LOAD 计数，`spec-window-comparison.csv` 记录 SPEC 逐窗核对结果。
