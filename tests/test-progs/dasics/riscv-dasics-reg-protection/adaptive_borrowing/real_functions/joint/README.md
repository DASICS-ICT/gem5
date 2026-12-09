# H.264 双函数调用门功能测试

在同一份 RV64 Foreman 编码器中保护 `SetupFastFullPelSearch` 和 `OneComponentChromaPrediction4x4`。两个可信门都保护 24 个 `s/fs` 寄存器并清零 14 个 `t/ft` 寄存器。运动搜索执行 `regloan.cfg 0, off`，色度预测执行 `regloan.cfg off, off`。每次返回均执行 `LEAVE` 并恢复默认策略。两门共用 512 字节可信备份帧，各自配置代码范围、数据范围和独立栈。

## 复现

在 `riscv-dasics-reg-protection` 用例目录执行。需要已构建的 DASICS gem5、官方 H.264 test 输入和普通程序的 RV64 对象，以及 RISC-V GNU 工具链（含静态 glibc）、QEMU user、pyelftools、主机 C++20 编译器及与 gem5 构建匹配的 Python 开发头文件（`/usr/bin/python3-config`）。`V5_SPEC_ROOT` 指向本地已准备好的 SPEC 用例根目录。

```bash
export GEM5_REPO_DIR="$(git rev-parse --show-toplevel)"
export V5_SPEC_ROOT="${V5_SPEC_ROOT:-$GEM5_REPO_DIR/tests/test-progs/spec}"
joint=adaptive_borrowing/real_functions/joint
batch="$PWD/build/runs/h264-joint-repeat"
mkdir -p "$PWD/build/runs"
mkdir "$batch"
python3 -B "$joint/build.py" "$batch"
bash "$joint/run.sh" "$batch"
```

## 验收

使用官方 `-d foreman_test_encoder_baseline.cfg` 参数。在原程序中自然完成至少 4 次运动搜索和 256 次色度预测后结束；某一函数先达到阈值时，后续调用仍照常保护和记录。QEMU 参考版执行原算法，gem5 使用完整 `v5_full`（单 hart、2 GHz、ROB 96、整数池 128、浮点池 160）。检查两边的全局调用顺序、实参、运动搜索的分块代价与搜索状态，以及每次色度预测的 16 个结果。

`joint-calls.csv` 对应逐调用数值校验，`gate-calls.csv` 对应同一调用的配置和 LEAVE 退休记录。轨迹按动态序号核验可信权限、配置值、返回时恢复默认以及正确路径借号。各组使用功能检查所需的客体输出，这一入口用于验证调用门切换。

通过功能短测后，可在下一帧比较软件门和四种硬件配置。[留出帧计时对照](HELDOUT.md)
