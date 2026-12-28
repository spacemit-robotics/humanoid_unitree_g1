# G1 语音动作

用语音和 G1 对话，并在授权后点播挥手、握手、鼓掌等动作。编译 G1 不会自动启用这项功能。

基本用法：

1. 用 `--listen` 启动。此时只能对话，操作员照常遥控。
2. 让 G1 在支持语音的 RL 策略下站稳，释放遥控权。
3. 在网页、Android 操作台或本机授权语音动作。
4. 说唤醒词，再说口令。需要停下时直接人工接管，或撤销语音授权。

语音只能点播[动作表](body.json)里的动作，不能上电、选择策略、控制行走速度、导航、操作物体或播放任意文件。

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
- “慢走”和“走路”会实际移动，分别点播 `slow_walk` 和 `sm_walk`。请留出足够空间。点播前须停止步态规划器。不支持“走两米”“左转九十度”“去门口”这类口令。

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

语音程序在导航板、HMI 在运控板时，在导航板的私有连接文件中只写两项：导航板可访问的 `endpoint`，以及运控板 HMI 的 `voice_token`。不要复制整份连接文件。

运控板 HMI 须使用配对模式。纯终端模式只监听本机，不能用于双板部署。凭据在 HMI 重启后是否变化，取决于运控板的 `humanoid_common` 版本。启动 HMI 后，查看运控板上有没有 `~/.local/state/humanoid-operator/g1/credential.voice`。自定义了 `operator_service.credential_file` 时，查看该路径加 `.voice` 的文件。

- **有这个文件**：重启 HMI 后凭据不变，同步一次即可。从没有该文件的旧版本升级后，或者删除、更换该文件后，需要重新同步。
- **没有这个文件**：HMI 版本较旧，每次启动都会生成新凭据。每次重启 HMI 后，先更新导航板的 `voice_token`，再让语音服务重新连接。建议升级 `humanoid_common`。

## 现场配置与用户服务

在稳定的安装目录、运行 HMI 的普通用户下执行。准备设备版 `voicekitd` 和可长期使用的 Python 环境。下面的工具不启动服务，也不申请运动权限。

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
| `secrets.env` | 可选的用户服务密钥文件，权限 0600。检查配置的终端也要设置对应环境变量。 |

### 导航板识别和可选慢脑

安装设备版 VoiceKit 和 SDK 的 `spacemit-asr-qwen3`，两个可执行文件放在同一目录。编译 G1 目标时会一并编译 ASR 包。导航板的 `llama.cpp-tools-spacemit` 须支持 GGUF 混合精度，请使用 `0.2.5+20261202` 或 `0.2.6+20261215`，详见 [ASR 说明](https://github.com/spacemit-com/model-zoo-asr/blob/main/README.md)。模型约占 680 MiB，下载时还需要预留解包空间。识别服务只监听 `127.0.0.1:8063`，默认使用 Linux CPU 12、13。服务不可用时不会自动改用其他模型。

仅需快脑时跳过以下慢脑配置。需要云端对话时，在站点执行 `python g1_site.py init --deepseek`，也可与 `--qwen3` 一起使用。工具将 [DeepSeek 模板](deepseek.toml) 追加到草稿，不覆盖其他慢脑。模型为 `deepseek-flash`，上下文 32768，关闭视觉和思考。语音在导航板转写，快脑能匹配的口令在本机处理。只有交给慢脑的文字，以及相关的对话历史和工具信息，会发送到 DeepSeek。

在站点目录中单独创建当前用户拥有的 `secrets.env`（普通文件，权限 0600），格式为一行 `LLM_API_KEY=实际密钥`。使用私密配置工具填写，不把密钥写进命令行、模型模板或发布目录。配置检查只确认密钥存在，不调用云端。运行时启动器只向 Planner 子进程传递模型密钥。

```bash
python g1_site.py prepare
python g1_site.py check
```

`prepare` 会按需联网准备应答音、判断模型、VoiceKit 音频模型和本地 Qwen3-ASR 权重。后者由 SDK 启动器校验，`check` 不下载。已有资源时可直接运行 `check`。两步均可用 `--voicekitd` 指定设备版可执行文件。配置检查不测试麦克风、扬声器或远程推理。

实机使用前，先确认硬件急停或遥控停止有效，再用 `--stop-source estop` 或 `--stop-source remote` 声明所用的方式，工具本身不检查急停。`g1_site.py install` 加上此参数会校验并生成 `g1-agent-voice.service` 和 `g1-agent.service`，原子切换 `current` 配置。用 `rollback` 和相同停止通道可切回 `previous`，只回退配置。工具不会启用、停止或重启用户服务。用户服务固定使用 `--real --listen`，需按本机环境管理用户会话和服务，可用管理页面授权。仅在本机具有人工控制凭据时，才可用同账号的 `g1_agent.py --real --unlock` 授权。

当 `audio.asr.model` 为 `qwen3-asr` 且省略 `endpoint` 或使用默认地址 `http://127.0.0.1:8063/v1/chat/completions` 时，安装器生成本机 `g1-agent-asr.service` 和发布目录内的 `qwen3-asr.json`。站点的 `g1-qwen3-asr.conf` 链接到 `current` 下的同名文件。改用远端地址或其他模型时，该文件不再声明本机 ASR 依赖，也不覆盖代理设置。回退到缺少这些文件的旧版本时，安装器从旧配置生成兼容副本，保留原发布目录。

首次在默认站点使用本机识别时，按下节处理可选 USB 保护，并建立以下链接。已有同名手工服务或 `70-qwen3-asr.conf` 时先核对内容和配置路径，避免同时启两份服务。保留指向站点的链接，不要复制文件或链接到固定的 `release-*` 目录。

```bash
site="$HOME/.config/g1-agent"
systemctl --user link "$site/g1-agent.service" "$site/g1-agent-voice.service" "$site/g1-agent-asr.service"
mkdir -p ~/.config/systemd/user/g1-agent-voice.service.d
ln -s "$site/g1-qwen3-asr.conf" ~/.config/systemd/user/g1-agent-voice.service.d/70-qwen3-asr.conf
```

每次 `install` 或 `rollback` 后都要重新加载依赖。确认实机掉电、无人持权且无动作后，执行以下命令。

```bash
systemctl --user daemon-reload
systemctl --user restart g1-agent.service
systemctl --user status g1-agent-voice.service g1-agent.service
```

使用本机识别时，再检查 `systemctl --user status g1-agent-asr.service` 和手机管理界面。切回远端或其他模型时，本机 ASR 单元可以保留，正常情况下不再运行。已在板上手工安装的独立服务需另外核对，安装器不覆盖用户服务目录。

### 在手机查看识别过程

在网页或 Android 操作台的「状态与动作」页展开「语音记录」，可以看到最近的收音、识别、意图、回复和动作进度，查看方法见[手机遥控](../../docs/phone_teleop.md)。只显示唤醒后的对话，待机时听到的谈话不会上传。「回复」是机器人准备说的话，动作是否执行以「动作」一栏为准。`humanoid_common` 须与 G1 使用同一版本。

控制权的切换也在这个页面操作：

- 点“撤销语音并接管”后，控制权立即交给操作员，正在播放的动作随后平滑收回。收回期间可以随时点阻尼或掉电，其他运动指令等“正在收稳”消失后再发。人工释放后要重新授权。
- 导航占用控制权时可以对话，不能点播动作。要切回语音，先停止导航并释放控制权，进入支持的策略后再授权。

**上机检查**　首次部署或更换环境后，先在保护下检查独立停止、断连、误唤醒、语音确认与取消，以及语音、导航与人工接管之间的切换，再开放动作。

### 导航板 USB 音频重连

USB 声卡松动或重新插拔后，VoiceKit 需要重新打开录放音设备。启用下面的保护后会自动完成。

先用 `ls -l /dev/snd/by-id/` 找到声卡的设备名和它指向的 `controlC<卡号>`，并在 `voicekit.json` 中选好输入输出设备和通道。安装时把设备名和卡号传给 `--usb-audio`。下面以 SPV 声卡、卡号 0、使用遥控停止为例：

```bash
python g1_site.py install --stop-source remote --usb-audio usb-Space_touch_Team._SPV_Composite_Device_00000000000000-03 0
mkdir -p ~/.config/systemd/user/g1-agent-voice.service.d
ln -s ~/.config/g1-agent/g1-usb-audio.conf ~/.config/systemd/user/g1-agent-voice.service.d/60-usb-audio.conf
systemctl --user daemon-reload
systemctl --user restart g1-agent-voice.service
```

链接只需建立一次。声卡断开后，语音服务会退出并每 5 秒重试，直到同一声卡以相同卡号恢复，不会切到其他声卡。没有恢复时，用 `journalctl --user -u g1-agent-voice.service` 查看原因，常见原因是重新插拔后卡号变了。要关闭保护，删除上述链接，再重新加载并重启语音服务。

## 离线测试

安装上述 wheel 后，在源码的本目录执行。测试使用模拟 HMI，不连接机器人，覆盖口令匹配、配置检查和本体接口。

```bash
python -m unittest discover -s tests -v
```
