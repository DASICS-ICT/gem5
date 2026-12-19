# riscv-dasics-reg-protection

## 实验记录

- [2026-11-18 · 软件寄存器保护开销（标量分量、两种向量 ABI 与 VLEN）](experiments/2026-11-18-register-protection.md)
- [2026-11-22 · 硬件辅助调用门的周期收益与 B 改写 0、1、6、12 个 s 寄存器的影响](experiments/2026-11-22-proreg-roi.md)
- [2026-11-23 · 仅 G 与 G+F 调用门的配对测量：浮点保护的额外收益](experiments/2026-11-23-proreg-gf-roi.md)
- [2026-11-26 至 12-01 · 整数物理寄存器压力：调用收益反转、单个旧映射的代价与真实 strtok 的余量](experiments/2026-11-28-integer-prf-pressure.md)
- [2026-12-02 · 借出 s0、s1 的物理寄存器：双源恢复与第二个借号的收益](experiments/2026-12-02-register-borrowing.md)
- [2026-12-06 · v5_full 上五个真实函数的全组保护开销与借号计数](experiments/2026-12-06-v5-full-protection.md)
- [2026-12-06 · 完整 v5_full 上 bzip2 与 h264ref 真实函数的借号正负收益](experiments/2026-12-06-real-spec-borrowing.md)
- [2026-12-06 · mainSort 借用者的三阶段时序与大桶分段](experiments/2026-12-06-mainsort-timing.md)
- [2026-12-07 · mainSort 及四个真实函数的 0–8 拍等待扫描与软件门实测](experiments/2026-12-07-borrow-delay-sweep.md)
- [2026-12-07 · 共享计数器与真实函数借号收益，含软件门和 B 执行段对照](experiments/2026-12-07-adaptive-borrowing.md)
- [2026-12-07 · 单条动态指令借号与等待普通号的八对干预](experiments/2026-12-07-single-decision.md)
- [2026-12-09 · H.264 两个可信调用门的策略切换与留出帧五组周期对照](experiments/2026-12-09-h264-joint.md)
- [2026-12-09 至 12-10 · 每次调用的整数借号预算，含 H.264 七个宏块和 bzip2 三个输入](experiments/2026-12-09-loan-budget.md)
- [2026-12-11 · 单笔与并发 SAVE 的周期、固定等待 x=0–8 对照及分池限额回归](experiments/2026-12-11-concurrent-save.md)
- [2026-12-12 至 12-13 · 全部 GPR/FPR 的 SAVE 提前放行、回归与八组五方案对照，含 chroma 的 228 条动态指令](experiments/2026-12-13-scalar-capture.md)
- [2026-12-13 至 12-14 · SAVE 放行时机与 x、K 交叉实验，含新增浮点负载和色度预测的 IQ/FU 观测](experiments/2026-12-13-capture-x-k/README.md)
- [2026-12-18 至 12-19 · CLR.G.A 与 CLR.F.A：三种调用门的九档对照、BWaves 25 步和生产版回归](experiments/2026-12-18-clr-argument-mask/README.md)

## 测试范围

单 hart、RV64 的 DASICS 寄存器保护功能测试，覆盖 Sv39 下的
`A → B → A` 调用、`A → B → A → C → A` 顺序调用、整数与浮点寄存器保存/清零/恢复，以及各域的数据与跳转权限。
标量用例使用整数与浮点指令。向量实验另有普通 ABI 和向量调用变体两套受控 B，B 的内存访问仍走受 DASICS 检查的标量路径。

## 研究前提

借号与延迟恢复实验遵循 ISA 文档的[固定帧与地址空间约定](../../../../docs/dasics-register-protection-isa.md#frame-contract)。
可信软件固定 `DASICS_CONTEXT_BASE`，禁止 B 访问帧及其别名，防止其他代码改写活槽。
操作系统不切换地址空间，保持 `satp`、整帧的物理页映射和读写权限不变。
允许 TLB 未命中和正常的页表遍历。

这些条件在允许借号前建立，覆盖整个保护过程，并延续到所有活槽的恢复或直接覆盖均已在
正确路径上提交、所有在途备份写入均已完成。人为改变帧基址或 `satp` 的定向测试只用于
验证异常边界，单独报告，不纳入正常调用的性能结论。

## 复现

在仓库根目录执行：

```bash
make dasics-test TEST=riscv-dasics-reg-protection CPU=v5_full
```

```bash
make dasics-clean TEST=riscv-dasics-reg-protection
```

使用现有 `build/RISCV_DASICS/gem5.opt` 和
`configs/dasics/riscv_dasics_o3_v5_full.py`。输出位于本目录
`build/m5out-o3/v5_full/`。运行器并行启动各功能用例，每项超时为 60 秒。
每项均要求进程退出码为 0，并出现对应的客体成功标记；全部满足才打印绿色 `OK`，
失败或超时显示红色 `FAIL/TIMEOUT`。

软件门 `normal` 的 `config.ini`、`stats.txt`、`run.log` 和 `case-result.json` 位于上述目录。
其他用例分别写入同名子目录。`result.json` 汇总全部用例的退出码和客体成功标记。
根 Makefile 从 `run-result.txt` 读取软件门 `normal` 的总周期，包含启动和自检。
本组用例用于功能验收；软件门的每次调用开销见下文的 ROI 测量。

## 可信调用门的借号策略

`regloan.cfg G, F` 按整数池、浮点池的顺序设置当前线程的借号策略。可信 U/S 调用门可分别选择立即借（0）、固定等待 1–13 拍、`auto` 或 `off`。普通物理号始终优先，`LEAVE` 恢复 CPU 默认策略。每个池的 AUTO 计数器在调用之间保留历史。

从本用例目录运行专用回归，输出目录须为新目录。用例覆盖可信执行、非法编码、误预测撤销，以及受控压力下的双池策略。[回归入口](regloan_cfg/run.py)

```bash
python3 -B regloan_cfg/run.py build/runs/regloan-cfg-check
```

## 两个不可信目标的顺序调用

`sequence-sw` 与 `sequence-gf` 在一次启动中执行 `A → B → A → C → A`。
可信门逐轮设置当前目标的代码跳转区间和私有栈读写区间。软件门对 `s3/fs3`
执行保存、清零和恢复，硬件门使用掩码 `0x008` 的两条 `PROREG` 和一条 `LEAVE`。
B 和 C 均检查入口零值、使用自己的栈并改写寄存器。A 在 B 返回后检查第一次恢复值，
再更新两个寄存器。C 返回后，A 检查第二次恢复的是更新后的位模式。[自检汇编](src/sequence.S)

| 独立异常用例 | 预期由 DASICS 拒绝的操作 |
| --- | --- |
| `sequence-b-read-c`、`sequence-c-read-b` | B 读取 C 的栈、C 读取 B 的栈 |
| `sequence-b-jump-c`、`sequence-c-jump-b` | B 跳入 C 的代码、C 跳入 B 的代码 |

两个栈分别占用一个 4 KiB 的 U 态可读写页。B、C 位于同一 U 态可执行页，使用
互不重叠、按 8 字节对齐的 DASICS 跳转区间。异常用例逐项核对
U 态来源、`mcause`、故障指令 `mepc`、目标地址 `mtval` 和 `DASICS_FREASON`。

### 整条链的周期对照

在仓库根目录执行以下命令，使用已构建的 DASICS 版 gem5。

```bash
case_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
batch="$case_dir/build/runs/sequence-roi-$(date +%Y%m%d-%H%M%S)"
make -j8 -C "$case_dir/src" sequence-roi &&
    python3 -B "$case_dir/check_sequence.py" --outdir "$batch/checks" &&
    python3 -B "$case_dir/measure_sequence.py" --outdir "$batch/measurements"
```

两种门各预热 128 条完整链。短用例检查两次恢复值，并用 4 条计时链验证 B、C 的
提交次序和边界指令数。正式用例分别在同一对 `m5_work_begin/end` 之间执行 1,024
和 4,096 条链。每链周期取整个 ROI 周期除以链数，包含 B、C 的栈操作、两轮授权与
撤销、A 在两次调用之间更新寄存器，以及两版共用的循环指令。每链节省比例以软件门
的每链周期为分母。

全组对照保护 `s0–s11` 与 `fs0–fs11`，两组掩码均为 `0xfff`。先用独立功能
用例检查每个寄存器的入口值和恢复值。计时用例沿用上一组的 B/C 函数体，
每个函数只改写 `s3/fs3`，调用顺序、边界、栈和批长相同。

```bash
case_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
batch="$case_dir/build/runs/sequence-full-roi-$(date +%Y%m%d-%H%M%S)"
make -j8 -C "$case_dir/src" sequence-full-roi &&
    python3 -B "$case_dir/check_sequence.py" --full --outdir "$batch/checks" &&
    python3 -B "$case_dir/measure_sequence.py" --full --outdir "$batch/measurements"
```

## 地址与内存布局

ELF 从物理地址 `0x80000000` 开始装载。U 态使用 Sv39，ASID 为 0，
虚拟地址与物理地址数值相同，实际经过三级页表和 4 KiB 叶页翻译。
PTE 的 A/D 位在进入 U 态前设置，页表建立不纳入后续调用测量。

下表给出单目标调用用例的布局。

| 区域 | 布局与权限 |
| --- | --- |
| 可信 A 代码 | U 态可读、可执行；UMainBound 只覆盖该代码区 |
| B 代码 | 独立代码页，U 态可读、可执行 |
| `.dasics_context` | 独立 4 KiB 页，U 态可读写、不可执行，开头放置 512 字节共享保存帧 |
| A 栈 | 独立 4 KiB 页，U 态可读写、不可执行 |
| `.bss.b_stack` | 独立 4 KiB 页，U 态可读写、不可执行；静态分配并复用 |
| 输入、输出 | 独立数据区域，U 态可读写、不可执行；调用时由 LibBound 限制 B 的权限 |
| M 态启动、页表、诊断数据 | 不建立 U 态映射 |
| 代码间及栈周围的保护页 | 不映射 |

两个栈均向低地址增长，初始栈指针指向区域上界，保持 16 字节对齐。
启动时设置 `DASICS_CONTEXT_BASE（0x8B4）` 为上下文页的虚拟地址，
`UMainCfg=0x2`，不关闭 U 域的各项 DASICS 检查，`LibCfg=0`。
M 态一次性设置 `JumpBound0=[untrusted_start, untrusted_end)`、`JumpCfg=1`，
允许 B 在自身代码页内跳转；返回可信门由 `ReturnPC` 授权。
主配置及可信区边界由 M 态初始化和回读；`UMainCfg/UMainBound` 的 CSR 编码要求
至少 S 态权限，可信 U 态也不能直接访问。U 态自检读取 ContextBase、
LibCfg 和 JumpCfg，并对五个数据页使用同一偏移的不同标记检查意外别名。
当前 DASICS 地址比较器仍使用配置默认的 50 位地址宽度，不随 `satp.MODE`
自动切换为 Sv39 的 39 位；本测试使用的低地址在两者下表示一致。

## 上下文保存帧

软件门和硬件 SAVE/LOAD 共用 `DASICS_CONTEXT_BASE` 指向的帧。下表的 `n`
是 RISC-V 架构寄存器编号，每个槽保存 8 字节原始值。[共享 ABI 定义](../../../../include/gem5/asm/riscv/dasics_frame.h)

| 寄存器 | 相对基址的字节偏移 | 示例 |
| --- | ---: | --- |
| `x1–x31` | `8 × (n − 1)` | `ra +0`、`sp +8`、`s0 +56`、`s1 +64`、`s2 +136` |
| `fcsr` | `248` | 占用一个 8 字节槽 |
| `f0–f31` | `256 + 8 × n` | `f0 +256`、`fs0 +320`、`fs1 +328`、`fs2 +400` |

启用 O3 借号后，符合条件的单目的整数 ALU 或标量浮点运算在本类空闲表耗尽时，
可以借用同类受保护的物理号。整数压力配置的 `--borrow-candidates N` 按
`s0`、`s1`、其余可写整数寄存器的架构编号排序。0、1、2 和 31 分别对应
关闭整数借号、仅 `s0`、`s0/s1` 和全部可写 GPR。浮点候选为 `f0–f31`。
整数池与浮点池分别预订物理号。同一池内多条 SAVE 可以同时在途，每个物理号
在一次预订中只交给一个借用者。可用候选、Rename 带宽、ROB、IQ 和 SQ 容量
共同限制并发度。每笔 SAVE 首次把旧值锁存到自己的 SQ 项并完成恢复来源转移后，
IQ 即解除对应借用者的 SAVE 等待。普通源和执行端口仍须就绪，目的物理号在实际
写回后才就绪。LEAVE 只等待较老借号的恢复来源转移，恢复 LOAD 可在翻译和权限
检查通过后从身份、槽地址和物理地址均匹配的 SQ 项转发。

O3 参数 `dasicsMaxPendingBorrows = [G, F]` 分别限制整数池、浮点池的活动借号笔数。
默认 `[0, 0]` 让两池都按可用资源借号，`[0, 2]` 只限制浮点池，`[1, 1]`
允许整数和浮点各有一笔同时在途。每笔从 Rename 预订物理号开始计数，
直到对应借用指令退休或冲刷清理完成。SAVE 退休时若借用指令仍在途，仍占一个名额。
普通物理号始终优先分配。等待拍数 `x` 和单次调用累计借号预算 `K` 是独立的实验变量。
直接运行 DASICS 裸机或 DASICS SE 配置时，可在 ELF 路径前传入
`--max-pending-borrows G F`。生效值记录在 `config.ini` 的 `[system.cpu]`
下，字段名为 `dasicsMaxPendingBorrows`。

一条恢复 LOAD 对应一个不同的源寄存器，`x8` 与 `f8` 分别恢复；
三个源均驻留内存的 FMA 会在客体前插入三条 LOAD。内部搬运使用 64 位原始值。
切换到此 ABI 时须重编调用门及 ELF；
使用 256 字节帧的历史实验可在提交 `736e37ea03` 复现。

在单 hart `v5_full` 上，单比特回归使用 `PROREG.G.C` 保护指定寄存器，
检查 B 的首次读取、硬件 SAVE 使用的原值和槽地址，以及 LEAVE 后 A 首次读取的恢复值。
以下命令验证 `t0(x5)`。把 `GPR_INDEX` 改为 1 到 31 可选择其他寄存器。

```bash
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=gpr GPR_INDEX=5
```

连续调用回归检查 A 在两次调用之间未访问 `s0` 时，第二次 `LEAVE` 后的首次读取
仍从第一轮的固定槽恢复。两次调用合计应只有一条 SAVE 和一条恢复 LOAD。

```bash
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=sequential-calls
```

浮点短测使用 48 个浮点物理寄存器，位于 `PROREG.F.C` 掩码高半部的第
`FPR_INDEX` 位选择 `f0–f31`。以下命令分别检查单源原始位和三源 FMA。

```bash
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=fpr FPR_INDEX=8
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=fpr-fma-free0
```

同时耗尽两个物理寄存器池的回归使用一个阻塞退休的加载和相互独立的整数、浮点目的写。
检查器按动态 SAVE 序号核对预订、放行和恢复，并检查同一池及跨池的 SAVE 在 ROB 内重叠。
默认不限额的混合用例还检查延迟翻译：每条 SAVE 首次读取旧物理号时把原始位锁存在
自己的 SQ 项，翻译重试直接使用相同数据。两池都须有借用者在翻译重试前发射。

```bash
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=concurrent
make dasics-test TEST=riscv-dasics-save-prefix CPU=v5_full SAVE_CASE=concurrent MAX_PENDING_BORROWS="2 4"
```

分池限额的 20 个用例可用同一入口批量运行或从原始轨迹复核。另有定向用例检查
SAVE 先于借用者派发而退休、跨池同拍反序锁存、翻译期间的非分支冲刷及 AUTO 训练。
[限额矩阵](../riscv-dasics-save-prefix/regressions/README.md) ·
[派发与冲刷回归](../riscv-dasics-save-prefix/regressions/edges/README.md)

上述回归验证的是 Rename 能看到的指令源操作数。模拟器通过 `ThreadContext`
隐式读取参数的路径（例如 semihosting、SE 系统调用）尚未接入按需恢复。
在小整数物理寄存器池中，同时保留许多旧值时，队首需要整数目的号的
`ld` 会等待普通空闲表。这个组合的前进性仍待验证。

## 调用契约

| 寄存器 | 进入 B | 返回 A |
| --- | --- | --- |
| `a0` | 输入缓冲区地址 | 整数校验和 |
| `a1` | 输出缓冲区地址 | 不约定 |
| `a2` | 元素数量 | 不约定 |
| `fa0` | 双精度计算参数 | 浮点校验和 |

入口门保存 A 的上下文，清零不承载授权参数或运行必需状态的寄存器，
切换到 B 栈，并将 B 的私有 `fcsr` 设置为 RNE、异常标志为 0。
三个 LibBound 的地址在 `valid=0` 时更新，随后设置 `LibCfg=0xBBA`：

| 组 | 地址范围 | B 的权限 |
| --- | --- | --- |
| 0 | 输入区前 64 字节 | 只读 |
| 1 | 输出区完整 4 KiB 页 | 读写 |
| 2 | B 栈完整 4 KiB 页 | 读写 |

A 栈及保存区不授予 B。输出页包含测试观察区和计算结果，观察区不属于 A 的保存帧。

`DASICSCALL.J` 自动将 `ra` 和 `ReturnPC` 写为 `PC+4`，可信返回门位于该地址。
链接器计算跨代码段的调用编码，并断言返回门紧邻调用指令。
返回门的第一条指令读取 ContextBase，随后才访问保存帧，不依赖 B 返回时的 `sp/gp/tp`。
返回时以掩码 `0x888` 清除上述三个 LibBound 的 `valid` 位，`LibCfg` 变为 `0x332`，
六个边界地址保留。随后恢复 A 的上下文和 `fcsr`，保留 `a0/fa0` 返回值。

同一线程的连续调用共用一个固定帧。若 A 在 `LEAVE` 后还没有读取或覆盖已备份的寄存器，
下一次受保护调用可继承这份备份，[研究前提](#研究前提)跨调用延续。
已接管恢复责任的 SAVE 可以跨冲刷保留原翻译并排空，普通错路存储仍撤销。
带活跃保护或延迟恢复状态的线程不支持导出检查点或切换 CPU。

## 用例与检查

| 用例 | 操作 | 成功判据 |
| --- | --- | --- |
| `normal` | 软件门连续执行两次受保护调用 | 参数、入口清零、结果、A 上下文恢复及边界撤销均符合预期 |
| `normal-proreg` | 硬件保护 `s0–s11`，软件保护 `fs0–fs11` | 整数槽保留哨兵，浮点槽包含 A 的原始位模式 |
| `normal-proreg-gf` | 硬件同时保护 `s0–s11` 和 `fs0–fs11` | 每次返回的一条 `LEAVE` 恢复全部 24 个寄存器，24 个保存槽均保留哨兵 |
| `context-read` | B 读取 A 保存帧 | 预期的 DASICS 读异常，目的寄存器及目标数据不变 |
| `context-write` | B 写入 A 保存帧 | 预期的 DASICS 写异常，目标数据不变 |
| `stack-read` | B 读取 A 栈 | 预期的 DASICS 读异常，目的寄存器及目标数据不变 |
| `stack-write` | B 写入 A 栈 | 预期的 DASICS 写异常，目标数据不变 |

三个正常用例使用同一段 B 代码和相同的三个 LibBound，连续调用两次，每轮使用不同的寄存器和 `fcsr` 种子。
在 `normal-proreg-gf` 中，可信入口依次执行 `PROREG.G.I 0xfff` 和 `PROREG.F.I 0xfff`，返回门执行一条 `LEAVE`。
A 逐项核对 12 个整数原值和 12 个浮点寄存器的原始 64 位值，
并独立检查保存帧中各槽的内容。三种门均通过软件保存并恢复 `fcsr`。
B 在使用临时寄存器前，将全部 GPR、FPR 和入口 `fcsr` 记录到授权输出区；
A 据此检查授权参数、B 栈指针、返回地址及其余寄存器清零。

输入为四条 `{uint64_t, double}` 记录，两个字段均依次为 1、2、3、4，
浮点参数为 2.0。B 将整数加 1、浮点数乘 2，写入输出记录，返回
`a0=14`、`fa0=20.0`。返回前主动覆盖 `s0–s11`、`fs0–fs11`、`gp/tp`、
`fcsr`，并将 `sp` 置零，检查可信返回门能独立定位保存帧并恢复 A。
A 还检查输入未改变、B 栈可读写、A 栈哨兵不变、三个 `valid` 已清零且边界地址保留。

四项负向用例各自从启动开始运行。故障地址仍有有效 U 态页表映射，必须产生
`mcause=24`、`MPP=U`、精确的故障 `mepc/mtval`，且 `FReason` 为读异常 2
或写异常 3。M 态处理程序核对目的寄存器、A 保存帧和 A 栈目标未改变，
以及调用 CSR 状态后，直接通过 Semihosting 退出，不恢复 A 或继续执行 B。

## ROI 测量

在仓库根目录执行。每次使用新的批次目录保存原始结果。

```bash
test_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
make -j8 -C "$test_dir/src" roi
python3 "$test_dir/measure.py" --jobs 8 --outdir "$test_dir/build/runs/roi-$(date +%Y%m%d-%H%M%S)"
```

四种调用门模式均使用 v5_full O3、Sv39 和三个 LibBound，并保留相同的控制状态处理、独立栈、私有浮点环境及边界设置与撤销。

| 模式 | 进入 B 前的数据保护操作 | 返回后的数据保护操作 |
| --- | --- | --- |
| `boundary`（B） | 无 | 无 |
| `save`（S） | 保存 24 个寄存器 | 无 |
| `restore`（SR） | 保存 24 个寄存器 | 恢复 24 个寄存器 |
| `software`（SCR） | 保存 24 个寄存器，清零 55 个寄存器 | 恢复 24 个寄存器 |

四组的 A 循环、门入口、B 入口、ROI 标记和数据页地址一致。门内指令地址随指令数量变化。前三组仅用于性能归因；完整寄存器保护采用 SCR。计时用 B 仅使用调用者保存寄存器，故 S 组能够在不恢复保存帧的情况下完成相同计算。

空负载直接返回整数零和浮点零。固定计算负载处理四条记录并返回 14 和 20.0。各组在同一调用点预热 128 次，然后在可信 U 态循环外用一对 `m5_work_begin/end` 包围 1024 或 4096 次调用。固定成本包括循环控制和结束前的返回值捕获。初始化、入口快照和结果校验均在计时区间外。BEGIN 事件重置统计并保留缓存和预测器状态，END 事件导出区间统计。

以同一负载和循环长度的 ROI 周期除以调用次数得到各模式的每次调用周期。保存取 S−B，恢复取 SR−S，清零取 SCR−SR。清零的差值包含由保存与恢复间隔改变引起的流水线效应。三个差值之和等于完整保护增量 SCR−B。

运行器核对 tick 差、实际 CPU 时钟周期、`simTicks` 与 `numCycles`。S−B、SR−S、SCR−SR 的每次提交指令差应分别为 24、24、55；各模式下固定计算比空负载多 53 条提交指令。用 1024 与 4096 次调用比较各分量，并以 1% 为总增量收敛阈值。每个作业保留 `run.log`、`config.ini`、`roi.json` 和 `roi-stats.txt`；批次内的 `results.csv` 和 `summary.csv` 分别记录原始统计及差值。

### 整数硬件辅助门配对测量

```bash
test_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
make -j8 -C "$test_dir/src" proreg-roi
python3 "$test_dir/measure.py" --comparison proreg --jobs 8 \
    --outdir "$test_dir/build/runs/proreg-roi-$(date +%Y%m%d-%H%M%S)"
```

在同一批次比较 `software` 和 `proreg` 两种门。空函数和固定计算各预热 128 次，分别测量 1024 和 4096 次调用。
`summary.csv` 的 `saved_cycles_per_call` 为软件门与硬件辅助门的 ROI 周期差除以调用次数。
每个配对应少提交 34 条指令，其中包含 12 条加载和 12 条存储；同一负载以 4096 次调用为参照，两个批长的周期节省量相对偏差应在 1% 以内。

### 浮点保护的额外收益

```bash
test_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
make -j8 -C "$test_dir/src" proreg-gf-roi
python3 "$test_dir/measure.py" --comparison proreg-gf --jobs 8 \
    --outdir "$test_dir/build/runs/proreg-gf-roi-$(date +%Y%m%d-%H%M%S)"
```

两组都用 `PROREG.G.I` 保护整数寄存器。`proreg` 门用软件保存、清零和恢复 `fs0–fs11`，
`proreg_gf` 门用 `PROREG.F.I 0xfff` 保护它们，返回时两类映射共用一条 `LEAVE`。
空函数与固定计算均预热 128 次，分别测量 1024 和 4096 次连续调用。
`summary.csv` 的 `saved_cycles_per_call` 等于仅 G 门与 G+F 门的 ROI 周期差除以调用次数。
每对预期少提交 35 条指令，其中包含 12 条加载和 12 条存储。

### B 在返回前改写受保护的整数寄存器

两种调用门始终保护全部 `s0–s11`。B 设置好 `a0/fa0` 后执行 12 条独立的整数立即数写，再返回。
前 `k` 条写 `s0` 起的连续寄存器，剩余位置写返回前已用完的临时或参数寄存器。`k` 取 0、1、6、12。
本轮 0 档也执行 12 条写；按同一负载和批长计算相对 0 档的节省量变化。

```bash
test_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
batch="$test_dir/build/runs/clobber-roi-$(date +%Y%m%d-%H%M%S)"
make -j32 -C "$test_dir/src" clobber-roi ROI_COUNTS="4 1024 4096"
python3 "$test_dir/check_clobber.py" --jobs 16 --outdir "$batch/checks" &&
    python3 "$test_dir/measure.py" --comparison clobber --jobs 32 --outdir "$batch/measurements"
```

短用例检查 B 实际提交的写指令和返回后 A 的自检结果。计时用例分别测量 1024 和 4096 次调用，
在 `measurements/summary.csv` 中给出两种门的周期、每次调用的节省量和相对同批 0 档的变化。

### B 在返回前改写受保护的浮点寄存器

比较仅 G 与 G+F 两种门。B 在返回前把 `0x5a5` 放入 `t6`，用 12 条 `fmv.d.x` 写入相同的原始位模式。
编号从 0 开始，第 `i` 条在 `i < k` 时写 `fs<i>`，其余写 `ft<i>`。四档均保留 `a0/fa0` 的返回值。

```bash
test_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
batch="$test_dir/build/runs/fp-clobber-roi-$(date +%Y%m%d-%H%M%S)"
make -j32 -C "$test_dir/src" fp-clobber-roi ROI_COUNTS="4 1024 4096"
python3 "$test_dir/check_clobber.py" --fp --jobs 16 --outdir "$batch/checks" &&
    python3 "$test_dir/measure.py" --comparison fp-clobber --jobs 32 --outdir "$batch/measurements"
```

短用例核对 ELF 中浮点写的目的寄存器、提交轨迹和返回后的寄存器自检。
`measurements/summary.csv` 的 `saved_cycles_per_call` 是同档仅 G 减去 G+F 的每调用周期差，
`change_vs_zero_cycles_per_call` 则以同一负载、同一批长下全部写 `ft0–ft11` 的 0 档为参照。

### v5_full 热态基线

2026-11-18，单 hart、2 GHz，五项功能回归和八组 ROI 测量通过。单位为周期/次。

| B 负载 | 调用次数 | 完整软件保护 | 边界对照 | 保护增量 |
| --- | ---: | ---: | ---: | ---: |
| 空函数 | 1024 | 325.0322 | 238.0322 | 87.0000 |
| 空函数 | 4096 | 325.0081 | 238.0081 | 87.0000 |
| 固定计算 | 1024 | 347.0449 | 261.0439 | 86.0010 |
| 固定计算 | 4096 | 347.0112 | 261.0110 | 86.0002 |

两种批长的增量偏差分别为 0% 和 0.000852%。八组 ROI 的 L1D demand 访问全部命中，Store Queue 转发均为零。gem5 对值为零的缓存统计可省略输出；解析器以访问数、命中数与缺失数核对。结论适用于该预热负载和配置。

两种模式各用 4 次调用重放，轨迹中均有 4 次完整门调用在 ROI 内提交。计时端点取 marker 触发退出事件的 tick，本次轨迹中 marker 在其后 2 个 CPU 周期提交。详细记录见[测量汇总](build/runs/20261118-roi-02/measurements/summary.csv)和[轨迹验收](build/runs/20261118-roi-02/trace-validation.json)。

### 保存、清零与恢复的配对增量

2026-11-18，本机以最多 8 路并行完成四种模式、两种负载和两种批长，共 16 个作业。表中单位为每次调用增加的 CPU 周期。

| B 负载 | 调用次数 | 保存（S−B） | 清零（SCR−SR） | 恢复（SR−S） | 总计（SCR−B） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 空函数 | 1024 | 24 | 42 | 21 | 87 |
| 空函数 | 4096 | 24 | 42 | 21 | 87 |
| 固定计算 | 1024 | 24 | 41.000977 | 21 | 86.000977 |
| 固定计算 | 4096 | 24 | 41.000244 | 21 | 86.000244 |

各组的 ROI 周期与 tick 区间一致，20 项提交指令差校验全部通过。B 和 SCR 的 8 项总周期逐项复现前次热态基线。16 项的 L1D demand 缺失数和 Store Queue 转发数均为零。4096 次调用时，加入清零使每次调用增加 41–42 个周期，约占总保护增量的 48%。该差值包括清零指令与其他操作在 O3 流水线中的重叠效应。

四组原始周期及配对增量见[分量汇总](build/runs/20261118-components-01/measurements/summary.csv)，与前次基线的逐项对照见[复核记录](build/runs/20261118-components-01/review.json)。

## 向量 ABI 保护

从仓库根目录运行以下命令。每档 VLEN 先验收两套 ABI 的功能，再执行 2 种 ABI × 2 种门 × 2 个负载 × 2 个批长的配对测量。

```bash
test_dir=tests/test-progs/dasics/riscv-dasics-reg-protection
make -j18 -C "$test_dir/src" vector-roi-all
python3 "$test_dir/vector_measure.py" --vlen 128 256 512 1024 --jobs 8 \
    --outdir "$test_dir/build/runs/vector-$(date +%Y%m%d-%H%M%S)"
```

| 接口 | 软件保护门 | 匹配的对照门 |
| --- | --- | --- |
| 普通 LP64D | 进 B 前清零整个 v0–v31，返回时向量数据可被覆盖 | 同一标量接口，省去向量清零 |
| 向量调用变体 | 保存 v1–v7 和 v24–v31，清零除 v8 外的 31 个寄存器，返回时恢复这 15 个寄存器 | 同样用 v8 传参与返回，计时 B 自行遵守该变体的保存约定 |

两套接口都执行完整整数与浮点保护，并保留三个数据边界、独立栈、私有 fcsr。向量实验的门在返回时统一将 vstart 置零。vcsr 在启动时初始化。B 使用 e64、m1 和一个完整向量（vl=VLEN/64），相应有 2、4、8、16 个有效元素。清零门先以 e8、m8、VLMAX 清除整组，然后切回 B 的配置；两条配置指令均计入保护开销。变体保留 v8，在 m1 下分别清除 v9–v15。15 个寄存器单向搬运量为 240、480、960 或 1920 字节，按 8、4、2、1 的自然对齐组保存与恢复。保存区使用独立的 Sv39 私有页，通过 ContextBase 加固定偏移定位。

功能探针给全部寄存器的各个 64 位元素写入互异的非零值，再以 vl=1 调用保护门。B 检查原活动范围之外的元素是否也被清除，变体还逐位检查 v8 入参。B 主动覆盖 15 个保存寄存器并生成新的 v8 返回值，随后 A 检查整组恢复与完整返回值。

在可信 U 态预热 128 次后，测量 1024 或 4096 次调用。变体传入 v8，第 i 个元素为 11+i（i 从 0 起）；空函数原样返回，固定计算函数执行相同的四条标量记录计算，再把每个向量元素加一。普通 ABI 始终通过标量参数和返回值传递计算结果。每个增量均在相同 VLEN、ABI、负载、批长下由保护组减去对照组。输出目录下按 `vlen-<位数>/` 保存作业，根目录的 `summary.csv` 汇总各组增量与收敛情况。

### VLEN=128 的热态结果

2026-11-18，v5_full O3，2 GHz。单位为每次调用的 CPU 周期。对照与保护均已启用整数及浮点寄存器保护。

| ABI | B 负载 | 对照（4096 次） | 保护（4096 次） | 保护增量（4096 次） | 保护增量（1024 次） |
| --- | --- | ---: | ---: | ---: | ---: |
| 普通 | 空函数 | 330.0083 | 344.0100 | 14.0017 | 14.0068 |
| 普通 | 固定计算 | 352.0117 | 361.0144 | 9.0027 | 9.0107 |
| 向量变体 | 空函数 | 331.0081 | 359.0105 | 28.0024 | 28.0098 |
| 向量变体 | 固定计算 | 353.0449 | 377.0144 | 24.0032 | 24.0127 |

两个功能探针与 16 个计时作业通过。普通 ABI 每次多提交 6 条指令和 34 个微操作，向量变体多提交 30 条指令和 73 个微操作。两种批长下各配对增量的最大相对差为 0.090%。本批 ROI 中 L1D demand 缺失和 Store Queue 转发均为零。这里的增量衡量相同 ABI、相同 B 负载下，向量保护对整次调用的影响。详细记录见[结果汇总](build/runs/20261118-vector-abi-01/results/summary.csv)及[动态指令与静态门代码核对](build/runs/20261118-vector-abi-01/review.json)。

### 向量长度对增量的影响

下表来自同一批次，取 N=4096，单位为相对同宽度、同 ABI 对照门的周期/次。128 位是模型默认配置；256、512、1024 位使用同一套 v5_full 参数，仅调整 ISA 的 VLEN。ELEN 和缓存行大小分别固定为 64 位、64 字节。

| VLEN（位） | 变体单向保存量 | 普通：空函数 | 普通：固定计算 | 变体：空函数 | 变体：固定计算 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 128 | 240 B | 14.0017 | 9.0027 | 28.0024 | 24.0032 |
| 256 | 480 B | 14.0017 | 9.0027 | 28.0024 | 24.0032 |
| 512 | 960 B | 14.0017 | 9.0027 | 28.0024 | 24.0032 |
| 1024 | 1920 B | 14.0017 | 9.0027 | 29.0024 | 25.0032 |

8 个全宽功能探针和 64 个计时作业通过。128 位的 16 个作业逐项复现前次已记录的 ROI 计数。1024 与 4096 次调用的增量差异均小于 0.1%。所有 ROI 的 L1D demand 缺失、Store Queue 转发均为零。

普通 ABI 的额外工作始终为 6 条提交指令、34 个微操作。变体始终为 30 条、73 个；宽度改变了每次传输的数据量。VLEN=1024 时，一个寄存器占两条缓存行，变体保护相对自身对照的 L1D demand 访问数从 30 次/调用增至 60 次/调用，两种负载的周期差均增加 1。这些数字描述 gem5 当前向量执行与访存时序下的热态结果。

[测量汇总（含两种批长、对照组与保护组）](build/runs/20261118-vector-widths-01/results/summary.csv) · [4096 次调用的四宽度对比](build/runs/20261118-vector-widths-01/width-comparison.csv) · [最终全宽功能验收](build/runs/20261118-vector-widths-01/final-functional/checks.json)

## 源码阅读

1. [context.h](src/context.h) 和 [link.ld](src/link.ld) 定义保存帧及各页的位置。
2. [runtime.inc](src/runtime.inc) 的 `_start` 建立 Sv39 映射并进入 U 态，`machine_trap_handler` 负责异常检查和退出。
3. [gate.inc](src/gate.inc) 的 `protected_gate` 和 `return_gate` 由功能测试与计时程序共用。[功能测试](src/riscv-dasics-reg-protection.S) 包含 A 的检查和 B 的隔离探针。
4. [计时程序](src/riscv-dasics-reg-roi.S) 的 `roi_loop` 调用门，`roi_work_begin/end` 标记测量区间。[全系统配置](../../../../configs/dasics/riscv_dasics_reg_protection_o3_v5_full.py) 处理事件，[measure.py](measure.py) 配对检查并汇总结果。
