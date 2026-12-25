# 连续移动操作仿真（GR00T + SONIC v1.1）

在同一场景里可以遥控行走、播放动作、进入移动操作并连续下达指令。进入、换指令、停止、继续和退出
都保留仿真时间、机器人位置和物体状态。抽屉演示用仿真真值辅助停止，单任务厨房的评测判定只记日志。

`vla_runtime` 将相机图像、本体状态和指令交给 GR00T N1.7。control 中的“移动操作”规划器
接收动作段，SONIC v1.1 解码身体动作，Dex3-1 执行手指目标。策略和规划器都仅在仿真下启用。
进程间的数据流和消息格式见 `humanoid_common` 的 README“大脑进程（vla_runtime）”。

在 `config/g1.yaml` 中，`brain_runtime.source: vla` 选择大脑实现，`brain_runtime.planner: gr00t`
指向 `motion_planners.gr00t`。启动时先检查双方都使用 `latent/v1` 和相同的传输方式，再加载模型。
`vla_runtime.action.latent` 将 `motion_token` 映射到 `sonic_v1_1` 空间，每行 64 维。
进入移动操作后，即使还没发指令，大脑也会核对跟踪器声明的空间、维度和附属关节数。
遇到不匹配时，先看规划器反馈和大脑日志中的期望值与实际值。
更换大脑或跟踪器时，先核对双方的参考格式、时钟和目标语义。原有启动脚本和预设键保持不变。

以下命令在 SDK 根目录执行。

## 资源

| 路径（相对机型目录） | 内容 |
| --- | --- |
| `policy/sonic_v1_1/model_encoder_int8.onnx`、`model_decoder_int8.onnx` | SONIC v1.1 编码器和解码器，由 LocoManiLab 的 `external/g1_backend/checkpoints/sonic/v1_1/g1/` 中的模型做 INT8 动态量化得到，x86_64 和 K3 共用 |
| `policy/sonic/references/standing/` | 待命参考，与 SONIC 运控共用 |
| `policy/gr00t_n17/model.gguf`、`policy/gr00t_n17/mmproj.gguf` | GR00T N1.7 配套的两个文件，分别对应 `vla_runtime.model.assets` 和 `auxiliary` |

`download_models_g1.sh` 不下载这两套权重。单独准备 SONIC v1.1。在线推理还需将
[GR00T N1.7 G1 模型包](https://archive.spacemit.com/spacemit-ai/model_zoo/vla/GR00T-N1.7-LocoManiLab-G1-GGUF.tar.gz)
解压到运行 `vla_runtime` 的机型目录下的 `policy/`，保留包内的 `gr00t_n17/` 目录。
两个文件须来自同一包。旧版 `model/` 和 `auxiliary/` 目录不能直接使用。回放无需 GR00T 权重。

K3 上按 `components/model_zoo/vla/README.md` 安装配套的 `mtmd-vla.h`、`libsmt-vla.a`、`libmtmd.so` 和引擎依赖，
依次在 `components/model_zoo/vla`、`application/native/humanoid_common` 和机型目录执行 `mm`。
从旧版升级时一起更新运行库和机型配置。

## 场景

`run_g1.sh` 和 `run_driver_g1.sh` 用选项选择场景，场景决定可用的机器人模型和物体。平地场景随仓库提供。首次使用移动操作场景时，在 SDK 根目录执行：

```bash
bash application/native/humanoid_unitree_g1/scripts/download_scenes_g1.sh locomanilab
```

脚本校验并安装 LocoManiLab v1.0 的 50 个固定场景。离线安装时在命令末尾追加压缩包路径。
模型和场景分开下载，普通运控无需安装此包。

| 选项 | 场景文件 | 内容 |
| --- | --- | --- |
| `--dex3` | `resources/xml/scene_dex3.xml` | 平地，支持动态换手和头部相机 |
| `Tab` 选择 `scene_locomanilab.xml` 或 `--locomanilab` | `resources/xml/scene_locomanilab.xml` | 抽屉演示场景，支持动态换手和头部相机 |
| `--kitchen` | `resources/xml/scene_lml_ithor_kitchen_open_fridge_13.xml` | 厨房，任务为打开面前的冰箱门；机器人同上 |

其它任务按 `resources/scenes/locomanilab/manifest.json` 的 `xml` 文件名去掉 `scene_lml_` 和 `.xml`
选择，例如 `run_g1.sh --sim --lml=ithor_bedroom_open_drawer_329`。此选项只选择仿真环境，
网页和语音仍只提供两条抽屉预设，选择预设不会自动换场景。清单中 `success_check` 为空的场景没有 SDK 自动成功判定。
Holodeck 117 省略了两幅仅限非商业使用的挂画，素材来源与授权见包内 `scenes/locomanilab/NOTICE.txt`。

装好场景包后，默认平地可以用 `Tab` 热切换到抽屉演示场景。两者都用 1 ms 步长。
选择机器人能在两个场景中站稳的公共地面，避免站在墙体、家具和楼板边缘。场景加载期间原仿真继续，
若支撑面或机器人接触不兼容，仿真会保留原场景。退出移动操作并卸下灵巧手后可再切场景。
更换地图会初始化目标场景里的家具和物品。按 `Backspace` 会重置整场仿真。

带手的机器人模型是 `resources/xml/g1_29dof_dex3_rev_1_0.xml`：身体 29 个关节与
`g1_29dof_rev_1_0.xml` 相同，14 个手指关节在 `g1.yaml` 的 `robot_base.auxiliary_joints`
中声明，每只手按 Dex3 电机顺序排列（thumb_0、thumb_1、thumb_2、index_0、index_1、
middle_0、middle_1）。场景里没有手指执行器时这组配置不起作用。头部相机 `head_camera`
固定在躯干上，经 `simulation.mujoco.cameras` 发布为相机流 `ego_view`（320×240，20 fps）。

仿真加载场景时准备普通和带手两种物理模型，运行时只步进其中一个。平时使用原版假手和 29 个身体执行器。
进入移动操作时需站稳并留出双手空间，仿真切换到 43 个执行器，收到手指反馈后进入待命。
停止指令或改发新指令都保留 Dex3。退出时手指先回位，仍碰着物体时等待分离，再恢复原版质量、惯量和假手。
换手保留基座、身体关节、家具和物品的位姿、速度及仿真时间。默认平地本身没有灵巧手，可先切到 LocoManiLab。

### 在 LocoManiLab 场景连续操作

安装场景包后，从默认平地按 `Tab` 选择 `scene_locomanilab.xml`，按回车，等待左上角显示
`Active`。热切换保留机器人位置和朝向。也可以直接启动：

```bash
output/staging/bin/run_g1.sh --sim --locomanilab --no-tui
```

直接启动时 G1 位于原点，面向 +X，正对抽屉柜，抽屉初始关闭。热切换时沿用当前位置，必要时先遥控站到柜前。
切到 SONIC v1.1，站稳后进入移动操作。点“拉开抽屉”，等回到待命后点“关抽屉”。两次发令之间不会重置
机器人或抽屉。若站位偏离，可退出移动操作，用摇杆调整后再进入。

`prepare_locomanilab_scene.py` 从场景包的 Holodeck 117 开抽屉任务提取抽屉柜、地面和灯光，
保留柜体与机器人的相对位姿、头部相机、关节和碰撞设置。演示省去墙窗、书桌和其他物件。
两条英文指令沿用原任务中“离书桌最近”的描述，指向同一个抽屉。简化后的画面与原始评测环境有差异。
如需对照完整房间，可单独用 `--lml=holodeck_open_drawer_117` 或 `--lml=holodeck_close_drawer_117` 启动。

### 仿真辅助停止

网页和语音共用以下预设。演示场景沿用原任务的行程阈值和保持时间，仅读取目标抽屉的滑轨关节。
其他抽屉的移动不会触发停止。

| 预设 | 目标抽屉开度 | 持续仿真时间 |
|---|---|---|
| 拉开抽屉 | ≥ 90% | 1 秒 |
| 关抽屉 | ≤ 10% | 1 秒 |

条件满足后，操作台自动发送“停止动作”，保留灵巧手并回到待命。发令时目标已经满足也会结束。
这项判断来自 MuJoCo，不代表 GR00T 自己判定了完成。仿真不会代替模型拉开或推回抽屉。
若模型没抓住把手或一直未达标，请手动停止。跨机时需确保 driver 的反馈能到达 HMI（默认 UDP 8804）。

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
run_g1.sh --sim --locomanilab --no-tui                            # 终端 1
run_vla_g1.sh --replay chunks.npz --replay-latency 400          # 终端 2
```

`--replay` 的文件格式见 `humanoid_common` 的 README：每个数组是一个输出字段，这里是
`motion_token`（64 维）、`left_hand_joints`、`right_hand_joints`（各 7 维）。

加载 GR00T 推理时去掉 `--replay` 选项：

```bash
run_vla_g1.sh
```

K3 启动脚本默认设置 `GGML_SPACEMIT_BACKEND=1`，显式设置的环境变量优先。
在线模式加载双 GGUF 后，按 `vla_runtime.model.warmup` 做一次离线预热。
等日志出现 `vla runtime started` 再发令。预热结果会丢弃，不会传给 SONIC，也不计入动作段。

`components/model_zoo/vla` 的 GR00T 后端只在 K3 上运行，x86_64 上 `vla_runtime` 只支持
`--replay`。跨机时推荐 PC 运行 `run_driver_g1.sh --sim --locomanilab` 和 `run_hmi_g1.sh --sim`，
K3 运行 control 和大脑进程。配置好两端的 UDP 地址，将 PC 的 `simulation.mujoco.cameras` 中
`ego_view` 的发布地址和 K3 的 `vla_runtime.camera.endpoint` 设为同一个 PC 可达地址。
PC 图传网关按需订阅同一份 RGB 图像，不额外渲染，也不经过 K3 回传。规划器和大脑在同一台 K3 上，
`state_endpoint` 和 `action_endpoint` 不用改。

## 网页操作

1. 打开[本机控制页](http://127.0.0.1:8766/)，接管控制。按正常流程进入 DAMP，选择“SONIC v1.1 运控”，
   经 HOME、ZERO 进入 RL。也可从兼容的站立策略在线切入。先结束正在执行的交互动作或步态规划器。
2. 点“进入移动操作”。网页显示第一视角和“等待指令”，不会自动执行第一条预设。
3. 选择“拉开抽屉”或“关抽屉”。只接受配置中的预设键，每个键对应固定的英文提示词。“等待动作”表示尚未收到
   可用的动作段，“执行中”表示已收到动作段。回放按文件顺序供给动作，无法验证语言理解。
4. 点击另一条预设可直接换令。点“停止动作”或按空格回到站立、手指松开，仍留在移动操作。
   点“继续”从当前观测重新发起上一条指令，抓取状态可能已改变。
5. 点“退出移动操作”关闭预览并交还控制，随后可使用交互动作或步态规划器。失去控制权也会退出移动操作。

发出指令后 10 s（`first_chunk_timeout`）内没有可用的首段，或末段播完 0.5 s（`hold_timeout`）
后仍无新段，规划器进入失败状态并回到待命。检查大脑进程和连接后可重新进入。G1 使用 TCP 5580
传输图像、5581 传输状态与指令、5582 传输动作段，跨机配置时需同步对应两端。若只启动仿真，
网页可以进入待命，但不能执行指令。

SONIC v1.1 待命时每步运行编码器和解码器，GR00T 接管后只运行解码器。推理超过 20 ms 的期限并连续超时
后报 `policy/command_timeout`，进入 SAFETY。K3 上 GR00T 与 SONIC 共用内存带宽，模型用 INT8 版本，
推理使用 CPU 4–7；其他进程不要占用这四个核。

## 按住说话

跨机仿真可使用 K3 的 USB 麦克风。PC 跑 driver 和 HMI，K3 跑 control、GR00T 和独立的
`g1_instruction_asr`。VoiceKit 在 K3 常驻 SenseVoice，使用 CPU provider 和两个推理线程，
进程限制在 CPU 1、3。只在按键期间打开麦克风，录音留在内存里，板端只返回转写文本。
该入口不使用浏览器麦克风，也不启动 Robot Agent。

1. 在 K3 上准备带本地推理支持的 VoiceKit、ALSA 和 yaml-cpp 开发包。编译 G1 时若能找到
   原生 `VoiceKit::core`，则同时生成 `g1_instruction_asr`。在 SDK 中先构建语音依赖及
   `components/voice_kit`，再在机型目录执行 `mm`。PC 无需安装语音包。
2. 用 `arecord -l` 检查当前用户能访问录音设备。将[SenseVoice 模型包](https://archive.spacemit.com/spacemit-ai/model_zoo/asr/sensevoice.tar.gz)
   解压到 `~/.cache/models/asr/`，确认 `sensevoice/` 内有 `model_quant_optimized.onnx`、`tokens.txt` 和 `am.mvn`。
3. 使用可信专网或 WireGuard。两端 `transport.type` 设为 `udp`，`transport.udp.control_ip` 填 K3 地址，
   `hmi_ip` 和 `driver_ip` 填 PC 地址。语音只在控制机 IP 的 TCP 5583 端口监听，限定 HMI 源地址。
   两端的 `operator_service.instruction_asr_port` 保持一致。该端口没有 TLS，不要暴露到公网。
4. 生成一次独立随机令牌（例如 `openssl rand -hex 32`），通过安全通道在两端各保存一份权限为 600 的
   `~/.config/g1/asr.key`。下面两条命令分别在 K3 和 PC 的 SDK 根目录执行，使用各自的跨机配置文件。
   语音服务与 control、GR00T 分开启动。未给 HMI 设置令牌时，网页保留原来的按钮操作。

```bash
# K3，末尾两个参数可省略，示例为 USB PnP Sound Device 和默认模型目录
HUMANOID_ASR_TOKEN="$(cat ~/.config/g1/asr.key)" output/staging/bin/g1_instruction_asr --sim \
  "${G1_CONFIG:-application/native/humanoid_unitree_g1/config/g1.yaml}" plughw:CARD=Device,DEV=0 ~/.cache/models/asr/sensevoice

# PC
HUMANOID_ASR_TOKEN="$(cat ~/.config/g1/asr.key)" output/staging/bin/run_hmi_g1.sh --sim
```

进入移动操作，按住“按住说话”，等按钮变为“松开发送”再对着 K3 麦克风说一条口令。
松开后，网页显示识别文本及匹配的预设。可说按钮上的名称或 `command.presets[].aliases` 中的整句，
例如“打开抽屉”“把抽屉拉开”“关上抽屉”“把抽屉关上”。“停下”回到待命，“继续”重新发出上一条预设。
识别期间原动作继续运行。要立即停止当前指令，请用空格或“停止动作”。

每次按住最长约 7.5 秒。取消、超时、失权、切换指令或退出移动操作会废弃本次结果。
未匹配或有歧义时不下发新指令。网页显示匹配结果只代表选择了预设，执行状态以规划器反馈为准。

## 结果与日志

| 文件 | 所在进程 | 内容 |
| --- | --- | --- |
| `sim_scene_task.csv`、`events.log` 中的 `[scene_task]` | driver | 单任务厨房的冰箱门关节位置、开度、已保持时间和是否完成；完成时记录一行事件 |
| `control_brain.csv` | control | 每采用一段动作的观测时刻、到达延迟、推理耗时和行数 |
| `control_aux_joint.csv` | control | 每个手指关节的位置、速度和目标位置 |
| `vla_chunks.csv` | vla_runtime | 每发布一段的帧时间、配对的状态时间、推理耗时和步数 |

自动化入口见 [策略仿真](../tests/policies/README.md) 的 `--scene` 和 `--vla-replay`。
