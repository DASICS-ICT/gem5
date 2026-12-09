# Foreman 留出帧的联合借号策略对照

在官方 `foreman_test_encoder_baseline.cfg` 上，从程序入口执行到 `frame=2` 的宏块 7 即将开始。平台为完整单核 RV64 SE `v5_full`，2 GHz、ROB 96、整数物理寄存器 128、浮点物理寄存器 160。用于选策的已测前缀来自 `frame=1` 宏块 0–6。按函数选择的策略在留出帧运行前固定。

| 组 | 运动搜索的整数策略 | 色度预测的整数策略 |
|---|---|---|
| sw | 软件保存和恢复 | 软件保存和恢复 |
| off | 禁借 | 禁借 |
| immediate | 立即借 | 立即借 |
| auto | 独立整数池计数器 | 独立整数池计数器 |
| per-function | 立即借 | 禁借 |

所有组保护相同的 24 个 s/fs 寄存器，清零相同的 14 个 t/ft 寄存器，浮点借号关闭。sw 和 off 使用全局禁借，跳过不需要的配置指令。其余三组在门内执行真正的配置写入，包含相应成本。AUTO 在本次运行的前序帧中自然训练，进入计时区间后沿用其历史。

计时区间取普通逐行编码路径在宏块 0 开始与宏块 7 开始的两个退休时刻，覆盖七个完整宏块、返回后的实际恢复及其余编码工作。保存用户数据视图所需的拷贝属于门的实现。文件写入、码流和重建图像的详细导出在终点之后。结果按同一帧段比较，正收益定义为参照周期减去当前周期；“最快统一”仅在表中三个统一硬件策略中选取。

## 复现

在 `riscv-dasics-reg-protection` 用例目录执行。需要主线 `build/RISCV_DASICS/gem5.opt`、已构建的普通 H.264 RV64 对象、合法安装的官方源码与 test 输入、含静态 glibc 的 RISC-V 交叉工具链、支持插件的 QEMU user 及匹配的 `qemu-plugin.h`、pkg-config 和 GLib 开发头文件。gem5 退休探针还需主机 C++20 编译器、与 gem5 匹配的 Python 开发头文件和 pyelftools。

```bash
export GEM5_REPO_DIR="$(git rev-parse --show-toplevel)"
export V5_SPEC_ROOT="${V5_SPEC_ROOT:-$GEM5_REPO_DIR/tests/test-progs/spec}"
joint=adaptive_borrowing/real_functions/joint
batch="$PWD/build/runs/h264-joint-heldout-repeat"
mkdir -p "$PWD/build/runs"
mkdir "$batch"
python3 -B "$joint/build-heldout.py" "$batch"
bash "$joint/run-heldout.sh" "$batch" all
```

已有完整批次可用 `bash "$joint/run-heldout.sh" "$batch" check` 从退休轨迹单独重算周期、逐函数窗口和逐宏块差额。两个调用门的权限与策略切换可先用[联合功能短测](README.md)核对。
