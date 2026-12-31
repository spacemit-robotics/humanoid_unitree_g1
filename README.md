# humanoid_unitree_g1 — Unitree G1

## 项目简介

Unitree G1 人形机器人应用包，29 自由度（腿 12 + 腰 3 + 臂 14）。包含该机型专属的 YAML 配置、MuJoCo 仿真资源、RL 策略接口及启动脚本，通用控制逻辑见 `humanoid_common` 仓库。

## 功能特性

支持：

- FSM 完整控制流程（driver + control + hmi 三进程），支持仿真与真实硬件。
- sim2sim 跨机推理（PC 仿真 + K3 板卡 RL 推理），通信支持 SHM、UDP 和 DDS。
- 单机一键启动、开机服务，以及 TUI、网页和手柄遥控。
- 通过 YAML 配置运控模式、模式内动作和运行中的策略交接。
- 可选的 [Omni Agent 语音动作](integrations/omni_agent/README.md)：唤醒后对话，授权后用口令点播挥手、握手、鼓掌等动作，随时可以人工接管。默认不启动。
- [Agent 地点导航](integrations/omni_agent/README.md#地点导航) 由 Agent 发目标、收回速度并验证到达，支持仿真与实机，须单独启动并授权。

| 显示名称 | 策略键 | 执行方式 |
| --- | --- | --- |
| 常规运控（LocoMode） | `stand` | 默认模式；29 轴站走策略，零速站立，收到速度后行走 |
| 常规运控（MJLab） | `walk_mjlab` | 29 轴行走，零命令站立 |
| 常规运控（RL Gym） | `walk_rlgym` | 12 轴腿部策略，上身保持准备姿态；零速仍有步态相位 |
| 舞蹈运控 | `dance_mode` | 仅仿真可用（`enabled_in: [sim]`）；进入后站立待命，从动作列表触发舞蹈、功夫、Dance 1、Packed、Jumps 1 |
| SONIC 运控 | `sonic` | 播放参考动作，或启动“SONIC 规划行走”或“通用步态摇杆” |
| 感知运控（Hiking） | `hiking` | SDK torso 相机深度经 ZMQ 输入；支持仿真和 RealSense 实机桥接 |
| SONIC v1.1 运控 | `sonic_v1_1` | 仅仿真，支持交互动作、规划行走、通用步态摇杆和移动操作 |
| 地形运控（Watch Your Step） | `watch_your_step` | 仅仿真；使用局部高程图和骨盆线速度，MuJoCo 窗口显示地形与模型预测的两个落脚采样区 |
| SuperMimic 运控 | `supermimic_mode` | 播放参考动作，或启动“通用步态摇杆” |
| [BFM-Zero 运控](docs/bfm_zero_sim.md) | `bfm_zero` | 支持通用步态摇杆，实机 11 项，仿真另有侧向移动、转身及 5 项保持动作 |
| 感知行走与跑酷运控 | `parkour` | 仅仿真。`--parkour` 在默认场景加一个台面，出生点和脚下箭头对准翻越起点。进入后自动启用通用步态摇杆，停稳后可点播四项动作，见[操作说明](docs/perceptive_control.md#感知行走与跑酷仅仿真) |

## 网页选择启动方式

机器人可以悬挂启动，也可以坐在凳子上启动，默认悬挂启动。先在已编译的 SDK 根目录启动仿真，实机改用 `run_g1.sh --real`：

```bash
source build/envsetup.sh
run_g1.sh --sim --no-tui
```

打开[本机控制页](http://127.0.0.1:8766/)并接管控制，实机的网页入口见[手机遥控](docs/phone_teleop.md)。在「运行状态」中选择启动方式。只有掉电且无故障时才能切换，切换本身不会使能电机。仿真切换时会重新加载场景，网页自动重连后需要重新接管。以 `--stairs`、`--office` 或 `--parkour` 启动时，网页不提供启动方式切换。

| 启动方式 | 操作顺序 |
| --- | --- |
| 悬挂启动（默认） | 阻尼 → 复位 → 准备 → 策略控制 |
| 坐姿启动 | 阻尼 → 坐姿复位 → 等待坐姿保持 → 起身 → 站稳后进入策略控制或坐回凳子 |

### 坐姿启动

准备一张 37 cm 高、座面平整、放稳不会滑动的凳子。阻尼模式只提供阻力，不能保持坐姿，从上电到显示「坐姿保持」之前都要有人扶稳机器人上身。

1. 机器人坐到凳子上，保持掉电，在网页选择「坐姿启动」。
2. 扶稳上身，点「阻尼」，再用手调整坐姿。骨盆后倾不能超过约 57°，前倾和侧倾不能超过约 40°，否则无法进入阻尼。起身中途切回阻尼时，后倾上限也是约 40°。
3. 双脚落地，髋部弯曲超过 46°、双膝弯曲超过 57°，侧倾小于 24°、前后倾小于 38°，停稳后点「坐姿复位」。骨盆后倾时，髋部的要求随后倾角放宽，最多放宽约 11°。机器人会缓慢移动到标准坐姿。
4. 显示「坐姿保持」且常规运控就绪后，点「起身」。站稳后进入常规运控（LocoMode）。

每一步都需要手动点击，调整姿态不会触发上电、复位或起身。

### 坐回凳子

1. 切回常规运控，松开摇杆，让机器人站稳。
2. 确认凳子就在机器人身后，位置、朝向和双脚位置都合适，再点「坐回凳子」。
3. 显示「坐姿保持」后可以再次起身，也可以扶稳上身后点「掉电」。

控制器不检测凳子，机器人走动后直接返座可能坐空。掉电后机器人不再出力，可能从凳子上滑落。返座途中切到阻尼、掉电或触发保护时动作会中断，启动方式回到原来的选择，请先扶稳机器人再重新操作。

### 坐姿仿真

`run_g1.sh --sim --seat --no-tui` 直接打开带 37 cm 座位的场景，操作步骤与实机相同。仿真会替你扶住上身，坐姿复位开始约 4 秒后松开。掉电后不会自动扶正，需要在 MuJoCo 窗口按 Backspace 重置场景，再到网页确认故障。仿真中只有这个场景提供「坐回凳子」。

起坐轨迹和增益位于 [config/seat.yaml](config/seat.yaml)，按 37 cm 座高配置，不适用于其他高度。跨机部署时，driver、control 和 HMI 须使用同一版本。

## Hiking 感知仿真

`g1.yaml` 默认接收实机相机的深度。在仿真中使用 Hiking 前，先按
[感知运控说明](docs/perceptive_control.md) 改为仿真的深度和时钟配置，
编译后在 SDK 根目录启动：

```bash
# 使用统一下载入口准备模型（包含 Hiking encoder 和 actor）
bash application/native/humanoid_unitree_g1/scripts/download_models_g1.sh

# 终端 1：SDK 仿真、ZMQ 深度发布和 TUI，在 16 cm 楼梯入口出生
output/staging/bin/run_g1.sh --sim --stairs
```

启动保持 `POWER_OFF`，默认策略为 `stand`，可在 `g1.yaml` 中修改。
在终端进入 `DAMP`，选择“感知运控（Hiking）”或其他模型，再依次 `HOME → ZERO → RL`。
已处于 RL 时可直接选择 Hiking，机器人会先停下，待感知就绪后平滑切换。
Hiking 建议前进速度 `0.5 m/s`。仅关闭 TUI 加 `--no-tui`；无窗口将 `simulation.mujoco.viewer` 设为 `false`。
PC 额外安装 `libzmq3-dev libegl1-mesa-dev`。
相机位姿、协议、验证命令及实机桥接边界见 [感知运控说明](docs/perceptive_control.md)。

## 连续移动操作仿真

大脑进程 `vla_runtime`（GR00T N1.7）根据头部相机图像和任务指令，给“SONIC v1.1 运控”提供
动作隐变量和 Dex3-1 手指目标。PC 上可以回放录制的动作段。安装场景包后，正常启动仿真，
在 MuJoCo 窗口按 `Tab`，选中 `scene_locomanilab.xml` 后按回车。也可用 `--locomanilab`
直接从抽屉柜前开始。`--office` 始终进入原来的双层办公室。

```bash
output/staging/bin/download_scenes_g1.sh locomanilab         # 首次下载场景包
output/staging/bin/run_g1.sh --sim --no-tui                          # 终端 1
output/staging/bin/run_vla_g1.sh --replay chunks.npz          # 终端 2
```

网页接管后切到 SONIC v1.1，停稳再点“进入移动操作”。此时装上 Dex3，网页显示第一视角。用“拉开抽屉”和“关抽屉”操作同一个抽屉。
配置[控制板麦克风](docs/vision_task.md#按住说话)后，也可以按住说话，用中文选择同一组预设。
停止和换令都会保留灵巧手。退出模式后恢复普通遥控和假手，物体状态不变。
抽屉演示使用[仿真辅助停止](docs/vision_task.md#仿真辅助停止)，目标抽屉达到相应开度并保持 1 秒后自动回到待命。
单独的平地和厨房入口及操作步骤见[移动操作说明](docs/vision_task.md)。

在线推理时在 K3 上放置配套的 `model.gguf` 和 `mmproj.gguf`，运行 `run_vla_g1.sh` 时省略
`--replay chunks.npz`。

## PICO 全身遥操

操作员戴 PICO 头显和 Motion Tracker，“SONIC 运控”让机器人跟随全身动作。`pico_runtime`
通过 TCP 直连头显或从 XRoboToolkit 服务读取身体姿态，经“PICO 全身遥操”规划器交给 SONIC。实机上还没有验证过。
以下是仿真的启动方式：

```bash
output/staging/bin/run_g1.sh --sim --no-tui                    # 终端 1
output/staging/bin/run_pico_g1.sh --listen LOCAL_IP --peer PICO_IP  # 终端 2：替换为本机和头显的 IPv4
```

终端 2 省略所有参数可使用厂商服务，改用 `--replay recording.jsonl` 可回放录制。
在 PC 上运行前，先把 SONIC 的解码器换成 `model_decoder.onnx`。网页接管后进入 RL 并切到 SONIC 运控，
在“交互动作”中选择“遥操”并播放，站直半秒后机器人开始跟随，同时按下两个手柄的 A、B、X、Y 停止。
头显设置、PC 与 K3 的分工、断流处理和录制见 [PICO 全身遥操说明](docs/pico_teleop.md)。

该规划器依赖 `HUMANOID_ENABLE_BRAIN`，默认随 `HUMANOID_ENABLE_PERCEPTION` 开启。关闭它编译时，
SONIC 运控和其他交互动作照常可用，启动“遥操”会提示这个构建没有该规划器，机器人留在待命。

## 快速开始

### 环境准备

本应用需在 spacemit_robot SDK 内使用，依赖 `humanoid_common`、`whole_body`、`motor`、`imu`、`rl` 和 `mujoco`。

**PC 端（x86_64）**：

```bash
sudo apt install -y libeigen3-dev libyaml-cpp-dev libglfw3-dev cmake g++ python3-yaml
```

MuJoCo 与 x86_64 ONNX Runtime 由对应组件的 CMake 查找或自动获取，统一缓存到 `~/.cache/thirdparty/`，无需手动复制到系统目录。

**K3 板卡端**：

```bash
sudo apt install -y libeigen3-dev libyaml-cpp-dev spacemit-tcm pkg-config python3-yaml
```

安装 SpacemiT ONNX Runtime 的步骤见 SDK 中 `components/model_zoo/rl/README.md`；如需在 K3 显示仿真窗口，还需按 `components/simulation/mujoco/README.md` 准备图形依赖。

仿真和实机的[通用步态摇杆](docs/gamepad.md#通用步态摇杆)共用 `policy/bfm_stick/gaits.npz` 和 `policy/bfm_stick/mocap_cycles.npz`。请将两份文件放在运行控制进程的设备上。
实机驱动没有提供骨盆高度时，`bfm_stick` 使用待命参考高度 `stand_height`（0.757 米）。

升级 SDK 后，请在运行控制进程的设备上重新执行 `scripts/download_models_g1.sh`，补齐 SONIC 资源。
SONIC 的独立动作位于 `policy/sonic/references/<动作 ID>/`。
SONIC 规划器在 K3 上需要支持显式算子的 SpaceMIT EP，配套的 `planner.onnx` 和 `planner.data` 放在 `policy/sonic/planner/`。
`g1.yaml` 和 `g1_rgbd.yaml` 的 SONIC 共用 FP32 编码器 `model_encoder_routed.onnx`。
默认配置 `g1.yaml` 使用 K3 FP16 解码器 `model_decoder_fp16.onnx`，需要 ORT 提供 `libonnxruntime_spacemit_cpu_ops.so`。
在 PC 上运行 SONIC 时，将该策略的 `model_path` 指向同目录的 `model_decoder.onnx`。RGBD 联合仿真配置 `g1_rgbd.yaml` 已使用这个 FP32 解码器。

### 构建编译

完整构建在 SDK 根目录执行：

```bash
source build/envsetup.sh
lunch k3-com260-kit-humanoid-unitree-g1
m
```

依赖已构建后，只更新本机型的配置或脚本时，可在同一环境中单包安装：

```bash
cd application/native/humanoid_unitree_g1
mm
```

### 模型下载

```bash
download_models_g1.sh
```

`policy/` 不纳入 Git。脚本只从 SpacemiT 模型库下载已发布资源，并保留目录层级，不单独访问上游模型网站。所选模式的模型与参考动作路径以 `config/g1.yaml` 为准，资源清单见 [运控与动作说明](resources/motion_modes/README.md)。

BFM-Zero 在 K3 默认使用双核 INT8，需支持 RowDot 的[算子库](docs/bfm_zero_sim.md#资源准备)。x86_64 仿真自动选用 FP32。
模型缺失时先补齐对应资源，不要替换成其他模型而沿用当前观测、增益和动作尺度。实机还需配套的腰踝标定数据，准备方式见 [硬件接入](docs/hardware.md)。

### 运行示例

以下命令在 SDK 根目录加载环境后执行；每个新终端均需执行 `source build/envsetup.sh`。

**单机完整仿真**：

```bash
run_g1.sh --sim
```

默认启动三个核心进程和 TUI；只启动核心进程加 `--no-tui`。用 `--stairs` 选择 16 cm 直梯，或用 `--office` 选择两层办公室；`--dex3` 和 `--kitchen` 见[移动操作说明](docs/vision_task.md)。办公室从一层起步，楼梯分 13、6、9 级，两次平台均右转；每级高 16.5 cm、进深 26 cm、宽 1.1 m。场景选项不改变所选运控策略。

在普通场景的 MuJoCo 窗口按 `Tab` 打开场景列表，用上下键选择、回车切换，`Esc` 取消。热切换保留当前姿态、速度和运控；请在两个场景共有的地面切换。按 `Backspace` 会在当前场景出生点重新启动整套本地仿真，回到 `POWER_OFF`。
仿真网页入口为 `http://127.0.0.1:8766/`，可与 TUI、手柄同时查看，控制权仍为单一持有者；手机连接方式见 [手机遥控](docs/phone_teleop.md)。

**FSM 分终端启动**：

```bash
run_driver_g1.sh --sim  # 终端 1：MuJoCo 仿真
run_control_g1.sh      # 终端 2：控制与 RL 推理
run_hmi_g1.sh --sim    # 终端 3：操作服务
run_hmi_tui_g1.sh      # 终端 4：连接操作服务的 TUI
```

三个核心进程也可分布在 PC 与 K3 上：移动操作推荐 PC 启动 driver 和 HMI，K3 启动 control 和大脑进程。分开运行的 `run_hmi_g1.sh --sim` 也会启动本地图传网关。先在两端 `config/g1.yaml` 中配置 UDP 通信地址与端口，并确保网络互通。分终端启动时不要同时运行一键启动器。

**sim2sim（双终端）**：

```bash
run_driver_g1.sh --sim  # 终端 1（PC）
run_sim2sim_g1.sh       # 终端 2（K3 板卡）
```

**实机运行**：

完成 [硬件接入](docs/hardware.md) 后启动：

```bash
run_g1.sh --real --tui
```

仅启动服务使用 `run_g1.sh --real`。服务已运行时用 `run_hmi_tui_g1.sh` 连接，或用 `run_hmi_tui_g1.sh --status` 只读查询状态，不要重复启动占用同一电机总线的 driver。

启动保持 POWER_OFF，不自动使能。接管控制权后依次经过 DAMP、HOME、ZERO、RL，等待当前过渡完成再切下一状态。HOME 为收腿准备姿态，ZERO 使用所选策略的准备姿态。首次硬件校准、修改接线或更换模型后的验证应使用可靠支撑。

在界面中选择运控模式和动作，操作方式见 [运控与动作说明](resources/motion_modes/README.md)。

## 详细使用

主要配置与资源：

| 路径 | 用途 |
| --- | --- |
| `config/g1.yaml` | 仿真与实机共用的主配置，包括状态机、策略、遥控和日志 |
| `config/g1_hardware.yaml` | 电机总线、关节映射、腰踝耦合及 IMU 安装配置 |
| `resources/xml/`、`resources/urdf/`、`resources/meshes/` | 仿真与结构资源 |
| `resources/scenes/` | [LocoManiLab 仿真场景](docs/vision_task.md#场景)，按需运行 `download_scenes_g1.sh locomanilab` 下载 |
| `resources/kinematics/` | 腰踝耦合标定数据接口，数据单独提供 |
| `policy/` | 模型与参考动作，按 YAML 路径放置 |
| `resources/arm_interactions/`、`resources/audio/` | 可选交互动作与内置提示音 |

按功能查阅：

- [运控与动作](resources/motion_modes/README.md)：模式选择、动作触发及策略交接。
- [硬件接入](docs/hardware.md)：总线设备、IMU 安装与部署前检查。
- [耦合标定](resources/kinematics/README.md)：腰踝数据格式、关节顺序与映射接口。
- [视觉任务](docs/vision_task.md)：GR00T + SONIC v1.1 的模型、场景、运行与日志。
- [PICO 全身遥操](docs/pico_teleop.md)：头显准备、运行、断流处理与录制。
- [手柄操作](docs/gamepad.md)：按键绑定、长按、控制权与震动。
- [手机遥控](docs/phone_teleop.md)：网页入口、按键、双摇杆与速度配置。
- [动作预览](docs/action_previews.md) 介绍网页和 App 共用的动作清单、视频生成与校验。
- [提示音](docs/audio_prompts.md)：事件、播报内容与播放配置。
- [手臂动作接口](resources/arm_interactions/README.md)：可选上身轨迹格式；默认策略不挂载此目录。
- [启动器与开机服务](tests/launcher/README.md)：安装参数、服务状态与调度配置。
- [测试说明](tests/README.md)：离线映射、启动器、遥控和 MuJoCo 回归入口。

`install_g1_service.py` 可安装开机服务；新板串口接线及迁移步骤见[更换运控板](docs/hardware.md#更换运控板)。服务异常重启后仍保持 POWER_OFF，确认故障和设备状态后再接管。网页监听地址和入口由部署参数指定，仓库不保存配对凭据。

日志目录由 `logging.directory` 指定，`logging.storage` 限制占用，`logging.blackbox` 配置故障前后片段。日志、故障包和测试输出不纳入源码仓库。

## 常见问题

| 现象 | 处理 |
| --- | --- |
| ONNX 模型或参考动作不存在 | 运行 `download_models_g1.sh`，按 YAML 检查所选模式的运行资产是否完整 |
| 进程启动后通信无数据 | 检查两端通信方式、地址和端口是否匹配；跨机使用 UDP 或 DDS，并检查网络及防火墙 |
| 实机反馈未就绪 | 按 [硬件接入](docs/hardware.md) 核对设备路径、总线归属、IMU 和标定数据，保持 POWER_OFF 排查 |
| RL 控制不稳定 / 立即摔倒 | 在可靠支撑下检查关节顺序、零位、IMU 方向，以及模型配套的观测、动作尺度和增益 |
| 选择舞蹈运控后没有跳舞 | 该模式先站立待命，需在动作列表中触发具体动作 |
| 实机的模式列表中没有舞蹈运控 | 该模式配置为 `enabled_in: [sim]`，只在仿真后端列出 |
| SONIC、SuperMimic 或 BFM-Zero 运控中推摇杆不走 | 长按 LT + L3 一秒启动“通用步态摇杆”，进入运行状态后再推杆。SONIC 也可用 LT + ↑ 启动“SONIC 规划行走” |

## 版本与发布

| 版本 | 说明 |
| --- | --- |
| 0.1.0 | 初始版本，支持 G1 29-DOF FSM 与 sim2sim 仿真 |

## 贡献方式

欢迎通过本仓库的 Issue 反馈问题，或提交 Pull Request 改进配置、资源和脚本。

## License

本仓库源码文件头声明为 Apache-2.0，最终以本目录 [LICENSE](LICENSE) 文件为准。第三方许可证与版权说明见 [NOTICE](NOTICE)；运行模型、动作与媒体需按各自许可使用。
