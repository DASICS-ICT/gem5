# 全标量 SAVE 放行时机、等待 x 和累计预算 K

2026-12-13，gem5 RISC-V O3，独立实验模型。主仓库基线见 [base-commit](replay/base-commit)，修改见 [measurement.patch](replay/measurement.patch)。本报告每档使用一次确定性模拟，不能把同一进程内的连续调用视为独立重复。新封装函数为程序片段或实际参数回放，未测完整 SPEC 分数。

**结论**　x 和 K 有交互。色度预测中，K 从 2 改为 3，锁存组在 x=0 时省 2,186 拍，在 x=1 时多用 15,164 拍。两档都能借到 s2 的旧物理号，实际使用它的指令发生了变化。跨八组固定 x、K 的 48 对比较中，锁存放行使完整 ROI 缩短 6 对、相同 37 对、变长 5 对。所有真实函数均未观察到浮点借号。浮点提前放行的执行证据来自单独的受控压力回归。

[主矩阵](results/main-grid/overview.csv) · [104 项计数](results/main-grid/measurements.csv) · [因素与交互差值](results/main-grid/effects.csv) · [浮点及新增函数](results/pilots-three/whole-run-counters.csv) · [离线核验](verify.py) · [IQ 与 FU 观测](iqfu/README.md)

## 实验设计和验收

- 所有真实函数使用单 hart SE、完整 `v5_full`、2 GHz、每周期 500 tick、ROB 96、整数及浮点物理寄存器 128/160、LQ/SQ 56/32、整数候选 31、分池并发限额 `[0, 0]`。缩小物理池的定向回归不计入性能表。
- 每个工作负载固定客体 ELF、输入、工作目录、argv、环境和输出参考。OFF 是同一硬件门关闭两池借号。R 和 C 使用同一模拟器，R 在本笔 SAVE 的退休反馈到达 IQ 后才允许发射，C 在 SQ 首次锁存且 Rename 成功转移恢复来源后允许发射。两组普通源就绪、翻译、冲刷、恢复、SQ 转发和预算均相同。R 仍会在锁存时转移恢复来源，不能套用旧版退休放行数据。
- 标签第二位为整数 x，0 代表立即借，1 代表先等一拍。末位为每个整数保护代的累计预算 2、3 或 U（不限）。浮点在借号组固定立即借、不限累计量。三个 mainSort 与 find_distortion 的原门写入 0/off，实验模型只在决策点统一有效策略，保留原 ELF 和指令时序。未改动生产配置。
- 每笔 SAVE 以线程、池、保护代和动态序号配对。预占与已计费之和不能超过 K。首次成功转移时把预占转为计费。转移前撤销才退还，转移后撤销仍计费。仅丢弃借用者时按存活 SAVE 继续跟踪。重复翻译、写应答、LOAD 和后续直接覆盖均不重复计费或退款。按保护代归属，跨代响应不影响新一代预算。
- 主指标为首个入口标记退休至客体退出的周期，包含计算、调用者实际恢复及结果导出。门内是逐次入口到返回标记的和，门外是两者之差。节省量取基线减候选。零借号对照沿用各自的历史 call-site→resume 计时口径，另报首次调用至退出，不跨协议汇总裸周期。
- 主矩阵 8 组 × 13 档 = 104 项，286 份输出。6 个新候选 × 3 档 = 18 项，18 份输出。3 个零借号对照 × 3 档 = 9 项，21 份输出。合计 **131 项、325 份输出，11 个 SPEC 程序、15 个不同函数、17 组负载**。六个普通程序筛查前缀、另加被动探针的六次配对复跑、定向功能测试均单列。
- [基线核验](replay/anchor.py)复核原八组 OFF/C0U 的 ROI 和逐调用窗口，均复现 12 月 13 日五方案归档。每种策略 521 个主矩阵调用，另见 [逐窗周期](results/main-grid/calls.csv)、[624 组两两差值](results/main-grid/comparisons.csv)。硬件禁借为本批基线，未重跑软件门。
- 104 项主实验共 15,283 笔整数预订，515 笔退款，14,768 笔成功转移，包含 14,439 笔退休和 329 笔转移后撤销。14,768 笔实际发送，12,893 条恢复 LOAD 退休。发送数属于 SQ 发送记录，不等于 DRAM 访问数。按请求重试的事件计数不等于独立阻塞周期。另报按指令去重的预算受限数。`drain` 是退休反馈，`complete` 是 SQ 完成回调。

## 八组结果

表中的最优值在当前输入上事后选取，只说明可达到的成绩，不能当作部署策略的泛化收益。

| 负载 | 最快档（并列均列出） | 最低 ROI | 比禁借省 | 固定 x=0、K 不限时 R−C |
|---|---|---:|---:|---:|
| mainSort · program | R0U、C0U | 83,419,562 | 115,340 | 0 |
| mainSort · dryer | R02、C02 | 187,158,448 | 177,549 | 0 |
| mainSort · byoudoin | R0U、C0U、R1U、C1U | 47,892,549 | 53,170 | 0 |
| fallbackSort · dryer | OFF | 437,201,702 | 0 | 0 |
| find_distortion | C0U | 214,375 | 267 | 14 |
| dct_luma_16x16 | 13 档并列 | 130,019,256 | 0 | 0 |
| SetupFastFullPelSearch | R0U、C0U | 11,237,164 | 47,966 | 0 |
| OneComponentChromaPrediction4x4 | C03 | 19,539,314 | 8,129 | 32,296 |

**放行和借号应分开评价。** fallbackSort 的 R0U 与 C0U 均为 437,577,739 拍，比禁借多 376,037 拍。这两档都转移 5 笔，4 笔转移后撤销，1 笔退休。唯一退休的借用者在 C0U 中提前 7 拍发射，但完整 ROI 持平。先前观察到的跨版本差异不能单独归因于 IQ 放行。各固定 x、K 下，三组 mainSort、fallbackSort、运动搜索和 DCT 的 R/C 完整 ROI 均逐对相同。

**K 的价值依赖输入。** mainSort 的 dryer 输入用 C02 比 C0U 少 41,695 拍，program 和 byoudoin 却以不限最快。运动搜索用 C03 只转移 12 笔，比 C0U 的 44 笔少 32 笔，却慢 100,568 拍。失真计算在 C02→C03 时节省 293 拍，R02→R03 时节省 205 拍。DCT 等一拍后，整数备份从 116 笔降到 0，所有档 ROI 不变。C0U 相对 R0U 门内省 79 拍，门外恰好多用 79 拍。

## 色度预测的第三笔预算

![两种等待时间下相对硬件禁借的 ROI 周期差](chroma/results/figure/chroma-xk.png)

[矢量图](chroma/results/figure/chroma-xk.pdf) · [原始绘图数据](chroma/results/summary.csv) · [详细分析](chroma/results/REPORT.md) · [原 228 条指令逐条配对](chroma/results/targets.csv) · [第一至第三笔借用者 PC 和动态偏移](chroma/results/charges_by_pc.csv)

| x | K 从 2 改为 3，R 省下的周期 | K 从 2 改为 3，C 省下的周期 | C 的额外收益 |
|---:|---:|---:|---:|
| 0 | −9,358 | +2,186 | +11,544 |
| 1 | +4,572 | −15,164 | −19,736 |

按历史调用号和函数体内从零起算的第 193 个偏移固定 228 条 `0xb754e c.add a2,a3`。13 档每档均核对 256 × 1,884 条客体指令的控制流，合计配对 2,964 个目标实例。内部前缀不计入偏移。没有按是否借号重新筛选。

- x=0，K=2 时全部 228 条目标加法都遭遇预算拒绝，最终用普通号。K=3 时全部借到 s2。C03 中 228 条均在各自 SAVE 退休前写回，发射相对 R03 平均提前 69.47 拍。两种放行下的前 3 笔均落在偏移 159、184、193。
- x=1，K=3 时 228 条目标全部改用普通号，第二笔变为偏移 189。第三笔仍来自 s2，由其他动态指令使用。C13 中有 189 次落在偏移 306，R13 中有 189 次落在偏移 300。C13 的目标加法比 R13 平均早 40.17 拍发射，完整 ROI 却多 9,691 拍。按 PC 相同或按静态借出顺序推断收益都会遗漏后续路径变化。
- C03 与 C0U 比，备份由 2,381 减至 768（−67.74%），退休恢复 LOAD 由 1,794 减至 768（−57.19%）。C03 的门内慢 539 拍，门外快 1,057 拍，合计快 518 拍，约 0.00265%。主要证据是以更少备份取得接近的完整周期。仅凭这一输入不能认定 K=3 普遍最优，也不能把整个门内差额归于一条指令。

## 浮点与新增函数

对每个真实客体运行 OFF、R0U、C0U。按预设规则，零借号组停在三档。下表的 G/F 最低余量是在函数体内客体指令 **Rename 分配之后** 采样、再按最终退休身份筛选得到的两个池的最少空闲号数。观测点处于普通分配成功之后，最低余量不能替代失败请求计数。附加采样只运行 C0U。原始与带探针的逐窗时间、提交记录、计费记录均逐字节一致。指令数和分支路径因回放方式不同，不合并成应用加速比。

| 应用与函数 | 完整调用次数 | 三组共同 ROI | 门内合计 | G/F 最低余量 | 函数体浮点目的操作数次数 |
|---|---:|---:|---:|---:|---:|
| [MILC reunit_su3](replay/pilots/milc/EVIDENCE.md) | 256 | 199,295 | 150,286 | 87 / 74 | 34,565 |
| [LBM LBM_performStreamCollide](replay/pilots/lbm/EVIDENCE.md) | 1 | 241,803,984 | 241,794,218 | 70 / 31 | 170,583,940 |
| [GROMACS inl1130_](replay/pilots/gromacs/EVIDENCE.md) | 1 | 3,172,029 | 3,161,940 | 53 / 22 | 1,987,119 |
| [ZEUSMP avisc_](replay/pilots/zeusmp/EVIDENCE.md) | 1 | 6,150,283 | 6,106,127 | 10 / 41 | 7,179,266 |
| [HMMER P7Viterbi](replay/pilots/hmmer/EVIDENCE.md) | 16 | 5,367,054 | 2,430,338 | 10 / 125 | 48 |
| [MCF primal_bea_mpp](replay/pilots/mcf/EVIDENCE.md) | 256 | 4,749,365 | 3,570,428 | 19 / 128 | 0 |

[新增负载三档](results/pilots-three/overview.csv) · [整次运行的浮点指令类别和资源计数](results/pilots-three/whole-run-counters.csv) · [正确路径与全部 Rename 余量](pressure/margins.csv) · [普通应用筛查](screen/summary.csv)

LBM 完整首轮网格回放共退休 60,918,560 条浮点乘加。计入错路指令的函数体内 FPR 最低余量为 29，限于最终退休样本时为 31。四个浮点或混合应用均包含实际浮点计算，但 131 项中均未观察到 FPR 借号。这里能证明这些输入下有余量，不能据此判断浮点提前放行在其他应用上没有价值。HMMER 保留原始输入生成和 16 次调用，预分配工作区。MCF 由真实图快照恢复。其余回放的参数、序号及副作用范围见各自证据。

候选调整依据为 test 输入执行情况。MILC 原候选 mult_su3_mat_hwvec 在完整 QEMU test 中计数为 0，改用实际调用 80,000 次的 reunit_su3 的前 256 次。GROMACS 在截取的程序前缀中未命中 inl0300_，改取实际命中的 inl1130_。ZEUSMP 选取第 4 次 avisc_，它是首个改变能量值的调用。未依据放行策略效果选择或删除样本。

六个普通程序另用历史 Rename 筛查模型进行有界观测，五个上限为 60,000,000,000 tick，ZEUSMP 为 367,479,309,500 tick。它们不属于保护门计时。旧统计有两次 ZEUSMP 缺号，本次有界运行只观测到一次，位于 bvalv3_ 的 0x18b66，该条指令在整数物理寄存器池缺号后最终退休。bvale_ 观测到分配后余量 0。MILC initialize_prn 最低余量 6，但本机 ELF 该函数未见 s/fs 目的写，单独封装不保证有可借候选。三者未纳入本批 17 组保护门数据。

[三组零借号对照](controls/summary.csv)合计 242,136 个调用三元组，逐次核对一致。BWaves pow 为 139,392 次、CalculiX LEN_TRIM 为 93,148 次、SoPlex strtok 为 9,596 次。初始控制驱动和外层验证脚本返回 1，原因是错误假设所有程序的 CPU numCycles 都等于退出 tick / 500 + 1。CalculiX 退出 tick 为 66,080,807,500，numCycles 为 132,161,617，与历史值逐项相同。修正独立校验器后，对同一批未改动的输出重新核对退出 tick、numCycles、simInsts、客体输出与全部窗口，[复核返回 0](checks/evidence.txt)。[各仿真退出码](checks/exits.csv)均为 0。

## 观测、验收与证据边界

- [功能回归](checks/status.tsv)的 97 项任务通过，[63 个寄存器的时序](checks/registers.csv)与上一批逐项一致。另有 [104 项配额与放行回归](checks/directed.csv)和 [12 项等待短测](checks/waits.csv)。混合压力测试 x=0、K 不限时，两组各转移 12 笔浮点备份，锁存组 12 条借用者在各自 SAVE 退休前写回，退休组为 0。缩小物理池的功能结果不计入真实应用的性能结论。
- [非分支冲刷与回归摘要](checks/evidence.txt)记录两种模式在翻译尚未结束时均保留 1 笔整数和 7 笔浮点备份、撤销 7 笔尚未转移的预订。
- [IQ 与 FU 直接观测](iqfu/README.md)另用只读探针重跑 C12、C13。第 4 次调用的第 1256 号指令在 C13 就绪后等待 25 拍，其中 20 拍自身有可用功能单元却被同操作类别的较老指令阻挡，5 拍是本池忙。两组与各自原始时序一致。这两次观测不计入 131 项，也不能据此推断修改仲裁可收回 15,164 拍。
- 原始证据保存在测试目录的 `build/runs/20261213-capture-x-k-01` 与 `build/runs/20261213-chroma-iqfu-01` 中。归档只含自有实验代码、汇总表、关键时序与验收摘要。未包含 SPEC 源码、输入、函数机器码、QEMU 参考输出、模拟器或完整调试轨迹。

## 离线核验

从仓库根目录运行。只需 Python 3.10 以上版本的标准库，不需要仿真器或 SPEC 环境。

```bash
suite=tests/test-progs/dasics/riscv-dasics-reg-protection
archive="$suite/experiments/2026-12-13-capture-x-k"
python3 -B "$archive/verify.py"
```

脚本从逐调用记录重算周期、两两差值与交互差值，核对保护代计费总数、历史 OFF/C0U 窗口、原 228 个目标及 IQ/FU 观测。最后检查第 4 次调用的 20 拍队首阻塞和 5 拍本池阻塞。客体参考比对的通过状态来自原仿真，离线脚本不能重新生成缺失的原始输出。色度预测的 7,296 条记录分存在 [锁存组](chroma/results/charges-C.csv)和[退休组](chroma/results/charges-R.csv)，其他指令明细分存在各档的 `instructions-*.csv` 中。

## 重跑条件与入口

1. 准备基线提交、工程的 RISC-V 构建工具链、SCons、Python 和 QEMU 用户态模拟器。模型为独立副本，补丁不应用到工作树。需要取得授权的 SPEC CPU2006 数据、客体 ELF 和参考输出。八组既有负载的 [protocol.json](replay/primary/protocol.json) 用 `@RUNS@` 表示测试目录的 `build/runs`，用 `@SPEC@` 表示 `SPEC_DIR`。恢复原客体目录、命令行和运行标记，避免路径变化改变 SE 栈布局。
2. 在仓库根目录以上述 `suite` 和 `archive` 为起点，选择尚未创建的批次名。`prepare.sh` 会从已记录的提交解包代码、应用 [实验补丁](replay/measurement.patch)，并复制运行脚本。以下命令用于独立工作目录，原始轨迹和已发布表格均不会被覆盖。
3. `XK_RELEASE` 分为 `capture` 与 `retire`，`XK_X` 为 0 或 1，`XK_K` 为 2、3、`unlimited`，短测另覆盖 0、1。运行器为每项设置独立的 `XK_LOG`，首行记录有效配置。未指定该变量时保留原有策略。由 [audit.py](replay/audit.py) 按线程、保护代和 SAVE 身份核对转移与退款。

```bash
set -euo pipefail
name=capture-x-k-repeat
export SPEC_DIR="${SPEC_DIR:?Set the absolute SPEC root}"
export V5_SPEC_ROOT="$SPEC_DIR"
export PYTHON_CONFIG=/usr/bin/python3-config
bash "$archive/prepare.sh" "$name"
cd "$suite/build/runs/$name"
bash record.sh build bash build.sh
bash record.sh regression bash regression.sh
bash record.sh directed python3 -B regress.py directed
bash record.sh waits python3 -B check_wait.py wait
bash record.sh redirect bash checks/tc.sh tc
bash record.sh baseline python3 -B primary/run.py --jobs 8 --versions C0U OFF R0U
python3 -B anchor.py
bash record.sh matrix python3 -B primary/run.py --jobs 8 --resume
bash summarize.sh main-grid
python3 -B chroma/analyze.py --jobs 4
python3 -B chroma/destination.py
```

构建与长仿真应按实际主机配额调节并行度。记录脚本将标准输出、错误、起止时间及退出码写入新批次的 `logs/`。绘图还需要 Matplotlib、Pillow 和 Noto Sans CJK。

- 六个新增客体先按[准备说明](replay/pilots/README.md)构建，再在新批次根目录执行下列命令。首次运行验证参考输出，第二次增加余量观测，核对时间与物理号活动。
- 零借号对照沿用 `20261211-concurrent-save-01/pressure/new/zero` 所指向的历史对象与参考，入口为 `bash controls/run.sh`。普通筛查依赖旧的 `20261206-real-function-prf-01/screen-source/build/RISCV_DASICS/gem5.opt`，用 `bash screen/run.sh zeusmp milc lbm gromacs hmmer mcf` 和 `python3 -B screen/summarize.py` 重建。
- IQ/FU 专项的采样边界、原始仲裁证据和重建前提见[观测说明](iqfu/README.md)。

```bash
pilots=(milc lbm zeusmp gromacs hmmer mcf)
bash record.sh pilots python3 -B primary/run.py --jobs 6 \
    --versions OFF R0U C0U --workloads "${pilots[@]}"
bash summarize.sh pilots-three --versions OFF R0U C0U --workloads "${pilots[@]}"
bash record.sh pressure python3 -B pressure/run.py --jobs 6 \
    --versions C0U --workloads "${pilots[@]}"
python3 -B pressure/verify.py margins.csv "${pilots[@]}"
```
