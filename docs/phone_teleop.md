# G1 手机遥控

默认只监听 `127.0.0.1`。手机与机器人处于同一局域网时，在 SDK 根目录启动：

```bash
source build/envsetup.sh
run_g1.sh --real --listen ROBOT_LAN_IP --public-url http://ROBOT_LAN_IP:8766
```

将两处 `ROBOT_LAN_IP` 替换为机器人实际局域网地址。扫码访问启动时输出的配对入口，
接管控制权后再操作；不要把这个服务映射到公网。
仿真也支持同一入口：本机执行 `run_g1.sh --sim` 后打开 `http://127.0.0.1:8766/`；
手机接入仿真时使用 `--sim --listen PC_LAN_IP --public-url http://PC_LAN_IP:8766`。
若使用开机服务，安装时也传入同样的 `--listen` 和 `--public-url`，例如：

```bash
sudo python3 output/staging/bin/install_g1_service.py --sdk-root "$PWD" --user "$USER" --listen ROBOT_LAN_IP --public-url http://ROBOT_LAN_IP:8766
```

安装器只启用下次开机自启动，不立即启动硬件；服务已运行时不要另开一套启动进程。

### Android 热点直连

手机连上 G1 专用热点后打开 App 即可直连，控制权仍需手动接管。运控板需预先配置
唯一名为 `SpacemiT-G1-AP` 的 NetworkManager 连接（Wi-Fi AP 模式，密钥管理为
`wpa-psk` 或 `sae`）。这是 `nmcli connection show` 中的连接名，手机看到的 Wi-Fi 名称可以不同。
请仅向可信操作员提供热点密码，能连入热点的设备均可发起会话。

启动或重装服务时将上文的 `ROBOT_LAN_IP` 换成运控板热点网关地址。
实机启动时会从本机查找该连接，无需把设备 UUID 写入 YAML 或服务文件。
更换热点配置后重启服务即可重新识别。名称重复、配置不匹配或查询失败时用扫码配对。
仿真保持扫码流程。仅配置连接名不会创建热点，也不会开启对外监听。

### 遥控操作

Web 与 Android App 共用 `humanoid_common` 的方向按键网页。接管并进入 RL 后，
按住前后、横移或转向键发送速度，支持双指同时操作。切换模式时自动填入该模式的
速度预设，也可手动调整；两档模式默认慢速，LocoMode 为单档、不显示快慢档按钮。
正常停车松开按键即可。页面没有独立的“停止移动”按钮，
控制权释放、故障确认和状态切换入口保留。
切后台、失联、故障和状态切换会撤销旧输入，沿用配置的速度平滑。
网络恢复后网页会自动重连，不用重新扫码；重连不会自动接管或恢复旧速度。

在当前运控的「交互动作」列表选择动作，点「预览」可静音循环观看小窗样片。
关闭预览后仍需单独点击播放才会执行。[预览视频](action_previews.md) 随 G1 代码提供，
实机和 PC 仿真均可直接使用。没有样片的动作仍可正常操作。

仿真和实机实际进入 Hiking 后，网页自动播放并排的彩色和深度视频。离开策略、切后台或故障时停止，
没有新帧时清掉旧画面并重连。左右画面各 320×180，编码目标为 30 FPS，深度显示上限 2.5 m。
视频不传入控制 WebSocket；手机仍只连接运控板热点。

- PC 仿真：安装带 `libx264` 的 FFmpeg，以及系统 Python 的
  NumPy、OpenCV、PyZMQ。按原方式启动 `run_g1.sh --sim`，图源是 MuJoCo 的 `rgbd_camera`。
- 实机：导航板启用 `g1-camera-preview.service`，以 K3 FFmpeg 的 `h264_stcodec` 编码；
  运控板通过网线拉取导航板 RTSP，向手机发送 WebRTC。
- 网页地址和配对方式不变。视频优先走 UDP 8189；浏览器限制 UDP 时可走 TCP 8189。
  两种方式都直连运控板（仿真时直连 PC）。构建 G1 默认按目标架构获取 MediaMTX 1.15.5，
  校验后安装到 `output/staging/bin/`。缓存位于 `~/.cache/thirdparty/mediamtx/`，
  可用 `SROBOTIS_THIRDPARTY_CACHE` 指定缓存根目录。无缓存且下载失败时仅跳过网关；
  网络恢复后重新构建 G1 即可。运行时也支持 PATH 中已有的 `mediamtx`。
  协商端口 8889 只监听本机。网关未启动时检查本轮启动目录下的 `camera.log`。

启用 G1 的 `managed_motion` 后，控制权栏同时显示当前操作者、[Robot Agent](../integrations/omni_agent/README.md) 和导航速度桥状态。

在手机浏览器或 Android App 的「状态与动作」页展开「语音记录」。登录管理界面且语音会话在线时可见，掉电也可查看，无需接管或授权运动。记录按最新在上显示，保留最近 30 秒、最多 12 条。移动控制页隐藏记录，避免影响摇杆操作。

- 先看「收音」和「识别」。Qwen3-ASR 说完一句后返回整句。去掉唤醒词前后的文本不同时，再看「原文」。
- 再看「意图」和「回复」。例如识别成“握手”且显示“快脑 · 握手”，但回复身体未准备好，说明口令已匹配，仍需检查运控状态和语音授权。
- 「动作」来自本体执行过程。已受理、切换策略、播放中、已结束或取消分别显示。识别和回复都不能证明动作已完成。

- 语音仅对话时，人工或导航可以持权。要交给语音，先停止导航、停用步态规划器，在 LocoMode、MJLab、BFM-Zero、SONIC 或 SuperMimic 下站稳，释放控制权后点击“授权语音动作”。
- 语音优先使用当前策略，只有动作需要时才切换。例如，在常规运控下说“挥手”，机器人会切到 SONIC，挥手结束并站稳后留在 SONIC，释放本次控制权并保留语音授权。中途接管会撤销授权并中止后续步骤，请在操作台确认当前策略。
- 点击“撤销语音并接管”或“暂停导航速度并接管”可立即收回自动控制权。正在播放的动作会平滑收回，行走会减速。等“正在收稳”或“正在减速”消失后再发新指令。RL Gym 在零速下可能仍会原地踏步。等待期间仍保留阻尼和掉电入口。
- 接管后释放不会自动重新授权。需要恢复导航时先取消旧目标、停止旧速度发布，释放人工控制权后点“允许导航”，再发送新任务。暂停速度桥不会取消 Nav2 目标。

先从模式列表选择“舞蹈运控”，机器人保持站立；再从动作列表点击具体舞蹈。
动作结束或取消后仍停留在舞蹈运控、等待下次触发。SONIC 运控从动作列表触发
平稳站立、慢走、行走转身、玛卡莲娜舞。慢走包含起步、向前四步与停稳，进入模式时保持站立，
SONIC 运控的规划器面板列出“SONIC 规划行走”：点“启动”后显示加载、预热进度，进入运行后
方向键或双摇杆的速度交给规划器，面板显示单次规划耗时和每秒规划次数；点“停止”后收步
回到待命。规划器运行期间动作列表不可用。ProtoMotions 暂不显示。
舞蹈运控只在仿真后端列出，实机的模式列表中没有该项。
SuperMimic 运控进入后保持待命，从动作列表触发走路、鼓掌、指向、闪身步或浪子踢球。
点击取消后收回待命，界面显示退出阶段，完成后可触发下一动作。
[BFM-Zero](bfm_zero_sim.md) 默认自然站立，定时动作结束后自动返回，保持类动作需点“停止”。
SONIC、SuperMimic 和 BFM-Zero 均可从规划器面板启动[通用步态摇杆](gamepad.md#通用步态摇杆)。
返回时长见 [运控与动作](../resources/motion_modes/README.md)；取消不会立即失能电机。

各模式速度位于 [g1.yaml](../config/g1.yaml) 的策略 `command.limits` 与
`command.teleop`；规划器的速度位于 `motion_planners.<名字>.command` 下的同名字段。
未配置预设时使用 `operator_service.teleop`。
手柄满幅、网页默认按键及双摇杆满幅对应以下指令速度：

| 运控模式 | 慢速前进 | 快速前进 | 倒退 | 横移 | 转向 |
| --- | --- | --- | --- | --- | --- |
| 常规运控（LocoMode） | 单档 0.7 m/s | — | 0.4 m/s | 0.4 m/s | 1.57 rad/s |
| 常规运控（RL Gym） | 0.6 m/s | 0.8 m/s | 0.6 m/s | 0.5 m/s | 1.57 rad/s |
| 常规运控（MJLab） | 0.6 m/s | 1.0 m/s | 0.5 m/s | 0.5 m/s | 1.0 rad/s |
| SONIC 规划行走 | 0.6 m/s | 0.8 m/s | 0.3 m/s | 0.3 m/s | 0.5 rad/s |

常规运控的配置依据为 [LocoMode cmd_range](https://github.com/ccrpRepo/RoboMimic_Deploy/blob/master/policy/loco_mode/config/LocoMode.yaml)、
[RL Gym max_cmd](https://github.com/unitreerobotics/unitree_rl_gym/blob/main/deploy/deploy_real/configs/g1.yaml) 和
[MJLab 模型配套部署配置](https://github.com/unitreerobotics/unitree_rl_mjlab/blob/1425b15f73bd4095f0df53709d7c389c3eb9e790/deploy/robots/g1/config/policy/velocity/v0/params/deploy.yaml)。
表中支持快档的模式只增加前进速度。RL Gym 两档倒退均采用慢档前进的 0.6 m/s。
表中数值是下发指令，不是实测极限速度。

平滑参数保持在 `operator_service.teleop`：

| 参数 | 前进 | 倒退 | 横移 | 转向 |
| --- | --- | --- | --- | --- |
| 服务端加速度（启用时） | 1.0 m/s² | 1.0 m/s² | 1.0 m/s² | 2.0 rad/s² |
| 服务端减速度（启用时） | 2.5 m/s² | 2.5 m/s² | 0.5 m/s² | 2.5 rad/s² |

通用步态摇杆慢档和快档的前进上限分别是 0.6 和 1.2 m/s，倒退上限为 0.6 和 0.65 m/s，
横移上限为 0.35 和 0.55 m/s，转向上限为 0.7 和 1.4 rad/s。
三套常规运控、运行中的 SONIC 规划行走和通用步态摇杆接收速度。
舞蹈、SuperMimic、SONIC 和 BFM-Zero 待命及动作播放时限速为零，方向键禁用。
`stand` 对应 LocoMode 站走模型，不是仅站立模式。
各策略限幅同样覆盖手柄、横屏双摇杆和 TUI，客户端不增加额外滤波。

三套常规运控、SONIC 规划行走和通用步态摇杆均使用表中的加减速度。

横屏模式提供双摇杆：左摇杆负责前后和横移，右摇杆负责转向。
发送周期为 50 ms，不等待速度回执才发送下一条指令。
界面“实际采用”显示 control 返回的指令，
不表示机器人测得的行走速度。
