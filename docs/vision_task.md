# 视觉任务（GR00T + SONIC v1.1）

仿真中的大小脑链路：大脑进程 `vla_runtime` 运行 GR00T N1.7，输入头部相机图像、本体状态和任务
指令，输出 SONIC v1.1 解码器的隐变量和 Dex3-1 手指目标；control 里的“SONIC v1.1 运控”
跟踪策略经规划器“GR00T 视觉任务”接收并执行。策略和规划器都配置为 `enabled_in: [sim]`。
进程间的数据流和消息格式见 `humanoid_common` 的 README“大脑进程（vla_runtime）”。

以下命令在 SDK 根目录执行。

## 资源

| 路径（相对机型目录） | 内容 |
| --- | --- |
| `policy/sonic_v1_1/model_encoder_int8.onnx`、`model_decoder_int8.onnx` | SONIC v1.1 编码器和解码器，由 LocoManiLab 的 `external/g1_backend/checkpoints/sonic/v1_1/g1/` 中的模型做 INT8 动态量化得到，x86_64 和 K3 共用 |
| `policy/sonic/standing/` | 待命参考，与 SONIC 运控共用 |
| `policy/gr00t_n17/model.gguf`、`policy/gr00t_n17/mmproj.gguf` | GR00T N1.7 配套的两个文件，分别对应 `vla_runtime.model.assets` 和 `auxiliary` |

`download_models_g1.sh` 不下载这两套权重。单独准备 SONIC v1.1。在线推理还需将
[GR00T N1.7 G1 模型包](https://archive.spacemit.com/spacemit-ai/model_zoo/vla/GR00T-N1.7-LocoManiLab-G1-GGUF.tar.gz)
解压到运行 `vla_runtime` 的机型目录下的 `policy/`，保留包内的 `gr00t_n17/` 目录。
两个文件须来自同一包。旧版 `model/` 和 `auxiliary/` 目录不能直接使用。回放无需 GR00T 权重。

K3 上按 `components/model_zoo/vla/README.md` 安装配套的 `mtmd-vla.h`、`libmtmd.so` 和引擎依赖，
依次在 `components/model_zoo/vla`、`application/native/humanoid_common` 和机型目录执行 `mm`。
从旧版升级时一起更新运行库和机型配置。

## 场景

`run_g1.sh` 和 `run_driver_g1.sh` 用选项选择场景，场景不改变所选模型。平地场景随仓库提供。首次使用移动操作场景时，在 SDK 根目录执行：

```bash
bash application/native/humanoid_unitree_g1/scripts/download_scenes_g1.sh locomanilab
```

脚本校验并安装 LocoManiLab v1.0 的 50 个固定场景。离线安装时在命令末尾追加压缩包路径。
模型和场景分开下载，普通运控无需安装此包。

| 选项 | 场景文件 | 内容 |
| --- | --- | --- |
| `--dex3` | `resources/xml/scene_dex3.xml` | 平地；G1 带 Dex3-1 灵巧手和头部相机 |
| `--kitchen` | `resources/xml/scene_lml_ithor_kitchen_open_fridge_13.xml` | 厨房，任务为打开面前的冰箱门；机器人同上 |

其它任务按 `resources/scenes/locomanilab/manifest.json` 的 `xml` 文件名去掉 `scene_lml_` 和 `.xml`
选择，例如 `run_g1.sh --sim --lml=ithor_bedroom_open_drawer_329`。此选项只选择仿真环境，
规划器指令仍需与任务匹配。清单中 `success_check` 为空的场景没有 SDK 自动成功判定。
Holodeck 117 省略了两幅仅限非商业使用的挂画，素材来源与授权见包内 `scenes/locomanilab/NOTICE.txt`。

用启动选项选择场景：窗口里按 `Tab` 的场景菜单只在同一机器人模型、同一仿真步长的场景间
切换，带手的模型和厨房场景的步长都与默认场景不同。按 `Backspace` 在当前场景重新启动。

带手的机器人模型是 `resources/xml/g1_29dof_dex3_rev_1_0.xml`：身体 29 个关节与
`g1_29dof_rev_1_0.xml` 相同，14 个手指关节在 `g1.yaml` 的 `robot_base.auxiliary_joints`
中声明，每只手按 Dex3 电机顺序排列（thumb_0、thumb_1、thumb_2、index_0、index_1、
middle_0、middle_1）。场景里没有手指执行器时这组配置不起作用。头部相机 `head_camera`
固定在躯干上，经 `simulation.mujoco.cameras` 发布为相机流 `ego_view`（320×240，20 fps）。

### 从源码导出单个场景（可选）

开发时也可以用本地 LocoManiLab 导出，生成的文件不纳入 Git。未安装场景包时，
`--kitchen` 仍可使用以下命令生成的 `scene_kitchen.xml`。

```bash
# python 取能运行 LocoManiLab 仿真的环境（带该检出配套的 mujoco、robosuite 和 robocasa）
PYTHONNOUSERSITE=1 python -u application/native/humanoid_unitree_g1/scripts/export_kitchen_scene.py \
  --locomanilab /path/to/LocoManiLab
```

脚本默认导出任务 `IThorKitchenOpenFridge` 的 13 号场景，写出 `resources/xml/scene_kitchen.xml`
和 `resources/scenes/kitchen/`：

- 场景坐标系取该任务重置后机器人所在的位置和朝向，机器人从原点面向 +X 出生；
- 场景的碰撞 geom 放在分组 3，外观 geom 保持原分组，相机流只画分组 1 和 2；
- 物体的初始位置写入关键帧 `scene_init`；
- 任务的判定条件写入 `<custom>`：冰箱门开度不低于 0.5 并保持 1 s，初始开度 0.1。

厨房场景约 3000 个 geom，`g1.yaml` 的 `simulation.mujoco.scenes` 为它把仿真步长设为 2 ms。

## 运行

单机，使用回放的动作段（不加载 GR00T）：

```bash
run_g1.sh --sim --kitchen                                        # 终端 1
run_vla_g1.sh --replay chunks.npz --replay-latency 400          # 终端 2
```

`--replay` 的文件格式见 `humanoid_common` 的 README：每个数组是一个输出字段，这里是
`motion_token`（64 维）、`left_hand_joints`、`right_hand_joints`（各 7 维）。

加载 GR00T 推理时去掉 `--replay` 选项：

```bash
run_vla_g1.sh
```

`components/model_zoo/vla` 的 GR00T 后端只在 K3 上运行，x86_64 上 `vla_runtime` 只支持
`--replay`。PC 运行仿真、K3 运行 control、HMI 和大脑进程时，按 README 的跨机方式配置 UDP，
并把 K3 上 `vla_runtime.camera.endpoint` 改为 PC 的地址；规划器与大脑进程在同一台机器上，
`state_endpoint` 和 `action_endpoint` 不用改。

操作步骤：

1. `DAMP → 选择“SONIC v1.1 运控” → HOME → ZERO → RL`，机器人跟踪静态参考站立待命。
2. TUI 按 `N` 打开规划器列表，选择“GR00T 视觉任务”并启动。TUI 的启动请求不带参数，规划器
   使用 `command.presets` 的第一项（打开冰箱门）作为任务指令，在 `first_chunk_timeout`（10 s）
   内收到第一段动作后进入运行。
3. 按 `C` 停止规划器，机器人回到待命参考，手指回到 `default_pos`。

最后一段动作播完后 0.5 s（`hold_timeout`）内没有新的一段，规划器进入失败状态并回到待命，
RL 继续运行。

SONIC v1.1 待命时每步运行编码器和解码器，GR00T 接管后只运行解码器。推理超过 20 ms 的期限并连续超时
后报 `policy/command_timeout`，进入 SAFETY。K3 上 GR00T 与 SONIC 共用内存带宽，模型用 INT8 版本，
推理使用 CPU 4–7；其他进程不要占用这四个核。

## 结果与日志

| 文件 | 所在进程 | 内容 |
| --- | --- | --- |
| `sim_scene_task.csv`、`events.log` 中的 `[scene_task]` | driver | 冰箱门关节位置、开度、已保持时间和是否完成；完成时记录一行事件 |
| `control_latent_stream.csv` | control | 每采用一段动作的观测时刻、到达延迟、推理耗时和行数 |
| `control_aux_joint.csv` | control | 每个手指关节的位置、速度和目标位置 |
| `vla_chunks.csv` | vla_runtime | 每发布一段的帧时间、配对的状态时间、推理耗时和步数 |

自动化入口见 [策略仿真](../tests/policies/README.md) 的 `--scene` 和 `--vla-replay`。
