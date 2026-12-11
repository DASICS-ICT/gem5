# 并发 SAVE 策略扫描的复现方法

本目录对应 12 月 11 日的 **134 个并发模型配置**。固定等待 x 占 77 项，累计预算 K 占 30 项，自适应对照占 27 项。相同负载在不同实验中可能使用不同门 ELF、工作目录和软件基线。重跑的比较对象是[原批次逐项结果](../compare/comparison.csv)，固定 x 同时比较[完整周期表](../x/x-sweep.csv)。

## 只读复核

以下命令从仓库根目录执行。只核对已发布表格时，运行第一条 Python 命令即可，无需模拟器、私有输入或历史日志。持有原始批次时，第二条命令从 12 月 6–10 日的配置恢复客体协议，第三条从 12 月 11 日的退休轨迹和客体输出独立重算。

```sh
suite=tests/test-progs/dasics/riscv-dasics-reg-protection
archive="$suite/experiments/2026-12-11-concurrent-save"
model="$archive/sweep-model"
runs="$suite/build/runs"
raw="$runs/20261211-concurrent-save-01/sweep/cases/concurrent"

python3 -B "$archive/verify.py"
python3 -B "$model/replay.py" inspect --runs "$runs"
python3 -B "$model/replay.py" check --runs "$runs" --cases "$raw" --jobs 4
```

原始批次的 `check` 应输出 134 项通过。每项都检查客体零退出、参考输出、客体可见 argv/cwd/env、时钟和寄存器资源、调用数、ROI、门窗口及退休 SAVE/LOAD。77 个 x 配置还检查整程序周期。30 个 K 配置逐代配对整数 SAVE 的预订、冲刷或退休，核对预订峰值、同拍预订数及累计收费值。独立函数从首个退休的入口标记计到调用者退出。联合 H.264 从第 199 次宏块入口计至第 206 次，并与 QEMU 保存的 294 次调用序列逐项比较。

## 从未加限额的基线构建

[measurement.patch](measurement.patch) 以 `2514fa85bf` 为基线，含当时的 Rename 挂钩、完整的 `src/cpu/o3/measure_policy.hh` 和两处仅换行的差异。另一个头 `budget_log.hh` 来自该提交的 `adaptive_borrowing/loan_budget/model-src/`。补丁应用后，九个涉及并发 SAVE 的 O3 源文件和两个测量头已与 12 月 11 日独立模型逐字比对。

[build.sh](build.sh) 把该提交解包到新目录，应用补丁，使用仓库的 `make riscv-dasics` 和 `build_opts/RISCV_DASICS` 生成 `gem5.opt`，再用同一套头文件构建 Commit 观察器。`2514fa85bf` 中观察器的 `std::invoke` 写法可读取旧布尔成员或调用并发版访问函数。项目需要的 SCons、编译器、Python 和 Protobuf 应已就绪。可通过 `JOBS` 设置编译并发数。

```sh
work=$(mktemp -d "$PWD/sweep-replay-XXXXXXXX")
bash "$model/build.sh" "$work/build"
```

示例在当前目录建立独立批次。也可将 `work` 选在其他空间充足的持久目录。构建目录与每次运行的输出根目录都必须是新路径。原生产源码、授权输入和已有结果保持不变。

## 重跑一项、固定 x 扫描或全矩阵

准备原有授权负载目录 `$runs`，包括 [protocol.py](protocol.py) 引用的历史案例、门 ELF、输入、标记和参考输出。无需复制 12 月 11 日的私有清单或原始运行目录。两个早期 mainSort 软件控制还需要 `riscv64-linux-gnu-nm` 读取 ELF 标记。主机可以移动历史树，树内的布局及原配置中记录的客体字符串需保留。重跑器仅重定位主机文件读取，单独复制每个客体的输入，并把客体 cwd 和 Huffman 捕获文件的绝对路径映射到私有目录。

```sh
python3 -B "$model/replay.py" run --runs "$runs" --build "$work/build" \
    --cases "$work/dryer-x8" --group delay --workload dryer --policy 8
python3 -B "$model/replay.py" run --runs "$runs" --build "$work/build" \
    --cases "$work/all-x" --group delay --jobs 4
python3 -B "$model/replay.py" run --runs "$runs" --build "$work/build" \
    --cases "$work/all-policies" --jobs 4
```

这三条命令可独立选择。每个并发任务单独占用一个 gem5 进程。程序仅在所选配置全部通过时返回零，每个配置保存模拟器日志、退出状态、原始统计、退休及预算事件，还有五项主要比较值 `checked.csv`。例如 dryer 的 x=8 应为 187,241,074 个 ROI 周期。只重测 K 或自适应时分别使用 `--group budget` 或 `--group adaptive`。

- **固定 x** 将历史 ELF 的有效策略覆盖为同一整数、浮点等待值 0–8，另设 SW/off 对照。历史 AUTO 的自适应档只在整数池训练，浮点池立即借号。
- **累计 K** 沿用 ELF 中的寄存器策略。每代整数 SAVE 注入时预订、冲刷时退还、退休时计入累计，取 0、1、2、4 或不限。生产模型后续引入的按池在途上限不参与本实验。
- **参考输出** 取自原批次。mainSort 校验五份排序数组，H.264 检查函数结果或联合输出与元数据，fallbackSort 检查三份捕获数组，Huffman 客体逐项校验 256 次捕获调用。SoPlex 与此前通过 SPEC 校验的两份输出比较。

归档验证使用原始测量输出重算了全部 134 项。本次未重新编译或仿真。历史列来自对应批次的验收值，其中[七项在当时另用旧模拟器复跑](../compare/pinned-controls.csv)。本重跑器面向并发模型。
