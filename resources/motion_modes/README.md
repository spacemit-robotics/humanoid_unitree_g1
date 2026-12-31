# 运控模式与动作

`config/g1.yaml` 的 `policy_names` 定义可选模式，默认常规运控（LocoMode）。
舞蹈运控、SONIC v1.1 运控、地形运控（Watch Your Step）和感知行走与跑酷运控配置为 `enabled_in: [sim]`，只在仿真后端可选。
底层模型与动作资源放在 `policy/`，不随源码提交；
`download_models_g1.sh` 获取模型库中已发布的资源，包括 BFM-Zero 和共享步态库。BFM-Zero 在 K3 上另需配套算子库，见[资源准备说明](../../docs/bfm_zero_sim.md#资源准备)。

| 模式 | 模式 ID | 进入模式后的行为 | 模式内动作 |
| --- | --- | --- | --- |
| 常规运控（LocoMode） | `stand` | 零速站立，收到速度后行走 | 无 |
| 常规运控（MJLab） | `walk_mjlab` | 零速站立，收到速度后行走 | 无 |
| 常规运控（RL Gym） | `walk_rlgym` | 零速仍踏步，收到速度后行走 | 无 |
| 舞蹈运控 | `dance_mode` | 使用 stand 站立待命 | 舞蹈、功夫、Dance 1、Packed、Jumps 1 |
| SONIC 运控 | `sonic` | 使用中性姿态静态参考站立，等待动作请求或规划器启动 | 平稳站立、慢走、行走转身、玛卡莲娜舞、六个交互动作、律动 1～4、[遥操](../../docs/pico_teleop.md)；规划器“SONIC 规划行走”“通用步态摇杆”和“PICO 全身遥操” |
| SuperMimic 运控 | `supermimic_mode` | 跟踪静态待命参考站立，等待动作请求或规划器启动 | 走路、鼓掌、指向、闪身步、浪子踢球、六个交互动作、律动 1～4；规划器“通用步态摇杆” |
| 感知运控（Hiking） | `hiking` | 使用深度相机输入，按速度指令行走 | 无 |
| 地形运控（Watch Your Step） | `watch_your_step` | 使用局部高程图和骨盆速度，窗口显示两个预测落脚采样区 | 无 |
| [BFM-Zero 运控](../../docs/bfm_zero_sim.md) | `bfm_zero` | 自然站立，等待动作或通用步态摇杆启动 | 两端共有 11 项定时动作，仿真另有 2 项定时动作和 5 项保持动作；规划器“通用步态摇杆” |
| [感知行走与跑酷运控](../../docs/perceptive_control.md) | `parkour` | 使用深度相机输入，自动启动通用步态摇杆 | 前滚、跪撑上台、跳坐、翻越 |
| SONIC v1.1 运控 | `sonic_v1_1` | 使用中性姿态静态参考站立，等待规划器启动 | 共用 SONIC 动作目录、规划行走、通用步态摇杆，另支持移动操作 |

SONIC 和 SuperMimic 还可从动作列表点播扭扭舞、热身、街舞、查尔斯顿 2、太极、江南 Style、樱花胜利摇摆、迪斯科摇摆和复古扭步。其中热身、太极和江南 Style 仅在仿真中开放。

舞蹈运控使用 `policy_actions.idle_policy: stand`。只有收到动作请求，
才后台加载对应模型并交接；动作结束或取消后回到该模式的 stand，等待下一条请求。
SONIC 运控和 SuperMimic 运控由同一个跟踪策略完成待命和动作：待命时跟踪目录默认动作的静态参考，
触发动作只替换参考，不切换模型、不重置观测历史。
选模式、进入 RL、重复收到同一条请求，都不会自动开始或重复播放动作。
`stand` 是 LocoMode 的策略键。单独选择时可以遥控行走，用作舞蹈待命时只保持站立。

| 动作 | 动作 ID | 执行策略 | 模型及参考资源（相对机型目录） |
| --- | --- | --- | --- |
| 舞蹈 | `dance` | `dance` | `policy/dance/dance_0605.onnx`，内置 18 秒动作 |
| 功夫 | `kungfu` | `kungfu` | `policy/kungfu/kungfu_0609.onnx`，内置 18 秒动作 |
| Dance 1 | `dance1` | `tracking` | `policy/tracking/`，配套参考 131.48 秒 |
| Packed | `packed` | `tracking_packed` | `policy/tracking_packed/`，配套参考 131.48 秒 |
| Jumps 1 | `jumps1` | `tracking_wbt_jumps1` | `policy/tracking_wbt_jumps1/`，配套参考 244.44 秒 |
| 平稳站立 | `standing` | `sonic`、`sonic_v1_1` | `policy/sonic/references/standing/`，两帧相同的中性姿态参考 |
| 遥操 | `pico_teleop` | `sonic` | 没有参考文件。启动规划器 `pico_teleop`，跟随戴 PICO 的操作员 |
| 慢走 | `slow_walk` | `sonic` | `policy/sonic/references/slow_walk/`，5.46 秒，起步、向前四步、停稳 |
| 行走转身 | `walk` | `sonic` | `policy/sonic/references/walk/`，9.10 秒 |
| 玛卡莲娜舞 | `macarena` | `sonic` | `policy/sonic/references/macarena/`，27.50 秒 |
| 待命 | `sm_standby` | `supermimic_mode` | `policy/supermimic/references/standby.npz`，两帧相同的待命姿态参考 |
| 走路 | `sm_walk` | `supermimic_mode` | `policy/supermimic/references/walk.npz`，10.3 秒 |
| 鼓掌 | `sm_clap` | `supermimic_mode` | `policy/supermimic/references/clap.npz`，17.0 秒 |
| 指向 | `sm_point` | `supermimic_mode` | `policy/supermimic/references/point.npz`，10.7 秒 |
| 闪身步 | `sm_dance` | `supermimic_mode` | `policy/supermimic/references/dance.npz`，11.2 秒 |
| 浪子踢球 | `sm_langzi_tiqiu` | `supermimic_mode` | `policy/supermimic/references/langzi_tiqiu.npz`，约 9.1 秒 |

两个跟踪模式均支持以下交互参考，时长包含首尾各 0.5 秒待命和 1.5 秒过渡：

| 动作 | SONIC 动作 ID | SuperMimic 动作 ID | 时长 |
| --- | --- | --- | --- |
| 握手 | `handshake` | `sm_handshake` | 7.0 秒，含伸手停留 2 秒 |
| 高举挥手 | `wave_high` | `sm_wave_high` | 9.7 秒 |
| 胸前挥手 | `wave_chest` | `sm_wave_chest` | 6.6 秒 |
| 飞吻 | `blow_kiss` | `sm_blow_kiss` | 7.0 秒 |
| 鼓掌（短） | `clap_short` | `sm_clap_short` | 6.2 秒 |
| 挥手鼓掌飞吻 | `greeting_sequence` | `sm_greeting_sequence` | 约 13.9 秒 |

这些动作在 TUI 和网页的动作列表中选择，没有手柄绑定。播放时双腿保持站立，以上身动作为主，
完成后回到待命姿态，也可以提前取消。`sm_clap` 是另一段 17 秒的长鼓掌。

前五项是不同模型，common 按 `policy_actions.actions.<ID>.policy` 调度；
SONIC、SuperMimic 分别使用同一模型的 `sonic_actions`、`supermimic_actions` 参考目录。
它们在客户端都采用“选模式，再触发动作”。SuperMimic 动作参考首尾为待命姿态，
每端包含 0.5 秒待命和 1.5 秒过渡，完整播放后保持末帧。
待命参考使用策略默认关节姿态、直立骨盆和由 MJCF 脚底接触点确定的高度。
走路片段向前约 2.7 m；闪身步包含小幅跳跃，操作前应留出活动空间。
新增动作只需配置对应目录和资源，不在 common 中写机型名或固定动作数量。
SONIC 的行走转身和舞蹈使用 GEAR-SONIC 的 G1 示例参考，每个目录提供
`joint_pos.csv`、`joint_vel.csv`、`body_quat.csv`，50 Hz，关节顺序保持模型顺序。
TUI 按 A 选择动作，播放期间按 C 取消回到站立；网页复用同一动作列表。
慢走的末尾回到中性站姿并保持；其他动作完整播放后保持末帧。
可从列表再次选择平稳站立或其他动作。
手柄 RT+A/B/X 分别触发站立、行走转身、玛卡莲娜舞，均长按 1 秒。
RT+↑ 长按 1 秒触发慢走，每次触发只播放一次。慢走参考来自 BONES-SEED，
需依照其许可获取，不随源码分发。
这是参考动作播放；按速度指令自由行走使用下述“SONIC 规划行走”规划器。

SONIC 运控在 `policy_adapter.planners` 中列出规划器 `sonic_planner`（显示名“SONIC 规划行走”，
登记在 `motion_planners`）。进入 RL 后仍先站立待命，规划器不自动加载；在 TUI 按 `N`、
网页规划器面板点“启动”或手柄 LT+↑ 长按 1 秒后开始加载和预热，界面显示阶段和进度，
期间机器人保持待命。进入运行后速度指令交给规划器，由它生成连续参考动作，界面显示
单次规划耗时和每秒规划次数。停止规划器（TUI `C`、网页“停止”、手柄 RT 长按 1 秒）时先按
零速度收步站稳，再过渡回待命参考，不退出 RL、不切换模型。规划器运行期间不能播放目录
动作，目录动作播放期间不能启动规划器。同一次 RL 内再次启动不重新加载；离开 RL 后
规划器被卸载。规划器加载或规划失败时回到待命并显示原因，RL 继续运行。

SONIC 使用独立的 encoder 和 decoder，
先将参考编码为 64 维 latent，再与 930 维本体历史拼接交给 decoder，每秒执行 50 次。
动作播放与规划行走共用这两个模型。规划器首次启动时加载并预热，在 K3 上通过
SpaceMIT EP 生成参考。规划线程使用 CPU 0，推理默认使用 4 个 A100 核（8、10、12、14）。
SONIC encoder 和 decoder 复用 `g1_cpu_runtime`：CPU 推理、2 线程、关闭忙等，
调用线程为 `rl_infer`（CPU 7），额外 worker 绑定 CPU 4。encoder 与 decoder 串行执行，
共用这两个物理核，不占 A100。驱动、控制仍使用 CPU 1、2。
无桌面服务配置将日志/HMI 等后台任务限制在 CPU 0、3、5、6；网络和 USB2 中断移到 CPU 3，
电机/IMU USB 保持 CPU 6，Type-C 音频保持 CPU 5。其他主机可统一修改该 YAML 锚点。
提前量为 40 ms；行走每 1 s、跑步每 0.1 s、爬行每 0.2 s 重规划，
每 100 ms 检查指令变化，使用最新指令，不积压请求；推理超时跳过错过的检查拍。
允许规划输出 9–11 个 token；迟到轨迹跳过过期部分并完成 8 帧混合。
其他主机可按可用核心调整这组配置；`events.log` 的 `RL runtime ready`、
`SONIC encoder ready`、`SONIC planner model ready` 记录 provider 和 worker 实际落核与调度。

SONIC v1.1 运控使用 SONIC v1.1 的 `model_encoder_int8.onnx` 和
`model_decoder_int8.onnx`
（`policy/sonic_v1_1/`），观测、增益、默认姿态和动作尺度与 SONIC 运控相同，隐变量空间为
`sonic_v1_1`。“移动操作”（`gr00t`，类型 `brain`，参考 `latent/v1`）待命期间跟踪站立参考，收到动作段后解码器直接
使用大脑进程给出的隐变量，不再编码参考动作；同一段数据里的手指目标经
`robot_base.auxiliary_joints` 下发给 Dex3-1 灵巧手。模型、场景和启动方式见
[移动操作说明](../../docs/vision_task.md)。

SuperMimic 使用 SuperMimic-Repro-Sim2Real 的 `e13i_0291000` 模型，
以 50 Hz 推理（`infer_decimation: 1`），复用 `g1_cpu_runtime`。
关节顺序为 `robot_base.joint_names` 的 29 轴顺序，增益、默认姿态及动作尺度来自配套的 `deploy_config.json`。

| 模型输入／输出 | 内容 |
| --- | --- |
| `obs_hist` | 10 帧 × 93：q−q0、dq、gyro、重力投影、上一帧原始 action；按项排列，旧帧在前 |
| `goal` | 10 帧 × 68：参考 q−q0、dq、骨盆重力投影、骨盆系角速度、航向系线速度、骨盆高度 |
| `actions` | 29 维；q_target = q0 + action_scale · action |

播放时参考窗口为未来第 1–10 拍，即提前 20–200 ms；待命和播放结束后保持静态参考。
`target_position_lower/upper` 对模型输出的关节目标截幅后继续控制。

RL 内选择同组模式时保持控制：速度归零，后台加载目标，当前策略到达交接点后切换。
普通站走策略在零速有效推理帧交接；定时动作播放中选择其他模式会等待末帧。
需要提前结束时先取消动作，准备好待命策略后从当前有效目标交接，位置与增益同步过渡。
SONIC、SuperMimic 的取消由自身参考过渡处理。模型加载失败保持当前控制并显示动作失败。
机型交接等待上限为 300 秒，HOME/ZERO 中不切换模式。

各执行策略的观测、历史、动作尺度与增益独立保留。
内置定时舞蹈不叠加输出过渡延迟；回待命使用 stand 的 0.5 秒目标与增益过渡。
进入模式的 ZERO 姿态也来自该模式的待命策略。

SuperMimic 取消及模式交接时，原动作继续推进并逐渐减弱，过渡回待命参考。
`supermimic_actions.transition_duration` 为 1 秒；单动作的 `cancel_transition_duration` 可覆盖返回时长，
闪身步配置为 2 秒，其他动作保持 1 秒。过渡期间显示退出阶段，结束后允许下一个动作或模式接管。
取消动作不会立即失能电机。

台阶场景启动命令为 `run_g1.sh --sim --stairs`。它仅增加仿真地形，不改变模型能力；
常规运控不是专门的越障模型，上下楼梯请选择 Hiking。

## 资源文件

模型和参考动作使用已发布的资源，由 `download_models_g1.sh` 下载到 `policy/`。
SuperMimic 使用 `policy/supermimic/policy.onnx` 和 `references/*.npz`。
NPZ 使用 50 Hz：`joint_pos`、`joint_vel` 为 `[T,29]`；`body_pos_w`、
`body_quat_w`（wxyz）、`body_lin_vel_w`、`body_ang_vel_w` 仅含骨盆，`anchor_body_index: 0`。
模型权重及动作数据遵循各自来源的许可。

验证命令见 [策略测试](../../tests/policies/README.md)。
