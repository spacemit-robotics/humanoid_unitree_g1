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
BFM-Zero 还检查仿真和实机菜单、动作计时、保持和取消。该测试不包含物理仿真。

## 三进程仿真

准备好 [BFM-Zero 编码器与步态库](../../docs/bfm_zero_sim.md#通用步态摇杆) 后，
运行 `python3 -B application/native/humanoid_unitree_g1/tests/policies/test_bfm_stick.py`。
它通过操作端启动规划器，检查四种杆量指令的运动方向、松杆后的位移和转角、
停止规划器后的目录动作以及切回站立策略。直行 8 秒至少前进 3 m，途中侧偏不超过 45 cm，
结束时侧偏不超过 35 cm 且不超过前进距离的 10%，航向偏差不超过 15°，停稳后不超过 10°。

在 K3 上测试双核 INT8 时，先准备[本机运行包](../../docs/bfm_zero_sim.md)，不要同时设置 `G1_CONFIG`。
测试在独立目录生成仿真配置并链接模型和算子库，沿用 `run_g1.sh` 的控制进程绑核设置。
以下命令假设运行包位于 SDK 的 `output/bfm-zero-k3` 目录。

```bash
G1_BFM_ZERO_K3="$PWD/output/bfm-zero-k3" python3 -B application/native/humanoid_unitree_g1/tests/policies/test_bfm_stick.py
```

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
Dance 1/Packed 各约 131 秒，Jumps 1 约 244 秒，完整播放回归需要等待相应时长。

SuperMimic 应检查待命、完整播放、中途取消和切换模式后的站稳情况。
实机测试另需核对增益、动作中断及站稳表现；仿真中若取消后持续迈步，应先处理再落地测试。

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

`velocity:vx,vy,wz,秒数` 持续发送速度，检查实际位移或转角方向，然后归零并观察 3 秒。
`MOTION` 行给出机器人实际运动；`simulation_state.csv` 记录位置、姿态和速度。
LocoMode 在 0.2 m/s 前进指令下可能仅调整平衡姿态，0.3 m/s 可用于检查起步。

进入舞蹈模式不会自动开始动作。旧 `dance` 的完整播放仍存在仿真失稳，
不要把模式切入或模型接口测试通过当作这个动作的落地验收。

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
实机的机械范围、接线、IMU 安装与落地稳定性另行验收。
