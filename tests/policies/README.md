# 策略与动态切换测试

需要先构建 RL、MuJoCo、humanoid_common 和本机型，并下载 YAML 引用的模型及参考文件。
下面命令均在 SDK 根目录执行，不连接实际电机或 IMU。

## 模型接口

```bash
cmake -S application/native/humanoid_unitree_g1/tests/policies -B output/build/g1_policy_tests
cmake --build output/build/g1_policy_tests -j4
output/build/g1_policy_tests/test_policy_catalog application/native/humanoid_unitree_g1/config/g1.yaml
```

逐个加载配置中的 ONNX，按各自的观测、动作映射和参考协议推理，检查维度和有限数值。
BFM-Zero 还检查默认配置下的腰部侧倾速度脉冲响应、四帧历史、仿真和实机菜单、仿真专属动作与起身阶段的倾角范围、动作计时、保持和取消。该测试不包含物理仿真。

## 三进程仿真

准备好 [BFM-Zero 编码器与步态库](../../docs/bfm_zero_sim.md#通用步态摇杆) 后，
运行 `python3 -B application/native/humanoid_unitree_g1/tests/policies/test_bfm_stick.py`。
它通过操作端启动规划器，检查四种杆量指令的运动方向、松杆后的位移和转角、
停止规划器后的目录动作以及切回站立策略。直行 8 秒至少前进 3 m，途中侧偏不超过 45 cm，
结束时侧偏不超过 35 cm 且不超过前进距离的 10%，航向偏差不超过 15°，停稳后不超过 10°。

K3 使用默认双核 INT8 配置，需先准备[配套算子库](../../docs/bfm_zero_sim.md#资源准备)。同一命令在 x86_64 上通过仿真启动脚本选择 FP32。
直接调用 `test_policy_catalog` 会按传入的 YAML 加载模型。PC 离线检查请使用仿真生成的 `state/humanoid-operator/g1/g1-sim.yaml` 并按机型说明选择 SONIC FP32 解码器。

其他策略也可以单独运行三进程仿真。

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py
```

启动独立的 driver、control、operator，自动完成 DAMP→HOME→ZERO→RL，
默认进入常规运控（LocoMode），零速度站立，非零速度行走。
然后依次切换 stand、walk_mjlab、walk_rlgym、walk_mjlab。
每次交接保持 RL，检查请求完成、故障状态和切换后 5 秒运行。
测试使用独立共享内存、端口、日志目录，禁用手柄和音频，退出时仅停止自己启动的进程。

测试其他策略：

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial dance_mode --policies idle wait:20 idle action:dance finished action:kungfu finished
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --policies dance_mode idle action:dance1 finished action:packed finished action:jumps1 finished
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --policies dance_mode action:dance1 cancel finished sonic idle action:standing finished
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --policies supermimic_mode idle wait:60 idle action:sm_walk finished action:sm_clap finished action:sm_point finished action:sm_dance finished stand
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial supermimic_mode --policies idle action:sm_dance wait:4 cancel action:sm_walk wait:5 cancel action:sm_point wait:3 stand
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial supermimic_mode --policies idle action:sm_langzi_tiqiu finished wait:5 action:sm_langzi_tiqiu wait:2 cancel wait:6 stand
```

交互动作的完整播放与中途取消：

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial sonic --policies idle action:handshake finished action:wave_chest finished action:wave_high finished action:blow_kiss finished action:clap_short finished action:wave_high wait:3 cancel wait:5 stand
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial supermimic_mode --policies idle action:sm_handshake finished action:sm_wave_chest finished action:sm_wave_high finished action:sm_blow_kiss finished action:sm_clap_short finished action:sm_wave_high wait:3 cancel wait:5 stand
```

`action:<ID>` 触发模式内动作；`idle` 检查进入模式后不自动播放；`finished` 等待
动作结束并检查仍在原模式；`cancel` 取消动作；`wait:<秒数>` 保持运行。
动作由规划器执行时（例如 `pico_teleop`），`action:<ID>` 等到规划器开始运行，`cancel` 等到它停止。
Dance 1/Packed 各约 131 秒，Jumps 1 约 244 秒，完整播放回归需要等待相应时长。

对 SuperMimic，重点检查待命、完整播放、中途取消和切换模式后能否站稳。
仿真中取消动作后仍持续迈步时，先解决问题再上实机。

行走、停止和舞蹈待命交接：

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --policies velocity:0.3,0,0,5 velocity:-0.3,0,0,5 velocity:0,0.3,0,5 velocity:0,-0.3,0,5 velocity:0,0,0.5,5 velocity:0,0,-0.5,5 wait:20
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --policies velocity:0.3,0,0,5 dance_mode idle wait:20 action:dance1 wait:10 cancel finished stand idle
```

规划器的启动、遥控行走、停止，以及带规划器运行时切换模式：

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial sonic --no-lock-memory --policies idle planner:sonic_planner velocity:0.4,0,0,6 velocity:0,0,0.5,4 planner_stop idle action:wave_chest finished
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial sonic --no-lock-memory --policies planner:sonic_planner velocity:0.3,0,0,4 stand sonic idle planner:sonic_planner planner_stop
```

`planner:<ID>` 启动当前策略登记的规划器，等待其加载、预热并进入运行，检查仍在 RL 且
机器人未倒；`planner_stop` 停止规划器，等待参考交还后检查同样的条件。规划器运行期间的
`velocity` 步骤把速度交给规划器。第二条命令在规划器运行时切换模式，交接前规划器先收步
并交还参考；回到 SONIC 运控后规划器重新加载。

带灵巧手的平地、抽屉演示场景，以及用回放的动作段走通相机流 → 大脑进程 → 规划器 → 跟踪策略：

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --scene dex3 --initial sonic_v1_1 --no-lock-memory --policies idle wait:10
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --scene locomanilab --initial sonic_v1_1 --no-lock-memory --vla-replay chunks.npz --policies idle planner:gr00t planner:gr00t:open_drawer planner:gr00t: planner_stop idle
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_mobile_manipulation.py chunks.npz
```

`--scene` 选择 `stairs`、`office`、`locomanilab`、`parkour`、`dex3` 或 `kitchen`。
不指定时使用机型配置的场景。LocoManiLab 操作场景和厨房
需先按[移动操作说明](../../docs/vision_task.md)下载。其他已安装任务可用
`--scene lml=ithor_bedroom_open_laptop_329` 等场景参数，任务指令与动作回放需另行匹配。
`--vla-replay <文件>` 在仿真启动后运行
`run_vla_g1.sh --replay`，按文件里的动作段发布，`--vla-replay-latency <毫秒>` 给出每段的耗时
（默认 400）；操作端、本地感知流、状态和动作段使用测试副本里的独立端口，日志在输出目录的 `vla.log`。
`planner:gr00t` 只进入待命，`planner:gr00t:KEY` 只发送预设键，末尾保留空参数
`planner:gr00t:` 停止当前指令，`planner_stop` 退出规划器。`test_mobile_manipulation.py` 在抽屉演示场景中验证
切入 SONIC v1.1、挥手、长时间待命、发令、换令、停止、继续、退出、摇杆后退、再次进入和切回站立。
它检查连续时间、行走后的位置、两次进出的执行器数和机体质量，以及四次拉开指令的动作段。站立回放期间抽屉保持关闭，发送关抽屉指令时还会验证自动停止。建议使用至少 30 段能保持站立的
SONIC v1.1 动作，每段 64 帧，包含两只手的目标。回放只验证控制链路。

在安装场景包后，可用以下两条命令验证移动操作场景。第一条需要 Python MuJoCo 3.4 和 NumPy，
独立检查办公室与操作场景分离、相机和柜体与原始场景的相对位姿、两条指令的目标关节、停止阈值及滑轨行程。第二条使用 SDK 进程验证连续控制。

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_locomanilab_scene.py
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_mobile_manipulation.py --scene locomanilab standing_hands.npz
```

回放文件里的动作段用完后大脑进程退出，规划器随后因等不到新的一段进入失败状态并回到待命，
所以 `planner_stop` 要排在动作段用完之前。厨房场景的任务判定记录在 driver 日志的
`sim_scene_task.csv`，手指的位置和目标记录在 control 日志的 `control_aux_joint.csv`。

用录制的人体姿态走通 `pico_runtime` → 规划器 → SONIC，从交互动作“遥操”启动：

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial sonic --no-lock-memory --pico-replay recording.jsonl --policies idle action:pico_teleop wait:20 cancel idle
```

`--pico-replay <文件>` 在仿真启动后运行 `run_pico_g1.sh --replay`，录制由 `run_pico_g1.sh --trace` 生成，
日志在输出目录的 `pico.log`。它不能与 `--vla-replay` 同时使用，`cancel` 要排在录制播完之前。在 PC 上用 `G1_CONFIG` 指定
使用 FP32 解码器的配置，见 [PICO 全身遥操说明](../../docs/pico_teleop.md#在一台-pc-上运行)。
两种回放的进程报错退出时测试失败，即使策略序列没有用到它。

机器同时有其他重负载时，SONIC v1.1 的推理可能超过 `rl_safety.inference_deadline_s`（20 ms），
连续超时后报 `policy/command_timeout` 并进入 SAFETY。遇到这类失败先看
`control_inference_progress_sonic_v1_1.csv` 里的推理耗时，机器空闲后重跑。

`velocity:vx,vy,wz,秒数` 持续发送速度，检查实际位移或转角方向，然后归零并观察 3 秒。
`MOTION` 行给出机器人实际运动。`simulation_state.csv` 记录位置、姿态、速度和交互阶段。
LocoMode 在 0.2 m/s 前进指令下可能仅调整平衡姿态，0.3 m/s 可用于检查起步。

录制[动作预览](../../docs/action_previews.md)时，`step` 标识客户端正在执行的命令。
进入 `finished` 步骤时动作可能仍在播放，也可能已结束。请用 `interaction_phase` 确定播放边界。
在预览渲染环境中运行以下离线测试，检查短动作、跨步骤播放和不同仿真速度下的裁剪结果。

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_preview_trajectory.py
```

进入舞蹈模式不会自动开始动作。`dance` 在仿真中完整播放时可能失稳，
模式切换或模型接口测试通过不代表这个动作可以在实机上播放。

`--viewer` 显示仿真窗口，`--initial <ID>` 选择初始策略。
`--transition-duration <秒数>` 仅覆盖测试副本中的交接时长，用于对比；不修改机型配置。
`--idle-policy <策略 ID>` 仅替换测试副本的动作模式待命策略，用于交接对比。
`--no-lock-memory` 关闭测试副本的线程内存锁定。control 进程锁定内存后，SONIC 规划器（约 774 MB）
等大模型受 `RLIMIT_MEMLOCK` 限制，开发机默认上限不够时初始化会报内存分配失败。
`--policy-trace` 记录逐帧观测、动作及关节目标，用于与模型配套控制计算对照。
结果及完整进程日志存于脚本打印的 `output/g1_policy_sim_*` 目录。

手动查看切换效果：

```bash
source build/envsetup.sh
run_g1.sh --sim
```

先按 DAMP→HOME→ZERO→RL 进入默认常规运控，再选择同组模式。
舞蹈运控、SuperMimic 运控进入后站立待命，TUI 主页面按 A 打开动作列表，再选择开始；网页从动作列表触发。
SONIC 运控中 TUI 按 N 打开规划器列表、Enter 启动，进入运行后按 v 进入速度页遥控，按 C 停止规划器。
仿真通过后，仍需在实机上单独检查机械范围、接线、IMU 安装与落地稳定性。

## 跑酷场景回归

日常遥控用 `resources/xml/scene_parkour.xml`，在默认 `scene.xml` 上加一个台面和一个白色箭头。台面位姿按 08 翻越的起点和朝向换算，箭头位于出生点并指向 +X。箭头使用无碰撞的第 1 组几何体。策略深度仅渲染第 0、2 组。

两处跑酷台面使用 `contype=2, conaffinity=0`，只与 G1 的 `parkour_contact` 接触。各连杆上的球体和胶囊体取自 InstinctMJ `03563ee` 的 `g1_29dof_torsobase_popsicle.xml`，使用第 3 组、零密度和 `contype=0, conaffinity=2`。这些形状不参与地面接触或自碰撞。该选择由场景决定，同一场景内切换策略不会改变接触模型。

在 SDK 根目录从出生点验证翻越、恢复摇杆并切回站立。检查 `simulation_state.csv` 确认机器人越过台面并在另一侧站稳。

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --scene scene_parkour.xml --policies parkour planner_stop action:run_08 finished wait:1 stand
```

用 MuJoCo 加载本目录 [parkour_regression.xml](parkour_regression.xml) 可复现十组跑酷场地。坡障、有墙区域和十组 `route_NN_start`、`route_NN_heading` 标记仅保留在回归场地中。该场地不显示白色箭头，也不加入网页场景列表。

下表编号用于定位测试起点和比对原始参考。不同场地复用同一动作入口，深度图随场地变化。回归场地的圆点也会被 MuJoCo 渲染到深度图里，检查无标记的相机输入时请用日常场景。

| 操作接口动作 | 无墙场地 | 有墙场地 |
| --- | --- | --- |
| 前滚 `action:run_00` | 00 平地、01 坡障 | 05 平地、09 坡障 |
| 跪撑上台 `action:run_06` | 06 台面 | 02 台面 |
| 跳坐 `action:run_07` | 07 台面 | 03 台面 |
| 翻越 `action:run_08` | 08 台面 | 04 台面 |

准备好跑酷参考资源后，在机型目录执行 `python3 tests/policies/test_parkour_routes.py`，逐帧核对十条参考与操作接口动作的对应关系。

跳坐和跪撑上台对起点敏感，测试前先把机器人对准场地中对应的 `route_NN_start` 和 `route_NN_heading` 标记。没有对准时，机器人可能侧倒，或因俯仰超过 0.7 rad 触发保护。跪撑上台目前不稳定，从 06 的起点开始也可能触发俯仰保护。
