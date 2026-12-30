# G1 语音动作与地点导航

对 G1 说“挥挥手”，它会做动作；说“去会议室”，它会走过去。

## 开始使用

第一次在导航板上做这三步：

1. 把 SDK 放在 `~/spacemit_robot`（导航的启动脚本只认这个位置），从 SDK 根目录编译：

   ```bash
   source build/envsetup.sh
   lunch k3-com260-kit-humanoid-unitree-g1
   m
   ```

   编译完，这个终端就能直接用 `g1-agent`。新开的终端要先在 SDK 根目录执行 `source build/envsetup.sh`；第 3 步的 `setup` 默认会建一个快捷链接，重新登录后就不用再 source。

2. 只用语音动作时跳过这一步。导航需要的环境和地图，按导航文档 `application/ros2/humanoid/slam_nav2_g1.md` 准备：

   - 安装 ROS 2、FAST-LIO、相机驱动，以及 `ros-humble-imu-complementary-filter`。相机服务的安装见同目录的 `scripts/g1/README.md`。
   - 编译导航包，它不在上面的编译目标里：`(cd application/ros2/humanoid && mm --with-deps)`。
   - 建一张地图。建图启动时会清空目标文件，默认是 `~/.ros/g1_rgbd_map.db`，所以每张图都用 `database_path` 指定新文件：

     ```bash
     ros2 launch humanoid g1_rgbd_slam.launch.py database_path:=$HOME/maps/office.db
     ```

3. 启动运控板的 G1 服务，回到导航板执行：

   ```bash
   g1-agent setup
   ```

   第一次会依次问运控板、大模型和地图，然后停在下面这一页。核对后选“保存并启动”，它会下载语音模型（约 1.3 GB）并启动语音服务：

   ```
   G1 语音和导航配置
   ↑↓ 选择   回车修改   q 退出

     运控板          ✓ 运控板的 IP，已连接
     大模型          ✓ deepseek-flash（api.deepseek.com）
     导航环境        ✓ 已装好
     导航地图        ✓ office.db
     声卡            ✓ 已识别
     开机自动运行      是
     新终端直接能用    是

   ❯ 保存并启动
     退出，不保存
   ```

   - 以后再执行 `g1-agent setup` 会直接打开这一页，已有的配置都保持原样，只改想改的那一项。按 Esc 返回上一层，改动保存前都可以反悔。
   - 选“保存并启动”才会生效，中途退出等于没改过。启动失败会回到这一页并说明原因，改好再保存。
   - 更新代码并重新编译后，也要打开它再保存一次。

   | 设置 | 说明 |
   | --- | --- |
   | 运控板 | 列出已经连着、正在运行 G1 服务的板子。附近有别的机器人时，在运控板上执行 `hostname -I` 核对。登录密码只用一次，没改过就是出厂的 `bianbu`；配好了 SSH 公钥就不用输 |
   | 大模型 | 负责对话，也负责听懂“去会议室”。可以选 DeepSeek（填 API Key）、其他兼容 OpenAI 接口的服务（填地址、模型名、API Key，须支持流式工具调用），或者不用。不用时只听固定口令，如“挥挥手”“停下”，不能对话和导航。填完会当场试一次 |
   | 导航环境 | 只检查，列出还缺什么、怎么装 |
   | 导航地图 | 列出找到的地图，也可以输入路径。换地图时会问已标的地点还能不能用 |
   | 声卡 | 只检查，自动识别 USB 声卡 |

   识别固定口令的快脑、语音识别和语音合成都在本机运行，不用选择，也不用另外安装。

导航的环境没装齐也能先用语音动作。`setup` 和 `nav` 命令会列出还缺什么、怎么装，装好后再执行一次 `setup`。

以后每次使用：

```bash
g1-agent nav up      # 启动导航和语音，机器人不会走
g1-agent nav arm     # 人站到机器人旁边、放开遥控后授权。之后说“小进小进”，再说“去会议室”
g1-agent nav down    # 用完关掉，回到语音动作
```

第一次还没有地点，`nav up` 会提示先[标地点](#地点)。喊了不走就执行 `g1-agent nav status`，它会说明原因和下一步。遥控端接管一次，授权就作废，放开后要再执行一次 `nav arm`。

| 命令 | 作用 |
| --- | --- |
| `g1-agent setup` | 首次配置和以后修改配置 |
| `g1-agent nav up` / `arm` / `status` / `down` / `disarm` | 语音导航。`disarm` 撤回授权，正在走会停住，仍可对话 |
| `g1-agent place add` / `rm` / `list` | 管理地点 |
| `g1-agent stop` | 停止动作和导航并锁存，会话随之退出 |
| `g1-agent status` | 检查配置、服务、密钥和当前会话 |
| `g1-agent unlock` / `disarm` | 授权或撤回语音动作（没开导航时） |
| `g1-agent secret` | 更换大模型密钥 |
| `g1-agent site …` | [手动配置](#现场配置与用户服务)，参数与 `g1_site.py` 相同 |

只有 `nav arm` 和 `unlock` 会授权运动。

## 语音动作

用语音和 G1 对话，并在授权后点播挥手、握手、鼓掌等动作。编译 G1 不会自动启用这项功能。

基本用法：

1. 用 `--listen` 启动。此时只能对话，操作员照常遥控。
2. 让 G1 在支持语音的 RL 策略下站稳，释放遥控权。
3. 在网页、Android 操作台或本机授权语音动作。
4. 说唤醒词，再说口令。需要停下时直接人工接管，或撤销语音授权。

语音动作会话只能点播[动作表](body.json)里的动作，不能上电、选择策略、控制行走速度、操作物体或播放任意文件。去指定地点要用[地点导航](#地点导航)。

组件关系如下：

```text
VoiceKit（唤醒、识别、播报）或文字终端
    → Omni Agent Core（规则、打断、确认，可选 Planner）
    → 本机 body/1 套接字
    → G1 启动器内的 g1_runtime
    → operator_service 的 WebSocket v1
    → 优先使用当前策略，按需切换，动作结束并收稳后释放控制权，保留执行策略
```

| 文件 | 作用 |
| --- | --- |
| [g1_agent.py](g1_agent.py) | 启动器，启动本体服务和 Omni Agent，也用于授权、查询和停止 |
| [robot.toml](robot.toml) | 唤醒词、口令、慢脑和应答 |
| [body.json](body.json) | 动作表，把语音能力对应到策略动作 |
| [g1_core.py](g1_core.py) | 加载 G1 口令，其余由 Omni Agent Core 处理 |
| [g1_site.py](g1_site.py) | 现场配置的初始化、检查、安装和回退 |
| [g1_ctl.py](g1_ctl.py)、[g1_setup.py](g1_setup.py) | `g1-agent` 命令和配置页 |
| [navigation.toml](navigation.toml) | 地点导航会话的口令、慢脑和应答 |

## 口令与策略

当前策略有这个动作时直接播放，没有时自动切换到支持它的策略。从 LocoMode 和 MJLab 点播时，依次尝试 SONIC、SuperMimic 和 BFM-Zero。RL Gym 不支持语音点播。

动作结束并站稳后，机器人留在执行动作的策略里，语音授权继续有效。例如，从常规运控说“挥手”会切到 SONIC，接着说“长鼓掌”会切到 SuperMimic，再说“挥手”就直接用 SuperMimic 的挥手动作。人工接管或取消后，不会补播，也不会切回原来的策略。

允许切换的策略和每个策略开放的动作，分别由 [g1.yaml](../../config/g1.yaml) 的 `voice_action_policies` 和 `voice_actions` 配置。

| 可直达动作 | 支持策略 |
| --- | --- |
| 律动一、握手、高举挥手、胸前挥手、飞吻、短鼓掌、挥手鼓掌飞吻 | SONIC、SuperMimic |
| 闪身步、浪子踢球、长鼓掌、指向、待命、走路 | SuperMimic |
| 平稳站立、慢走 | SONIC |
| 胸前抬手、右臂前伸、举臂、高抬双手 | BFM-Zero，保持 3 秒 |
| 叉腰站立、前倾站姿、侧倾俯身、错步屈膝、宽蹲后仰、错步护头 | BFM-Zero，保持 4 秒 |

- “挥手”默认高举。“鼓掌”“拍拍手”调用约 6 秒的短版，“长鼓掌”调用约 17 秒的普通版。“挥手鼓掌飞吻”点播一个组合片段。握手直接执行，请在双方准备好后下达口令。
- 直接点名“律动一”无需慢脑。泛指“跳个舞”时由慢脑追问舞名。律动二、律动三、律动四、扭扭舞、樱花胜利摇摆均支持 SONIC 和 SuperMimic，标记为 `elevated`。慢脑提议后，由 Core 请求确认，听到提示再说“确认”或“不要”。默认未开启慢脑，这五支舞蹈和舞名追问此时不可用。
- 玛卡莲娜舞、街舞、查尔斯顿 2、迪斯科摇摆、复古扭步、低姿前进和行走转身保持手动入口，语音不开放。未加入清单的动作默认不开放。
- “慢走”和“走路”会实际移动，分别点播 `slow_walk` 和 `sm_walk`。请留出足够空间。点播前须停止步态规划器。不支持“走两米”“左转九十度”这类口令。

## PC 仿真

从 SDK 根目录编译。请用 Python 3.11 或更新的虚拟环境，所有终端使用同一用户、虚拟环境和 `XDG_STATE_HOME`。先按 [G1 说明](../../README.md) 准备仿真依赖及动作资产，PC 上 SONIC 使用 FP32 解码器。

```bash
source build/envsetup.sh
(cd components/omni_agent && mm)
(cd application/native/humanoid_unitree_g1 && mm)
python -m pip install output/staging/share/omni-agent/wheels/spacemit_omni_agent-*.whl 'aiohttp>=3.9,<4'
run_g1.sh --sim --no-tui
```

在另一终端启动文字联调。按启动器打印的命令，在第三个终端打开 `omni_agent chat`。文字输入跳过唤醒和 ASR。接入 VoiceKit 时去掉 `--text`，用 `--voice-socket` 指向允许当前用户以 controller 身份访问的 `voice.sock`。

```bash
agent=output/staging/share/humanoid_unitree_g1/omni_agent/g1_agent.py
python "$agent" --sim --listen --text
```

用原遥控端进入 RL 并站稳，停用步态规划器，确认无故障并释放控制权。可在操作台点击“授权语音动作”，也可以在单独的操作终端按以下顺序联调。

```bash
agent=output/staging/share/humanoid_unitree_g1/omni_agent/g1_agent.py
python "$agent" --sim --status
python "$agent" --sim --unlock
```

输入“跟大家挥个手”，播放时用下列第一条命令撤权。第二条命令可重复查询。确认已收稳后再从原遥控端申请控制权。此时说“鼓掌”不应触发动作。

```bash
python "$agent" --sim --disarm
python "$agent" --sim --status
```

| 操作 | 行为 |
| --- | --- |
| `--listen` | 启动无运动权限的会话，丢弃遗留许可。可在人工遥控或掉电时启动，需操作服务在线。 |
| `--status` | `owner` 为 HMI 当前持有者，`state.owned` 为本体运动授权，`state.motion_ready` 表示可接受动作，`state.stopped` 表示已确认待命。 |
| `--unlock` | 运行中仅授权当前会话和策略。未启动时签发一次启动许可，下一次不带 `--listen` 启动时消耗。正常退出、崩溃和重启都不会补发。 |
| `--disarm` | 立即撤权并请求平滑收回，保留对话。返回的是当时的快照，收回可能仍在进行。 |
| `--stop` | 通过独立连接停止语音动作并锁存，等待回执。启动器退出，常驻服务若重启仍只有对话权限。 |

独立停止命令为 `python "$agent" --sim --stop`。它无需 ASR、Core 或 Planner 正常工作，仍依赖本体和 HMI 通信。若未确认收回或停止记录落盘失败，命令报错。检查现场后再授权。独立停止不替代硬件急停。

## 地点导航

`nav up` 依次启动导航栈、停掉语音动作会话、启动导航会话，已经在运行的部分不动。导航栈是手动启动的、又只起了一部分时，它不会再启动一份，会列出在运行的和缺的。`nav down` 反过来，并恢复语音动作会话。机器人正在动时，`nav down` 会拒绝执行。

开始前，在操作台让机器人进入行走策略（默认 `stand`）并站稳，释放控制权。如果导航已暂停，点“允许导航”。开机后机器人要在地图里认得出的位置，否则 `nav status` 会一直提示没有定位。

- 每次只能说一个目的地。说“停下”或“取消导航”，等机器人回答后再说下一句。
- 导航必须联网，由慢脑理解“去哪里”。叫停和挥手这类口令在本机处理，断网也有效。
- 手机的「语音记录」在导航时照常显示。手机上的“授权语音动作”在导航时不起作用。
- 授权收回的原因写在 `~/.local/state/g1-agent/nav/logs/session.log`，机器人也会按这个原因回答。

### 地点

先执行 `nav up`，把机器人带到目标点站稳，再执行：

```bash
g1-agent place add 会议室            # 把现在站的位置记成“会议室”
g1-agent place add 会议室 --replace  # 已有这个地名，改成现在的位置
g1-agent place list
g1-agent place rm 会议室
```

改完立即生效，不用重启，授权也不变。机器人正在走时不会更新，命令会报错，等它停下再执行一次 `nav up`。地点删光后就不能导航。地点存在 `~/.config/g1-agent/places.toml`，并绑定当前地图。换了地图，旧地点要删光重新标，在 `setup` 里换地图时会问你。

限速也在这个文件里，改完要重新执行 `nav down` 和 `nav up`：

```toml
policy = "stand"
limits = [0.6, 0.0, 1.0]  # 纵向、横向（米/秒）和转向（弧度/秒）的上限
# 以下可选，这里是默认值
min_angular_velocity = 0.3  # 转向低于此值时抬到此值，行走策略转不动更慢的速度
allow_reverse = false       # 不允许倒车
arrival_tolerance_m = 0.3   # 离目标多近算到达
dead_reckoning_m = 5.0      # 离上次认出位置走多远还没有再认出，就停下
max_pose_variance = 1.0     # 定位结果的方差上限，超过就不采信
velocity_ttl_s = 0.5        # 丢弃早于此时间的 Nav2 速度，0.1 到 2 秒
cancel_timeout_s = 2.0      # 取消后多久没停稳就锁存
```

### 导航时做动作

机器人停稳时可以直接说“挥挥手”，做完接着说“去会议室”。只开放原地的上肢动作：高举挥手、胸前挥手、握手、鼓掌、飞吻、挥手鼓掌飞吻。

| | 导航会话 | 语音动作会话 |
| --- | --- | --- |
| 授权 | `nav arm` 一次，走路和动作都管 | 遥控端“授权语音动作”或 `g1-agent unlock` |
| 做完动作 | 自动切回行走策略，可以接着走 | 停在该动作的策略 |

动作中途说“停下”，机器人停在动作的策略里，授权收回。要在遥控端切回行走策略，再执行 `nav arm`。走路时不能做动作，做动作时不能出发。

### nav.toml

`setup` 生成 `~/.config/g1-agent/nav.toml`。换地图时先执行 `nav down`，在 `setup` 里选好，再执行 `nav up`。手动改了地图、地点文件的路径或运控板的连接，也要重启会话，否则 `nav arm` 会拒绝授权。

```toml
database = "/home/bianbu/maps/office.db"  # 固定的 RTAB-Map 地图
domain = 73  # ROS_DOMAIN_ID
ros_setup = ["/opt/ros/humble/setup.bash", "/home/bianbu/spacemit_robot/output/staging/setup.bash"]
start = [
  ["/home/bianbu/spacemit_robot/application/ros2/humanoid/scripts/g1/start_odom.sh"],
  ["ros2", "launch", "humanoid", "g1_body_tf.launch.py", "connection_file:={connection}"],
  ["ros2", "launch", "humanoid", "g1_rgbd_slam.launch.py", "localization:=true", "database_path:={database}"],
  ["ros2", "launch", "humanoid", "g1_rgbd_nav2.launch.py"],
]
# 以下可选，这里是默认值
connection = "/home/bianbu/.config/g1-agent/connection.json"  # setup 从运控板取来的凭据
places = "/home/bianbu/.config/g1-agent/places.toml"
voice_socket = "/run/user/1000/g1-voicekit/voice.sock"
stop_source = "remote"  # 已验证的停止手段，remote 或 estop
wait = 90  # nav up 等待就绪的秒数
stop = []  # nav down 额外执行的命令
```

- 导航会话是 `/cmd_vel` 唯一的订阅者。不要启动 `g1_cmd_vel_bridge`，不要从 RViz 发目标，否则授权会收回。
- `connection` 里有 `navigation_token` 就能导航，有 `voice_token` 手机上才有语音记录，再有 `token` 才能在导航时做动作。`token` 是人工操作凭据，程序只用它给每个动作签发一次授权。这个文件的权限须为 0600。
- `nav up` 启动的程序使用 [fastdds.xml](fastdds.xml)：Wi-Fi 卡死时丢弃发往其他电脑的数据，不堵住板上的定位。启动脚本自己设置了 `FASTRTPS_DEFAULT_PROFILES_FILE` 时以脚本为准，那份配置也要在 UDPv4 传输里设置 `<non_blocking_send>true</non_blocking_send>`。
- 日志在 `~/.local/state/g1-agent/nav/logs/`。

### 到达和停止怎样判定

- 到达：Nav2 报告成功后交还控制权，等三路速度（目标、命令、反馈）归零 0.2 秒，再用交权后新采集的定位核实距离。不核实最终朝向。没有新定位时报告“不确定是否到达”。
- 停止：速度命令最长有效 150 毫秒，会话退出或断连后机器人自行停下。取消后没有确认停稳时锁存，须重新启动会话。
- 定位：有效期从采集时刻算起，过期就不再使用（里程计 0.5 秒、`map → odom` 1 秒、`/localization_pose` 2 秒）。里程计或 `map → odom` 中断超过 1 秒，或者里程计突然跳变，说明定位程序可能重启过：原来的位置作废，授权收回，重新认出位置后再执行 `nav arm`。

### 在仿真里联调 Nav2

按 [PC 仿真](#pc-仿真)启动机器人，在同一个 `ROS_DOMAIN_ID` 里启动 RTAB-Map 定位和 Nav2，再执行：

```bash
python g1_agent.py --sim --listen --navigation places.toml --text --planner "$MODEL_BASE_URL" "$MODEL_NAME"
python g1_agent.py --sim --arm-navigation  # 另一个终端
```

Ubuntu 22.04 的 ROS Humble 使用 Python 3.10，而 Omni Agent 需要 3.11。此时用 Humble 的 Python 启动，并追加 `--agent-python` 指向装好 Omni Agent 的解释器。前者需要 `pip install 'aiohttp>=3.9,<4' tomli 'async-timeout>=4'`。导航板 Bianbu 4 的 ROS Humble 使用系统自带的 Python 3.14，与 `g1-agent` 相同，不需要这一步。

## 快脑、慢脑和语音

快脑按固定口令匹配，响应快，不需要联网。慢脑是可选的大模型，用来处理闲聊和口令表以外的说法。

- 唤醒词是“小进小进”。动作播放中再次唤醒，或麦克风收音中断，都会取消当前动作。语音识别默认使用导航板本机的 Qwen3-ASR 0.6B。
- 没有匹配到口令且慢脑不可用时，机器人会提示重说。提示语在 `robot.toml` 的 `core.lines.planner_offline` 中修改。
- 语音授权期间由 VoiceKit 应答，`operator_audio` 不再播报控制权、策略名和动作名，只保留故障、掉电等安全提示。人工接管后恢复全部遥控提示。
- 口令须整句匹配，列在 [robot.toml](robot.toml) 的 `[core.fast.phrases]` 中，少数与通用语法冲突的说法放在 [g1_core.py](g1_core.py) 的 `ALIASES` 中。增加口令时改这两处，并用 G1 启动器启动才会生效。“待命”点播待命姿势，“退下”退出对话。
- `misheard` 用来纠正常见的整句听错。含义不明的识别结果不要绑定到动作。`beyond` 把否定、转述和混合请求交给慢脑，慢脑不可用时只播报固定应答。
- `[plugins.judge]` 可以接入意图判断模型，识别口令表以外的说法，默认关闭。通用模型可能把“不挥手”这类否定句误判成动作，`laya-multilingual-v1` 和 `laya-go2-pilot-q-v1` 只能在仿真中评估，不要用于实机。使用前先安装 Intent 和对应模型，SDK 的 Laya 插件需要 SpaceMIT EP。可判断的动作在 `[core.fast.judge_labels]` 中定义。
- 慢脑由 `[planner.model]` 或命令行 `--planner "$MODEL_BASE_URL" "$MODEL_NAME"` 二选一。模型需支持流式工具调用，按示例准备 32768 上下文。设置 `LLM_API_KEY`，启动器只把密钥传给 Planner 子进程。`[[planner.skills]]` 描述组合动作的顺序与中断处理。
- 听到“好的”只表示收到请求，不代表动作已完成。首次接通慢脑后，可以说“律动二”检查确认流程：先回答“不要”，应当不执行；再说一次并回答“确认”，才开始跳舞。
- 同一账号下的本地程序都能连接语音服务，不要在该账号下运行不可信的程序。

## 授权与停止

使用前在 G1 配置中启用 `operator_service.managed_motion`。启动器从 `${XDG_STATE_HOME:-$HOME/.local/state}/humanoid-operator/g1/connection.json` 读取 HMI 连接信息，也可以用 `--connection` 指定文件。仿真和实机分开保存。

**授权**　单机部署时可以在网页、Android 操作台或本机命令行授权，双板部署时在管理页面授权。出现下列情况时授权失效，需要重新授权：

- 有人接管控制权，即使随后又释放。
- 策略被手动切换。
- 机器人故障，或状态反馈中断。
- 语音服务重启或重新连接。
- 机器人未准备好，切换策略或播放动作的请求被拒绝。
- 动作取消后，机器人没有及时站稳。

**停止**　停止方式按紧急程度选择：

- 说“停下”或再次唤醒，取消当前动作。
- 在网页点“撤销语音并接管”，或执行 `--disarm`，收回授权，对话仍可继续。
- 执行 `--stop`，停止动作并锁定语音，启动器随后退出，命令见 [PC 仿真](#pc-仿真)。恢复前先检查机器人：
  - 手动启动的会话需要重新启动启动器，再授权。
  - `g1-agent.service` 约 5 秒后自动重启，重启后只能对话，需要重新授权才能执行动作。
- 发生危险时使用硬件急停。以上几种方式都依赖机器人程序和通信正常，不能替代急停。

取消只是请求控制器平滑收回动作，不会断电或进入阻尼，也不代表机器人已经站稳。靠近机器人或发送新的运动指令前，先确认已停稳：

- 在网页接管时，等“正在收稳”消失。
- 其他情况执行 `--status`，确认 `state.stopped` 为 `true`。
- `--stop` 会等待停稳确认，未确认时报错。

超时或没有收到确认时，按机器人仍在运动处理，必要时点阻尼、掉电或使用硬件急停。

普通动作最长 30 秒，舞蹈、闪身步和浪子踢球最长 60 秒，包含切换策略的时间，超时自动取消。动作完成的判断依据是关节和 IMU 反馈已经静止，不能保证手到达了指定位置。

### 双板部署的连接凭据

语音程序在导航板、HMI 在运控板时，`g1-agent setup` 把运控板的凭据取到 `~/.config/g1-agent/connection.json`，并把 `endpoint` 改成导航板可访问的地址。只用语音动作、不想在导航板保存人工凭据时，可以手写这个文件，只留 `endpoint` 和 `voice_token`。

运控板 HMI 须使用配对模式。纯终端模式只监听本机，不能用于双板部署。凭据在 HMI 重启后是否变化，取决于运控板的 `humanoid_common` 版本。启动 HMI 后，查看运控板上有没有 `~/.local/state/humanoid-operator/g1/credential.voice`。自定义了 `operator_service.credential_file` 时，查看该路径加 `.voice` 的文件。

- **有这个文件**：重启 HMI 后凭据不变，同步一次即可。从没有该文件的旧版本升级后，或者删除、更换该文件后，再执行一次 `g1-agent setup`。
- **没有这个文件**：HMI 版本较旧，每次启动都会生成新凭据。每次重启 HMI 后，都要再执行一次 `g1-agent setup`。建议升级 `humanoid_common`。

## 现场配置与用户服务

`g1-agent setup` 已经完成本节的全部步骤。只有调整音频、更换模型或回退配置时，才需要下面的工具。它们不申请运动权限。

```bash
cd output/staging/share/humanoid_unitree_g1/omni_agent
python g1_site.py init
```

默认现场目录是 `~/.config/g1-agent`。重复初始化会保留已有的 `draft/`。可用 `--site` 指定其他用户私有目录。

从旧版本升级已有站点时：

1. 一起更新 `humanoid_common`、G1 和 Omni Agent wheel。
2. 用新模板替换 `draft/robot.toml` 的 `[core.fast]` 及其子表，更新 `[[planner.skills]]`，删除 `draft/body.json` 中已不存在的动作键。音频设备、唤醒词和连接配置保持不变。
3. 要改用本机 Qwen3-ASR，运行 `python g1_site.py init --qwen3`，它会保留设备、通道和动作配置。
4. 检查草稿后重新安装。

草稿目录中的文件：

| 文件 | 用途 |
| --- | --- |
| `draft/voicekit.json` | 选择输入、输出设备和通道，校准增益。初值为单声道 16 kHz、xiaojin-v1、Silero、Qwen3-ASR、Matcha。唤醒应答音增益 −18 dB。 |
| `draft/robot.toml` | 现场唤醒词、快脑、慢脑和技能。唤醒词需匹配 VoiceKit 模型。 |
| `draft/body.json` | 仅能禁用动作，如 `{"disabled":{"rhythm_1":"空间不足"}}`。不能重映射动作或降低确认要求。 |
| `secrets.env` | 用户服务的大模型密钥，权限 0600，优先于同名的环境变量。`setup` 给每个服务单独存一个，换服务或回退配置时不会用错。 |
| `connection.json` | 运控板的连接凭据，权限 0600。没有这个文件时，服务使用本机 HMI 的默认连接文件。 |

### 导航板识别和可选慢脑

安装设备版 VoiceKit 和 SDK 的 `spacemit-asr-qwen3`，两个可执行文件放在同一目录。编译 G1 目标时会一并编译 ASR 包。导航板的 `llama.cpp-tools-spacemit` 须支持 GGUF 混合精度，请使用 `0.2.5+20261202` 或 `0.2.6+20261215`，详见 [ASR 说明](https://github.com/spacemit-com/model-zoo-asr/blob/main/README.md)。模型约占 680 MiB，下载时还需要预留解包空间。识别服务只监听 `127.0.0.1:8063`，默认使用 Linux CPU 12、13。服务不可用时不会自动改用其他模型。

一般在 `g1-agent setup` 里选大模型。手动配置时，在站点执行 `python g1_site.py init --deepseek`，也可与 `--qwen3` 一起使用。工具将 [DeepSeek 模板](deepseek.toml) 追加到草稿，不覆盖其他慢脑。模型为 `deepseek-flash`，上下文 32768，关闭视觉和思考。语音在导航板转写，快脑能匹配的口令在本机处理。只有交给慢脑的文字，以及相关的对话历史和工具信息，会发送到 DeepSeek。

在站点目录中单独创建当前用户拥有的 `secrets.env`（普通文件，权限 0600），格式为一行 `LLM_API_KEY=实际密钥`。使用私密配置工具填写，不把密钥写进命令行、模型模板或发布目录。配置检查只确认密钥存在，不调用云端。运行时启动器只向 Planner 子进程传递模型密钥。

```bash
python g1_site.py prepare
python g1_site.py check
```

`prepare` 会按需联网准备应答音、判断模型、VoiceKit 音频模型和本地 Qwen3-ASR 权重。后者由 SDK 启动器校验，`check` 不下载。已有资源时可直接运行 `check`。两步均可用 `--voicekitd` 指定设备版可执行文件。配置检查不测试麦克风、扬声器或远程推理。

实机使用前，先确认硬件急停或遥控停止有效，再用 `--stop-source estop` 或 `--stop-source remote` 声明所用的方式，工具本身不检查急停。`g1_site.py install` 加上此参数会校验并生成 `g1-agent-voice.service` 和 `g1-agent.service`，原子切换 `current` 配置。用 `rollback` 和相同停止通道可切回 `previous`，只回退配置。工具不会启用、停止或重启用户服务。用户服务固定使用 `--real --listen`，需按本机环境管理用户会话和服务，可用管理页面授权。仅在本机具有人工控制凭据时，才可用同账号的 `g1_agent.py --real --unlock` 授权。

当 `audio.asr.model` 为 `qwen3-asr` 且省略 `endpoint` 或使用默认地址 `http://127.0.0.1:8063/v1/chat/completions` 时，安装器生成本机 `g1-agent-asr.service` 和发布目录内的 `qwen3-asr.json`。站点的 `g1-qwen3-asr.conf` 链接到 `current` 下的同名文件。改用远端地址或其他模型时，该文件不再声明本机 ASR 依赖，也不覆盖代理设置。回退到缺少这些文件的旧版本时，安装器从旧配置生成兼容副本，保留原发布目录。

每次 `install` 或 `rollback` 后，确认实机掉电、无人持权且无动作，再执行：

```bash
python g1_site.py enable
```

它把站点里的服务定义链接到用户服务目录，重新加载并重启。遇到同名但内容不同的文件会停下，先核对再处理，避免同时启动两份服务。加 `--no-restart` 时只链接和加载。站点里已有旧的服务定义时，`install` 要加 `--refresh-units` 才会替换。

`g1-agent-voice.service` 和本机 ASR 不随 `g1-agent.service` 停止，切换到导航会话后继续使用。

使用本机识别时，再检查 `systemctl --user status g1-agent-asr.service` 和手机管理界面。切回远端或其他模型时，本机 ASR 单元可以保留，正常情况下不再运行。已在板上手工安装的独立服务需另外核对，安装器不覆盖用户服务目录。

### 在手机查看识别过程

在网页或 Android 操作台的「状态与动作」页展开「语音记录」，可以看到最近的收音、识别、意图、回复和动作进度，查看方法见[手机遥控](../../docs/phone_teleop.md)。只显示唤醒后的对话，待机时听到的谈话不会上传。「回复」是机器人准备说的话，动作是否执行以「动作」一栏为准。`humanoid_common` 须与 G1 使用同一版本。

控制权的切换也在这个页面操作：

- 点“撤销语音并接管”后，控制权立即交给操作员，正在播放的动作随后平滑收回。收回期间可以随时点阻尼或掉电，其他运动指令等“正在收稳”消失后再发。人工释放后要重新授权。
- 导航会话运行时，用 `nav arm` 授权，见[导航时做动作](#导航时做动作)。要用全部动作，先执行 `nav down`，再授权语音动作。

**上机检查**　首次部署或更换环境后，先在保护下检查独立停止、断连、误唤醒、语音确认与取消，以及语音、导航与人工接管之间的切换，再开放动作。

### 导航板 USB 音频重连

USB 声卡松动或重新插拔后，VoiceKit 需要重新打开录放音设备。`g1-agent setup` 找到 USB 声卡时会启用下面的保护。

先用 `ls -l /dev/snd/by-id/` 找到声卡的设备名和它指向的 `controlC<卡号>`，并在 `voicekit.json` 中选好输入输出设备和通道。安装时把设备名和卡号传给 `--usb-audio`。下面以 SPV 声卡、卡号 0、使用遥控停止为例：

```bash
python g1_site.py install --stop-source remote --usb-audio usb-Space_touch_Team._SPV_Composite_Device_00000000000000-03 0
python g1_site.py enable
```

声卡断开后，语音服务会退出并每 5 秒重试，直到同一声卡以相同卡号恢复，不会切到其他声卡。没有恢复时，用 `journalctl --user -u g1-agent-voice.service` 查看原因，常见原因是重新插拔后卡号变了。要关闭保护，删除 `~/.config/systemd/user/g1-agent-voice.service.d/60-usb-audio.conf`，再重新加载并重启语音服务。

## 离线测试

安装上述 wheel 后，在源码的本目录执行。测试使用模拟 HMI，不连接机器人，覆盖口令匹配、配置检查和本体接口。地点导航的 ROS 测试默认跳过，在没有机器人和其他节点的 ROS 2 环境中设置 `G1_NAV2_TESTS=1` 才会运行。

```bash
python -m unittest discover -s tests -v
```
