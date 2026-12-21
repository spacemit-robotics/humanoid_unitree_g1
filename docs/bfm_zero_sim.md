# G1 BFM-Zero 运控

默认开机策略为 `stand`。按常规流程通过 DAMP、HOME、ZERO 进入 RL，选择 BFM-Zero。
进入策略、动作结束或停止规划器后，机器人以双臂自然下垂的站姿待命。

BFM-Zero 在仿真和实机中都对腰部侧倾速度做三帧平滑，50 Hz 下约延迟 20 ms。
如需对照原始输入，可移除 `g1.yaml` 中 BFM-Zero 的 `policy_adapter.velocity_smoothing_joint` 并重启运控。
此项仅影响策略观测，电机 PD、保护和其他策略保持原配置。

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

实机菜单列出前 11 项，仿真菜单列出全部 18 项。计时从接受动作请求开始，到时自动切回自然站立目标。所有动作都可提前停止。保持类动作须点「停止」或在终端按 `c` 才会主动收回。请等起身完成后再选下一个动作或启动摇杆。

| 环境 | 返回方式 | 动作 |
| --- | --- | --- |
| 实机和仿真 | 3 秒后自动返回 | 胸前抬手、右臂前伸、举臂、高抬双手、低姿前进 |
| 实机和仿真 | 4 秒后自动返回 | 叉腰站立、前倾站姿、侧倾俯身、错步屈膝、宽蹲后仰、错步护头 |
| 仅仿真 | 3 秒后自动返回 | 侧向移动、转身 |
| 仅仿真 | 手动停止 | 跪姿、低身侧倾、俯身撑地、卧倒、仰卧 |

**姿态保护**　自然站立、两端共有的动作和通用步态摇杆均使用整机横滚、俯仰上限，各 0.7 rad。仅点播仿真专属动作时，横滚和俯仰上限自动切至 3.15 rad 和 1.58 rad。保持动作的起身阶段沿用该范围，站稳后恢复，最长 7 秒。届时若仍超限会触发保护。起身可能挪步或大幅转向。实机不接受仿真专属动作请求。摇杆的横移和转向功能不受目录限制。

`bfm_zero_actions.action_names` 决定菜单顺序。自然站立只作内部待命。单帧目标的 `hold_duration_s` 为正数时启用计时，省略即可保持。调整时同步更新 `display_name` 中的提示。

## 仿真回归

在已构建的机型目录运行。第一项检查四向摇杆、松杆、计时动作和策略切换，第二项检查卧倒保持、手动停止及恢复站立。

```bash
python3 -B tests/policies/test_bfm_stick.py
python3 -B tests/policies/test_bfm_zero.py
```
