# PICO 全身遥操（SONIC）

操作员戴 PICO 头显和 Motion Tracker，“SONIC 运控”让机器人跟随全身动作，包括手臂、躯干、下蹲和迈步。
仿真和实机都可选择，实机上还没有验证过，首次试用须有可靠支撑和专人看护。
实机可用 TCP 直连或厂商服务接收头显数据，录制回放仅用于仿真。

```text
PICO 头显 ── TCP 直连或厂商服务 ──► pico_runtime ── 姿态窗口 ──► “PICO 全身遥操”规划器 ──► SONIC 运控
                                         ▲                              │
                                         └────────── 机器人状态 ◄───────┘
```

`pico_runtime` 从头显应用或本机厂商服务读取 24 个身体关节，判断操作员是否站直，平滑后按 20 ms
间隔取最近 10 帧，作为 `smpl_window/v1` 发给控制进程里的规划器。
消息格式和处理过程见 `humanoid_common` 的 README“PICO 全身遥操（pico_runtime）”。

以下命令在 SDK 根目录执行。

## 准备

| 项目 | 要求 |
| --- | --- |
| SONIC 模型 | 用 `download_models_g1.sh` 下载，放在运行控制进程的设备上 |
| TCP 直连 | 在 common 构建时启用 `HUMANOID_ENABLE_BRAIN`，接收端已编入 `pico_runtime`，不需要装厂商服务或客户端库 |
| XRoboToolkit 服务（仅厂商模式） | 与 `pico_runtime` 运行在同一台设备。安装方法见 [XRoboToolkit PC Service](https://github.com/XR-Robotics/XRoboToolkit-PC-Service)，K3 需从源码构建 riscv64 版本 |
| `libPXREARobotSDK.so`（仅厂商模式） | 该服务的客户端库，按厂商条款使用，SDK 不附带。默认依次查找系统库路径和 `/opt/apps/roboticsservice/SDK/x64/`，其他位置用 `--sdk` 或 `pico_runtime.sdk_library` 指定 |
| 头显应用 | 打开 Head 和 Controller，把 `PICO Motion Tracker - Mode` 设为全身模式（Full Body），完成全身标定后打开 `Send` |

### 选择头显连接方式

- **直连**。在运行 `pico_runtime` 的设备上执行下面的命令，把 `LOCAL_IP` 换成本机能被头显访问的 IPv4，
  `PICO_IP` 换成头显的 IPv4。启动后打开头显应用，在弹窗中点选 `LOCAL_IP` 就会连接。
  没有弹窗时，在应用的 Network 栏点 `Enter`，手动填写同一个 `LOCAL_IP`。
  端口为 TCP 63901。先退出占用该端口的 XRoboToolkit 服务，配置里不要设置 `sdk_library`。
- **厂商服务**。先启动 XRoboToolkit 服务，再运行不带 `--listen` 的启动脚本。服务只向一个程序发送数据。
  若 SDK 不在默认路径，用 `--sdk` 指定动态库。

```bash
output/staging/bin/run_pico_g1.sh --listen LOCAL_IP --peer PICO_IP
```

直连支持一台头显。监听地址不能填 `0.0.0.0`。省略 `--peer` 时允许任意来源连接，用于实机时务必填写。
`--device` 可进一步限定序列号。协议不带认证和加密，只在可信网络使用。
断开后可以重新连接。网页遥控和人体姿态窗口仍走原有接口。

弹窗来自接收端的通告。没有头显连接时，它每 5 秒向 UDP 29888 发送一次 `LOCAL_IP`：填了 `--peer` 只发给这台头显，
省略则广播到本机所在子网。路由器隔离无线设备时，头显收不到广播。
在应用中点选地址或关掉弹窗后不再弹出，要换地址时重启应用，或手动填写。

遥操期间保持头显应用在前台，头显要处于追踪状态。手柄位姿不参与机器人动作，手柄只用来按键停止。
已发布的头显应用不上报手柄的追踪状态，手柄丢失时 `pico_runtime` 看不出来，遥操会继续。

### 自动启动

`run_g1.sh` 会在操作员启动“遥操”后自动启动 `pico_runtime`，不需要另开终端。连接参数写在环境变量 `G1_PICO_ARGS` 中：

```bash
export G1_PICO_ARGS='--listen LOCAL_IP --peer PICO_IP'
output/staging/bin/run_g1.sh --real
```

不设置时使用厂商服务。第一次启动“遥操”后头显才能连接，之后 `pico_runtime` 保持运行，再次遥操时不用重连，
它随 `run_g1.sh` 一起退出。输出在本次启动日志目录的 `pico.log`。已经手动运行 `run_pico_g1.sh` 时不会重复启动；
它中途退出后，要重新播放“遥操”才会自动启动。
设置 `G1_PICO_AUTOSTART=no` 可关闭自动启动。

## 在一台 PC 上运行

PC 不支持默认的 K3 FP16 解码器，先生成一份使用 FP32 解码器的配置：

```bash
sed 's@policy/sonic/model_decoder_fp16.onnx@policy/sonic/model_decoder.onnx@' \
  application/native/humanoid_unitree_g1/config/g1.yaml > application/native/humanoid_unitree_g1/config/g1_pc.yaml
export G1_CONFIG=$PWD/application/native/humanoid_unitree_g1/config/g1_pc.yaml   # 两个终端都要设置
output/staging/bin/run_g1.sh --sim --no-tui                    # 终端 1
output/staging/bin/run_pico_g1.sh --replay recording.jsonl     # 终端 2：回放录制，不需要头显
```

接头显时，终端 2 换成[上面的连接命令](#选择头显连接方式)。

跟随人体姿态时，SONIC 的编码器比播放动作时慢，在测试 PC 上每步多 3～5 ms。每步推理须在 20 ms 内完成，
运行期间不要在同一台 PC 上编译或运行其他重负载。

## PC 与 K3 分工

头显连接 K3，由 K3 接收身体数据并运行控制进程，PC 只负责仿真和网页。直连时 `LOCAL_IP` 填 K3 的 IPv4：

| 设备 | 进程 |
| --- | --- |
| PC | `run_driver_g1.sh --sim`、`run_hmi_g1.sh --sim` |
| K3 | `run_control_g1.sh`、`run_pico_g1.sh` |

两端 `config/g1.yaml` 的 `transport.type` 都设为 `udp`，`driver_ip` 和 `hmi_ip` 填 PC 地址，
`control_ip` 填 K3 地址。`pico_runtime` 与控制进程在同一台设备，两者之间的端点只监听 `127.0.0.1`，不用修改。

启动前确认 K3 上有 `libonnxruntime_spacemit_cpu_ops.so`，默认的 FP16 解码器需要它。`spacemit-onnxruntime`
2.0.8+20261202 不含这个库，2.0.8+20261215 含有。

K3 上（Bianbu 4.0.6）回放一段 48 秒的录制、由 PC 仿真时，跟随人体姿态的推理每步中位数 11.5 ms，99% 不超过
12.2 ms，最长 12.4 ms。单步推理超过 20 ms 时结果会被丢弃；连续 0.2 秒没有新动作时，控制进程报
`policy/command_timeout` 并进入 SAFETY，记录在 control 日志目录的 `events.log`。首次使用先用 `--replay` 回放一段
录制，确认没有超时再接头显。

## 操作

1. 在网页接管控制权，依次进入 DAMP、HOME、ZERO、RL，切到“SONIC 运控”。
2. 在“交互动作”中选择“遥操”，点“播放”。终端界面按 `A` 打开同一个列表。
3. 在 60 秒内连接头显、站直并保持半秒，机器人开始跟随。操作员此时的朝向对应机器人此时的朝向。
4. 结束时，操作员同时按下两个手柄的 A、B、X、Y，机器人立即停止跟随，回到待命。
   网页上点“播放”旁的取消按钮、终端界面按 `C`，效果相同。

“遥操”只在 SONIC 运控中出现。它启动的就是“动作规划器”中的“PICO 全身遥操”，从那里启动和停止效果相同。
跟随期间不能播放其他动作。

四个键按一下即生效，松开后机器人不会自动恢复跟随。要继续时先松开按键，再播放“遥操”并站直；
四个键仍按着就启动，遥操会立即再次结束。手柄丢失追踪时四键仍然有效。头显断线或应用不在前台时按键传不到，
这时按下文的中断处理。四键只结束遥操，机器人继续由 SONIC 运控站立，不能代替急停。

跟随期间，持有控制权的网页或终端要保持连接。关闭网页、切到其他标签页、断开连接或拔掉手柄都会释放控制权，
机器人随即停止跟随，回到待命。

开始跟随前，`pico_runtime` 每 2 秒输出一次大腿竖直程度和盆骨高度，以及各自的要求值。
一直不能开始时，先对照这两项。盆骨高度偏低通常说明头显的全身标定不准，需要重新标定。
提示“身体数据停止更新”时，头显还在发送数据，但身体姿态不再变化，需要检查 Motion Tracker 并重新标定。

身体数据短暂中断时，机器人沿用最后一个姿态窗口。中断持续下去，规划器退出，机器人回到待命，
重新播放“遥操”并站直后才会继续跟随：

- 头显应用切到后台、头显丢失追踪、应用上报手柄丢失追踪、直连断开或头显与 PC Service 断开、`pico_runtime` 退出：约 0.1 秒后退出。
- 收不到新的数据（例如网络中断），或身体姿态不再变化：约 0.2 秒后退出。

## 配置

以下各项都在 `config/g1.yaml`：

| 配置项 | 默认值 | 作用 |
| --- | --- | --- |
| `motion_planners.pico_teleop.first_chunk_timeout` | 60 | 启动后等待操作员站直的时间，单位秒 |
| `motion_planners.pico_teleop.hold_timeout` | 0.1 | 姿态窗口过期后继续沿用的时间，单位秒。调大可以容忍更长的断流，机器人也会更晚停下 |
| `pico_runtime.stride_gain.back`、`side` | 0.3、0.5 | 后退和侧移时把步幅放大 30% 和 50%，范围 0 到 1，0 为原样跟随 |
| `pico_runtime.sdk_library` | 无 | 客户端库路径，`--sdk` 优先 |
| `pico_runtime.device` | 无 | 头显序列号，服务上连着多台头显时必须指定，`--device` 优先 |

`g1.yaml` 的 `brain_runtime` 属于移动操作的 `vla_runtime`。`run_pico_g1.sh` 每次启动时在
`~/.local/state/humanoid-operator/g1/` 生成一份指向 PICO 的副本，无需手动切换。`G1_CONFIG` 指定的
每份配置各有自己的副本。

## 录制与回放

```bash
output/staging/bin/run_pico_g1.sh --trace recording.jsonl     # 遥操的同时录制
output/staging/bin/run_pico_g1.sh --replay recording.jsonl    # 用录制代替头显
```

录制包含操作员的身体姿态，请按个人数据保管。`--trace` 不覆盖已有文件，只在跟随期间记录，一个文件可以包含多次遥操。

回放只向仿真发布。每次启动“遥操”播放其中一次，中途取消后再启动会重播这一次。最后一次播完后进程退出，
机器人随后回到待命。

## 验证

```bash
python3 -B application/native/humanoid_unitree_g1/tests/policies/test_runtime.py --initial sonic --no-lock-memory \
  --pico-replay recording.jsonl --policies idle action:pico_teleop wait:20 cancel idle
```

在 PC 上先按[上文](#在一台-pc-上运行)设置 `G1_CONFIG`。测试启动完整仿真，检查机器人在跟随期间和停止后没有摔倒。
`cancel` 要排在录制播完之前。参数说明见[策略测试](../tests/policies/README.md)。
