# 六个新增 SPEC CPU2006 客体的重建

这些脚本从授权的本地 RV64 构建中提取函数或重链接原始对象，生成带 DASICS
调用门的 ELF、普通 QEMU 参考和每组的 `manifest.json`。归档不包含 SPEC
源码、编译器生成的汇编、函数机器码、输入快照或参考输出。

| 客体 | 选取范围 | 参考结果 |
|---|---|---:|
| [MILC](milc/EVIDENCE.md) | 前 256 次 `reunit_su3`，逐次回放 | 43,008 B |
| [LBM](lbm/EVIDENCE.md) | 第一轮完整 `LBM_performStreamCollide` | 214,400,000 B |
| [GROMACS](gromacs/EVIDENCE.md) | 第一次 `inl1130_` 的 8,302 个邻居交互 | 164,612 B |
| [ZEUSMP](zeusmp/EVIDENCE.md) | 第 4 次 `avisc_`，首次改变能量值 | 22,265,776 B |
| [HMMER](hmmer/EVIDENCE.md) | 前 16 次 `P7Viterbi`，预分配工作区 | 767,720 B |
| [MCF](mcf/EVIDENCE.md) | 从已读入的图恢复，连续 256 次 `primal_bea_mpp` | 4,096 B |

## 依赖和路径

先在仓库内的 `riscv-dasics-reg-protection/build/runs/<新批次>/` 准备实验副本。
将本目录完整复制到该批次的 `pilots/`，保持六个子目录的名称和深度。
从新批次的 `pilots/` 执行以下命令。请勿直接在版本控制目录运行重建。

本批使用 GNU RISC-V Linux GCC、GFortran、binutils、QEMU 用户态和 Python 3。
两个 Python 入口 `python3` 和 `/usr/bin/python3` 均需能导入 pyelftools。
设置 `V5_SPEC_ROOT` 为包含六个 `riscv-*` 用例的本地绝对路径。每个用例需
保留官方 test 输入、普通版源码、`workload.json`、RV64 ELF、对象文件及
已通过核验的 QEMU test 输出。MILC 与 HMMER 还会从本地源码重新生成汇编。
部分核验依赖原编译器、对象布局和指令序列，遇到不一致时先核对原始构建。

```bash
set -euo pipefail
export V5_SPEC_ROOT="${V5_SPEC_ROOT:?Set the absolute SPEC root}"
export SPEC_DIR="$V5_SPEC_ROOT"
export GROMACS="$V5_SPEC_ROOT/riscv-gromacs"
export PYTHONOPTIMIZE=0

(cd milc && MILC_PREFIX_ONLY=1 bash record.sh inputs &&
    bash record.sh complete && bash build.sh guest && python3 -B verify.py --emit)
(cd lbm && python3 -B prepare.py build capture replay)
(cd gromacs && bash survey.sh && bash capture.sh &&
    python3 -B package.py && python3 -B verify.py)
(cd zeusmp && mkdir guest plain && bash probe.sh && bash capture.sh &&
    bash build.sh && bash check-abi.sh && python3 -B verify.py --emit)
(cd hmmer && python3 -B build.py guest01 && python3 -B verify.py)
(cd mcf && mkdir guest && bash build.sh run01 &&
    cp run01/manifest.json manifest.json)
```

各组可独立准备。MCF 需要额外建立 `guest/` 并把验证器生成的清单复制到
`mcf/`。六组完成后，从批次根目录运行以下命令，只检查客体文件和配置。

```bash
python3 -B primary/run.py --dry-run --versions OFF R0U C0U \
    --workloads milc lbm gromacs zeusmp hmmer mcf
```

预检应通过 18 项。正式仿真在各自独立目录中运行，每次均应正常退出、满足
入口和返回标记次数，并逐字节匹配原始 QEMU 输出。同一负载三档必须使用
相同的 ELF、输入、命令行与客体工作目录。重建改变了路径时，需检查
`argv[0]` 和工作目录对 SE 栈布局的影响。表中范围仅覆盖对应调用或回放片段。
