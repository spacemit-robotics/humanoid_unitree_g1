# G1 BFM-Zero 运控

默认开机策略为 `stand`。按常规流程通过 DAMP、HOME、ZERO 进入 RL，选择 BFM-Zero。
进入策略、动作结束或停止规划器后，机器人以双臂自然下垂的站姿待命。

## 资源准备

完成 SDK 构建后运行 `download_models_g1.sh`。已有其他策略时可用 `download_models_g1.sh bfm_zero` 单独下载 BFM-Zero 和共享步态库。

- K3 仿真和实机均用 `g1.yaml` 中的 `policy/bfm_zero/k3/actor_int8.onnx`。ORT 单线程，RowDot 用 CPU 7 和 4。启动方式不变。
- K3 需要提供 `local.rvv::RowDot` 的 `libonnxruntime_spacemit_cpu_ops.so`。同时使用 SONIC 时还需支持 `com.spacemit.cpu::Fp16Gemv`。算子由运行时提供，模型下载不安装该库。缺少 RowDot 时 BFM-Zero 无法加载，不会回退到 FP32。
- x86_64 的 `run_g1.sh --sim` 自动为本次仿真选择 `policy/bfm_zero/FBcprAuxModel.onnx`。PC 上需另行确认能否满足 20 ms 周期。

K3 使用上述 INT8 路径时，`run_control_g1.sh` 为整个控制进程设置双线程 OpenMP 和 CPU 7、4 亲和性。
策略可在运行中切换，因此这些设置从进程启动时生效，其他使用 OpenMP 的算子也会继承。
SONIC 的 Fp16Gemv 使用 ORT 线程池，沿用自身的 `runtime` 配置。驱动和 HMI 不继承控制脚本设置的变量。

两种模型均输入 721 维、输出 29 维，共用 `reference.onnx`、`links.npy` 和 19 个动作向量文件。

## 通用步态摇杆

按[步态库说明](gamepad.md#通用步态摇杆)准备 `gaits.npz` 和 `mocap_cycles.npz`。

切到 BFM-Zero，网页选择「动作规划器 → 通用步态摇杆 → 启动」，或长按 LT + L3 一秒。左杆平移，右杆左右转向，Y 切快慢档。松杆收步，继续推杆可重新起步。停止规划器或长按 RT 一秒后，恢复站姿并可点播原来的目录动作。

仅向前推杆时，BFM-Zero 根据起步航向在编码前微调左右脚的朝向。实机驱动提供 IMU 航向，MuJoCo 还提供基座平面位置用于纠正横向偏差。松杆、横移、后退或转弯会解除纠偏。下次直行以当时的位置和朝向为准。

## 目录动作

实机菜单列出 17 个动作，仿真菜单另外提供「仰卧」。计时从接受动作请求开始，到时自动切回自然站立目标。所有动作都可提前停止。保持类动作须点「停止」或在终端按 `c` 才会主动收回。切回站立目标后，实际起身仍需要时间。

| 返回方式 | 动作 |
| --- | --- |
| 3 秒后自动返回 | 胸前抬手、右臂前伸、举臂、高抬双手、低姿前进、侧向移动、转身 |
| 4 秒后自动返回 | 叉腰站立、前倾站姿、侧倾俯身、错步屈膝、宽蹲后仰、错步护头 |
| 手动停止 | 跪姿、低身侧倾、俯身撑地、卧倒、仰卧（仅仿真） |

**实机保护**　实机仍执行全局横滚和俯仰上限（各 0.7 rad）。仅 BFM-Zero 仿真使用横滚 3.15 rad、俯仰 1.58 rad 的范围。跪姿、俯身撑地和卧倒在仿真中出现过超过实机 0.7 rad 上限的姿态，实机执行时可能触发保护中断。地面姿态的「停止」会请求 BFM-Zero 自行起身。起身可能挪步或大幅转向，回到自然站立时的位置和朝向不固定。

`bfm_zero_actions.action_names` 决定菜单顺序。自然站立只作内部待命。单帧目标的 `hold_duration_s` 为正数时启用计时，省略即可保持。调整时同步更新 `display_name` 中的提示。

## 仿真回归

在已构建的机型目录运行。第一项检查四向摇杆、松杆、计时动作和策略切换，第二项检查卧倒保持、手动停止及恢复站立。

```bash
python3 -B tests/policies/test_bfm_stick.py
python3 -B tests/policies/test_bfm_zero.py
```
