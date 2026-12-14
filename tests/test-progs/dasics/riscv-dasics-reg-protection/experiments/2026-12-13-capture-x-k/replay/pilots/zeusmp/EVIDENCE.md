# 434.zeusmp 浮点与整数混合候选 avisc_

本用例回放官方 test 输入中第 4 次完整的 `avisc_` 调用，执行的是原始 Fortran 对象。
普通 QEMU 调用探针按顺序观察到 0、0、0、696 个能量值发生改变，故选取首个能检查
能量变化的调用。选择过程见本地 `pilot_probe/stderr`，没有按借号或性能筛选。
第 4 次捕获的 `reference4/stderr` 记录了 i=3–66、j=4–65、k=25–45 共 83,328 个网格点。

- `reference4/avisc-input.bin` 保留六个边界、初始最小梯度、rootr 和 gridcomr
  两个 COMMON 块，及 d、e、w1–3、u1–3、s1–3 各自包含一圈边界的完整内存跨度。
  保留原 Fortran 133 × 133 的平面步长，地址关系与原调用一致。
- `reference4/avisc-output.bin` 是未保护原函数在 QEMU 中返回的最小梯度、能量、
  三个速度和三个动量分量的逐字节参考，包含跨度内未改写的元素。七个数组分别有
  696、1,224、1,224、1,224、1,224、1,224、1,224 个 64 位元素变更。
- `guest/plain.elf` 在 QEMU 中检查同一私有栈与 16 个指针参数的传递。
  其 22,265,776 字节结果与原始参考完全一致。与 `guest/hw.elf` 的函数体
  1,216 字节完全相同；与普通程序和捕获程序的区别仅有五组链接重定位立即数。
- `gate.S` 将前八个参数保留在 a0–a7，其余八个复制到 16 KiB 私有栈，使用 14 个
  数据边界。只允许写入私有栈、最小梯度、e、u、s。三处 GOT 地址槽与常量仅可读。
  512 B 可信帧独立对齐到 4 KiB。硬件版执行两条 PROREG、两条 CLR、DASICS 调用和 LEAVE。
  `gate_start` 为进入门的 jal，`gate_end` 为返回调用方的第一条指令。
  函数体入口为 `avisc_`。本轮仅回放这一调用，不包含整段原程序的执行历史。
  入口至退出的 ROI 还包含导出结果的开销，应同时报告门内时间。
- QEMU 只检查原函数与普通 ABI 回放。实际 DASICS 保护、借号和放行行为须由统一
  gem5 实验验证。

## 复核与重建

在新批次中复制的 `pilots/zeusmp/` 目录中执行下列命令。
`V5_SPEC_ROOT` 指向已授权的 SPEC 根目录。准备普通版 `zeusmp.elf`、
`build/objects/src/*.o`、官方 test 输入、RISC-V Linux GCC、GFortran、
binutils、QEMU 用户态工具及带 pyelftools 的 Python。

```bash
set -euo pipefail
mkdir guest plain
bash probe.sh
bash capture.sh
bash build.sh
bash check-abi.sh
python3 -B verify.py --emit
```

生成本机 `manifest.json` 后，执行 `python3 -B verify.py` 可复核原版、
捕获和回放函数体、参数布局及 QEMU 参考输出。原始批次的静态链接 GFortran
运行库曾提示不支持修改浮点 trap，构建和 QEMU 调用均成功退出，回放的
浮点数据已逐字节核对。
