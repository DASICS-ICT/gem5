# 真实函数的寄存器借号时机

在完整 `v5_full` 上，同一份 Foreman 输入里的两个函数需要不同策略。运动搜索立即借号后，从首次进门到 A 退出比关借号少用 50,174 周期。色度预测的 256 次调用每次都实际借了号，立即借号反而多用 71,106 周期。预测下一拍普通号是否可用，与判断借号能否缩短整段调用，是两个需要分别验证的问题。

## 平台、策略与计时

使用 RV64 Linux SE、单 hart、2 GHz、ROB 96、整数物理寄存器 128、浮点物理寄存器 160。软件门和硬件门都保护 `s0–s11`、`fs0–fs11`，清零 `t0–t6`、`ft0–ft6`。软件门在 512 字节可信帧中保存寄存器。硬件门保留旧映射，普通号不足时可生成 SAVE 借出物理号，回到 A 后首次需要旧值时再用 LOAD 恢复。

实验用同一硬件门 ELF 比较关借号、立即借、固定等一拍和动态等待。动态策略由整数池共享一个 2 位饱和计数器，初值 2。在队首缺号且本可发 SAVE 的 T 拍取样，值为 0–1 时立即借，2–3 时先等一拍。T+1 拍普通整数空闲表有号则计数加一，无号则减一，已冲刷的机会跳过训练。更新从 T+2 拍起影响选择。每次机会只作一次选择，PC 仅用于离线识别指令。软件门和关借号作为两个独立参照。[固定等待实验](2026-12-07-borrow-delay-sweep.md)

主指标为首次进门到 A 退出的周期，包含按需恢复、各调用之间的工作和输出。单次调用窗口按进入和离开调用门的退休时刻配对，多次调用的窗口取总和。H.264 在客体内写出结果，宿主逐字节对照 QEMU。bzip2 的 `fallbackSort` 还在 A 内逐字节核对三个数组。以下范围均为指定的完整函数调用，未测整部视频编码或整个压缩过程的加速比。

## 七个负载的结果

表中数值为**硬件关借号周期减去当前策略周期**，正数表示借号节省时间。前两批分别运行了 6 组，关借号参照来自已核验的前序对照。第三批的 15 组包含同时测得的软件门和关借号基线。各表提供绝对周期、窗口和退休事件。[mainSort 六组](2026-12-07-adaptive-borrowing-mainsort.csv) · [H.264 对照六组](2026-12-07-adaptive-borrowing-h264.csv) · [三个新函数十五组](2026-12-07-adaptive-borrowing-real-functions.csv)

| 函数及范围 | 立即借 | 固定等一拍 | 动态策略 |
|---|---:|---:|---:|
| mainSort，input.program 5 的首次排序 | −7,558 | +77,518 | +77,518 |
| mainSort，dryer.jpg 2 的首次排序 | +163,479 | +54,716 | +155,157 |
| dct_luma_16x16，Foreman 前 256 次 | 0 | 0 | 0 |
| find_distortion，Foreman 首帧 | +1,136 | +424 | +424 |
| SetupFastFullPelSearch，Foreman 前 4 次 | +50,174 | −21,911 | −21,911 |
| OneComponentChromaPrediction4x4，Foreman 前 256 次 | −71,106 | −30,431 | −29,929 |
| fallbackSort，dryer.jpg 2 的首次回退排序 | +44,354 | +44,354 | +44,354 |

`mainSort(dryer.jpg)` 的固定一拍和动态策略各退休 5 笔 SAVE 和 5 笔 LOAD，动态却快 100,441 周期。`find_distortion` 的动态策略在 299 次决策中正确预测了 297 次次拍可用性，计到 A 退出仍比立即借慢 712 周期。只数前缀或只看预测正确率，都无法还原策略的耗时排序。

运动搜索与色度预测在原程序的调用链上测量。前者核对 178,596 个分块代价与搜索状态，后者核对 4,096 个预测值。两者分别在 A 内准备允许 B 访问的数据视图。`fallbackSort` 的普通 QEMU 完整运行匹配官方输出，受保护的首次排序处理 499,981 个元素，三块工作区合计校验 4,062,356 字节。三种开启借号的策略均有 4 个借用者在回退排序函数本体退休，均比软件门省 632,570 周期。其中借号相对硬件关借号的增量贡献为 44,354 周期，约 0.010%。

## 软件门的优势出现在哪里

运动搜索的四次调用中，硬件关借号在进门和出门合计少用 267 周期，B 首条指令退休到可信返回门首条指令退休却多用 52,633 周期，两项合计比软件门多用 52,366 周期。软件清零指令退休后，已存入可信帧的旧物理号可按普通方式回收。硬件保留的映射在 B 覆写同一逻辑寄存器后仍占用旧号。整次运行的 Rename 缺号事件在软件、硬件关借号、立即借三组分别为 73、166,202、1,663 次，其中包括同一条指令的重试。立即借组有 42 条函数本体借用指令退休，计到 A 退出比软件门省 9,986 周期。[四次调用逐项对照](2026-12-07-adaptive-borrowing-setup-calls.csv)

色度预测每个调用窗口平均只有约 1,808 周期（硬件关借号）。与同一硬件门关借号相比，立即借组在 B 段累计多用 72,485 周期，256 次调用共退休 2,463 笔 SAVE 和 1,794 笔 LOAD。动态策略将含 A 的损失降到 29,929 周期。退休时刻能定位差额出现的区间，每笔 SAVE 的等待、访存与乱序执行重叠了多少仍待定向测量。[十五组分段周期](2026-12-07-adaptive-borrowing-phases.csv)

## 下一步研究

先研究“缺号时提前放行 B，能否缩短 A 最终完成的时间”。以运动搜索和色度预测为一对同输入、收益方向相反的用例，保留立即借、等一拍、关借号三个参照。第一步按宏块或调用对齐同一静态 PC 的动态出现次序，标出首个可比的不同决策、普通号的可用时刻、借用者发射与退休、返回 A 后的首个恢复 LOAD。在多个决策相互影响的区间，只报告区间差额。缺少发射或普通分配时刻时，再对选定区间补采同配置观测。

随后挑可重现的单个决策，在相同前序状态下只改变该决策，其余机会沿用同一规则，比较至 A 退出的周期。这能检验 Rename 多等的时间有多少传到了程序终点。待这两种负载上获得可重复的区分信号，再评估 Rename 当拍可取得的一个低成本信号，例如队首连续缺号时长。用留出的输入或函数比较相对关借号的净收益以及距最快参照的差距，同时记录退休 SAVE/LOAD 和实现代价。以上为待检验方案。

## 复现

从本用例目录执行。先完成[固定等待扫描](2026-12-07-borrow-delay-sweep.md)的前置批次，设置 `DASICS_REAL_BATCH`、`DASICS_DELAY_BATCH` 为对应的实测输出目录，`V5_SPEC_ROOT` 指向已准备官方输入和构建对象的 SPEC 用例根目录。策略只在隔离的实验模拟器中启用。调用门构建使用 RISC-V GNU 工具链和静态 glibc。回退排序还需 QEMU user、gdb-multiarch、socat 和 Python 的 pyelftools 库。若复核本次历史数据，H.264 固定等待结果来自另一个已完成的批次，可用 `DASICS_FUNCTION_DELAY_BATCH` 指定。从头重建旧 DCT 和帧失真 ELF 时，使用 `LC_ALL=C bash real_spec_borrowing/run.sh NEW_BATCH_NAME` 保持原链接顺序。新色度预测用例在构建脚本中单独指定其原始对象顺序。

```bash
bash adaptive_borrowing/policy/run.sh adaptive-model-repeat
export DASICS_ADAPTIVE_BATCH="$PWD/build/runs/adaptive-model-repeat"
bash adaptive_borrowing/h264_controls/run.sh adaptive-h264-repeat
bash adaptive_borrowing/real_functions/run.sh adaptive-functions-repeat
python3 adaptive_borrowing/phases.py build/runs/adaptive-functions-repeat build/runs/adaptive-functions-repeat/phases.csv
```

[策略与 mainSort 入口](../adaptive_borrowing/policy/run.sh) · [DCT 与帧失真入口](../adaptive_borrowing/h264_controls/run.sh) · [三个新函数入口](../adaptive_borrowing/real_functions/run.sh) · [退休分段脚本](../adaptive_borrowing/phases.py)
