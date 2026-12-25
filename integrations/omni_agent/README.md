# G1 Omni Agent 集成

[按地名导航](#按地名导航)提供独立的本机接口。下方语音启动器只处理已授权的交互动作，不会启动导航服务或下发导航目标。

## 语音动作

推荐用 `--listen` 启动。操作员仍可遥控，语音端只对话。要执行动作，先让 G1 在支持语音的 RL 策略下站稳、释放遥控权，再在网页、Android 操作台或本机授权。编译 G1 不会自动启用服务。

```text
VoiceKit（唤醒、识别、播报）或文字终端
    → Omni Agent Core（规则、打断、确认，可选 Planner）
    → 本机 body/1 套接字
    → G1 启动器内的 g1_runtime
    → operator_service 的 WebSocket v1
    → 优先使用当前策略，按需切换，动作结束并收稳后释放控制权，保留执行策略
```

[启动器](g1_agent.py) 读取 [应用配置](robot.toml)，在用户私有目录下启动本体服务和独立的 Omni Agent 子进程。使用上游原版 wheel（已验证提交 `ef0ce17`）。[G1 Core 入口](g1_core.py) 通过 `core.build(fast=...)` 装配 G1 口令，原版 Core 负责仲裁、限权、确认和执行。
[动作表](body.json) 将能力名映射到策略动作键。[本体适配器](g1_runtime/body.py) 只接受空参数，并在派发时复核当前策略、HMI 目录与现场禁用清单。
语音没有上电、任意选择策略、速度、步态规划、导航、移动操作、解锁或任意文件播放入口。

## 口令与策略

[配置](../../config/g1.yaml) 的 `voice_action_policies` 指定允许切换的策略，`voice_actions` 限定该策略的语音动作键。先用当前策略的同名动作，再按配置顺序选取一个同组目标。LocoMode 和 MJLab 优先选择 SONIC，其次是 SuperMimic 和 BFM-Zero。RL Gym 未开放语音点播。切换完成后至少等待 0.5 秒并复核站稳。切换、播放和收稳期间共用同一次独占租约。动作正常结束并站稳后释放租约，保留执行策略。下次点播沿用语音授权。例如，从常规运控点播“挥手”会切到 SONIC，接着点播“长鼓掌”会切到 SuperMimic，再说“挥手”时直接使用 SuperMimic 的挥手动作。人工接管或取消后不补播、不主动切换。

如果目标配置了前置策略，适配器只在请求序号匹配、持有原租约且服务返回的 `automation.voice_prerequisite` 与实际策略一致时继续等待。前置策略不会获得语音点播权限。人工接管后，即使当前策略不支持点播，也会根据控制器回执、速度、关节和 IMU 反馈确认是否收稳。仍在踏步时不会报告已停止。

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
- “慢走”和“走路”会实际移动，分别点播 `slow_walk` 和 `sm_walk`。SONIC 的 `walk` 对应行走转身。请留出足够空间。定距移动、指定角度转向、地点导航和操作物体均未接入。步态规划器需空闲。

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

- 新建站点默认使用导航板本机 Qwen3-ASR 0.6B。唤醒词仍为“小进小进”，识别时另接受“小晋小晋”前缀。未匹配快脑且慢脑离线时，通过 `robot.toml` 的 `core.lines.planner_offline` 提示重说。保持误识别文本与实际意图分开，避免把含义不明的片段绑定到动作。
- 语音动作已授权时，由 VoiceKit 负责语音应答。配套的 `operator_audio` 不再重复播报临时接管、策略名和动作名。故障、掉电和安全状态提示保留。人工接管时恢复遥控提示。

- [robot.toml](robot.toml) 的 `[core.fast.phrases]` 配置 123 条整句口令（含停止）。另有 27 种说法与通用语法冲突，在 [g1_core.py](g1_core.py) 的 `ALIASES` 中按动作归组。例如“胸前挥手”与“挥手鼓掌飞吻”分别对应独立片段，“待命”点播待命姿势，“退下”退出对话。请使用 G1 启动器加载这些映射。
- `misheard` 修正语音识别的整句听错，`beyond` 把否定、转述和混合请求等交给慢脑。未开启判断服务或判断服务超时，快脑只对整句匹配的动作发起请求。慢脑离线时，交给慢脑的请求只播报固定应答。
- `[core.fast.judge_labels]` 定义判断服务可选的动作。默认不开判断模型。通用 Laya 在 PC 测试中曾把“不挥手”判断成挥手，提高置信度门槛也无法消除这类误判。`laya-multilingual-v1` 和 Go2 专用的 `laya-go2-pilot-q-v1` 仅允许仿真评估。要试用 `[plugins.judge]`，需先安装匹配的 Intent 和模型。SDK 的 Laya 插件默认需要 SpaceMIT EP，纯 CPU 构建不能直接运行此插件。
- 慢脑由 `[planner.model]` 或命令行 `--planner "$MODEL_BASE_URL" "$MODEL_NAME"` 二选一。模型需支持流式工具调用，按示例准备 32768 上下文。设置 `LLM_API_KEY`，启动器只把密钥传给 Planner 子进程。`[[planner.skills]]` 描述组合动作的顺序与中断处理。
- 按唤醒词“小进小进”唤醒。动作中再次唤醒或丢失收音时，Core 请求取消。接通慢脑后可用“律动二”先试“不要”，重新点名后再试“确认”。播报“好的”只表示收到请求。确认由 Core 执行，整个进程组和同账号下的本地客户端应可信。

## 动作交接

在 G1 配置中启用 `operator_service.managed_motion`。启动器从 `${XDG_STATE_HOME:-$HOME/.local/state}/humanoid-operator/g1/connection.json` 读取 HMI 连接信息，可用 `--connection` 指定文件。仿真和实机的会话目录分开。

双板部署时，只向导航板的私有连接文件写入导航板可达的 `endpoint` 和运控板 HMI 的 `voice_token`。不要复制整份连接文件。凭据能否跨重启复用取决于运控板实际运行的 HMI 版本和模式。

- **配对模式**下，运控板 HMI 包含 [humanoid_common#67](https://github.com/spacemit-robotics/humanoid_common/pull/67)（主线提交 `300b46e`）后，首次升级需同步一次新的 `voice_token`。只要运控板保留同一份 `.voice` 文件，普通重启就能复用凭据。手动轮换或重新生成后需再次同步。
- **未包含该改动的旧版 HMI** 每次启动都会生成新的语音凭据。每次重启 HMI 后，先更新导航板的 `voice_token`，再让语音客户端重连。
- **纯终端模式**仍使用临时凭据，HMI 只监听本机回环地址，不能用于双板直连。

重连后仅能对话，执行动作需要重新授权。双板部署时请在管理页面授权。单机部署时，本机命令经私有的 `operator.sock` 请求授权，启动器用单独的人工连接执行与网页相同的 `voice_grant`。大脑使用的 `body/1` 没有授权指令。人工持权、本次语音请求以外的策略改变、故障或反馈过期都会撤权，遥控释放后需重新授权。

- 大脑租约 2 秒。仅派发时申请 HMI 独占控制权，重新读取状态，确认仍持权且授权编号与本次请求一致，再复核当前策略、RL 状态、步态规划器、速度和反馈。每约 200 ms 续租，状态约每 50 ms 更新，单次请求限时 400 ms。
- `actions.list` 和 `action.get` 保留最近 32 条详情，包含正在执行的动作。更早的动作只在本次进程的 SQLite 临时索引中保留动作键、租约代次、能力名和终态。相同请求返回原终态，换参数或租约复用旧键会被拒绝。索引不可用时拒绝新动作。
- 普通动作上限 30 秒，舞蹈、闪身步和浪子踢球上限 60 秒，包含按需切换策略的时间。取消走现有 `cancel`，由控制器收回到 RL 待命。语音端不写速度、关节目标、阻尼或电源状态。收回限时 2.5 秒，Core 取消限时 3 秒。超时或回报不匹配时终止连接，不重发。HMI 负责处理失联后的控制权和动作。
- 若操作服务明确返回 `not_ready` 拒绝策略切换或播放请求，G1 撤回本次语音授权，等待交权和收稳回执。动作不会自动重试。检查机器人状态后可重新授权。通信超时仍按失联处理。
- 切换策略时取消，尚未安装的请求立即撤回。已安装的策略须确认实际策略和回执匹配、完成 0.5 秒融合并收稳，才允许下一动作。取消后不会补播或自动切回。收稳超时会撤权。
- 人工接管或独立停止时，等服务结束收回且交互动作已结束，再从新反馈帧累计 200 ms 静止时间。切换中被接管还需等实际策略稳定 0.5 秒。
- `request.completed` 只确认请求已处理。核对请求序号、动作和播放序号，收到 `interaction.FINISHED` 后重新累计反馈，再释放 HMI 并复查。29 个关节的最大绝对速度应不超过 0.5 rad/s，陀螺仪角速度模长不超过 0.2 rad/s，连续至少 200 ms。重复帧不计时，反馈超过 500 ms 失效，结束后最多等待 1.5 秒。这些是 PC 仿真的语音交接初值，未改运控保护参数。回执保留 `unverified`，关节和 IMU 数据无法证明手部到达指定位置。

## 现场配置与用户服务

在稳定的安装目录、运行 HMI 的普通用户下执行。准备设备版 `voicekitd` 和可长期使用的 Python 环境。下面的工具不启动服务，也不申请运动权限。

```bash
cd output/staging/share/humanoid_unitree_g1/omni_agent
python g1_site.py init
```

默认现场目录是 `~/.config/g1-agent`。重复初始化会保留已有的 `draft/`。需要迁移旧站点的识别模型时运行 `python g1_site.py init --qwen3`，保留设备、通道和已有动作配置，复查草稿后再安装。从旧版本升级时，使用匹配的 common、G1 和上游原版 Omni Agent wheel。用新模板替换现场 `draft/robot.toml` 的 `[core.fast]` 及其子表，更新 `[[planner.skills]]`，同步清理 `draft/body.json` 中已不存在的动作键。保留现场音频设备、唤醒词和连接配置，重新检查后安装。可用 `--site` 指定其他用户私有目录。

| 文件 | 用途 |
| --- | --- |
| `draft/voicekit.json` | 选择输入、输出设备和通道，校准增益。初值为单声道 16 kHz、xiaojin-v1、Silero、Qwen3-ASR、Matcha。唤醒应答音增益 −18 dB。 |
| `draft/robot.toml` | 现场唤醒词、快脑、慢脑和技能。唤醒词需匹配 VoiceKit 模型。 |
| `draft/body.json` | 仅能禁用动作，如 `{"disabled":{"rhythm_1":"空间不足"}}`。不能重映射动作或降低确认要求。 |
| `secrets.env` | 可选的用户服务密钥文件，权限 0600。检查配置的终端也要设置对应环境变量。 |

### 导航板识别和可选慢脑

安装设备版 VoiceKit 和 SDK 的 `spacemit-asr-qwen3`，两个可执行文件放在同一目录。G1 目标通过 VoiceKit 依赖引入 ASR 包。导航板需有支持 GGUF 混合精度的 `llama.cpp-tools-spacemit`（现场验证版本 `0.2.5+20261202`）。预留约 680 MiB 模型空间及下载解包空间。本地服务只监听 `127.0.0.1:8063`，默认使用 A100 逻辑核 4、5（Linux CPU 12、13）。服务不可用时不自动改用其他模型。远端识别端点或旧站点可自行管理服务。

仅需快脑时跳过以下慢脑配置。需要云端对话时，在站点执行 `python g1_site.py init --deepseek`，也可与 `--qwen3` 一起使用。工具将 [DeepSeek 模板](deepseek.toml) 追加到草稿，不覆盖其他慢脑。模型为 `deepseek-flash`，上下文 32768，关闭视觉和思考。语音在导航板转写，送给慢脑的文字、对话历史和工具上下文会发送到 DeepSeek。

在站点目录中单独创建当前用户拥有的 `secrets.env`（普通文件，权限 0600），格式为一行 `LLM_API_KEY=实际密钥`。使用私密配置工具填写，不把密钥写进命令行、模型模板或发布目录。配置检查只确认密钥存在，不调用云端。运行时启动器只向 Planner 子进程传递模型密钥。

```bash
python g1_site.py prepare
python g1_site.py check
```

`prepare` 会按需联网准备应答音、判断模型、VoiceKit 音频模型和本地 Qwen3-ASR 权重。后者由 SDK 启动器校验，`check` 不下载。已有资源时可直接运行 `check`。两步均可用 `--voicekitd` 指定设备版可执行文件。配置检查不测试麦克风、扬声器或远程推理。

实机使用前，须先独立验证现场停止通道。按已验证的类型指定 `--stop-source estop` 或 `--stop-source remote`，该参数只用于声明。`g1_site.py install` 加上此参数会校验并生成 `g1-agent-voice.service` 和 `g1-agent.service`，原子切换 `current` 配置。用 `rollback` 和相同停止通道可切回 `previous`，只回退配置。工具不会启用、停止或重启用户服务。用户服务固定使用 `--real --listen`，需按本机环境管理用户会话和服务，可用管理页面授权。仅在本机具有人工控制凭据时，才可用同账号的 `g1_agent.py --real --unlock` 授权。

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

G1 Core 从原语音连接读取唤醒、收音和整句识别事件。只转发当前唤醒的识别结果和进入对话处理的后续口令，避免把待机时识别的周围谈话送上控制端。回复显示待播报的内容，实际动作进度来自本体记录。诊断数据经私有非阻塞套接字附在原有状态心跳中，拥塞时允许丢弃。记录只供查看，不作为判断或授权输入。需要同版 `humanoid_common` 才能在管理端显示。网页刷新后生效，Android 复用同一页面。

网页与 Android 共用[控制权栏](../../docs/phone_teleop.md)。人工选“撤销语音并接管”时，HMI 立即收权，负责取消并等待动作平滑结束。Agent 只等待确认并回到对话，未确认收回时仍报告失败。被接管后，即使人工释放也要再次授权。独立 `--stop` 则会锁存并退出。导航持权时允许问答，拒绝语音动作。要从导航切回语音，先让导航停止并交权，进入支持的策略后再授权。

**实机尚待验收。**上板还需验证独立停止、断连、实际音频、误唤醒、实机语音确认和取消、负载下的时延、收稳阈值及受保护的动作回归。语音发起导航和移动操作尚未接入。

### 导航板 USB 音频重连

USB 音频保护只负责在声卡重连后重新打开 VoiceKit 的录放音设备，不依赖运控板升级 `humanoid_common`，也不会同步语音凭据。

固定使用 SPV 时，先核对 `/dev/snd/by-id/` 的设备名和它指向的 ALSA 控制节点，并在 `voicekit.json` 中选好输入输出设备和通道。以下示例对应 SPV 指向 `controlC0`、已验证遥控停止的现场。ALSA 卡号只用于核对设备身份，不会改写 VoiceKit 的设备索引。

```bash
python g1_site.py install --stop-source remote --usb-audio usb-Space_touch_Team._SPV_Composite_Device_00000000000000-03 0
mkdir -p ~/.config/systemd/user/g1-agent-voice.service.d
ln -s ~/.config/g1-agent/g1-usb-audio.conf ~/.config/systemd/user/g1-agent-voice.service.d/60-usb-audio.conf
systemctl --user daemon-reload
systemctl --user restart g1-agent-voice.service
```

只需首次链接一次。未链接的现场继续按原服务启动。保护进程保留原声卡节点的引用，每 0.5 秒核对一次。节点消失或被替换时退出旧 VoiceKit，由用户服务每 5 秒重试。设备缺失或卡号不符时不启动 VoiceKit，避免切到其他声卡。检查 `journalctl --user -u g1-agent-voice.service`、录放音 PCM 状态和唤醒应答。撤销保护时移除上述链接，再重新加载并重启语音服务。

## 按地名导航

服务把地名转换为 `map` 下的 `NavigateToPose` 目标，不直接发布速度。默认地点在
[`g1_nav_places.yaml`](g1_nav_places.yaml)。示例“会议室”是
`x=5.40 m, y=-0.37 m, yaw=0 rad`。运行前请在当前地图上核对目标与通行空间。
换地图时使用配套的 `places_file:=/绝对路径/places.yaml`，修改后重启服务。

导航服务独立运行，源码和安装目录使用同一套命令。先按 [G1 ROS2 说明](../../../../ros2/humanoid/README_g1.md#rgbd-建图与-nav2-导航)
启动定位和 Nav2。导航终端使用与 ROS 2 匹配的系统 Python，需要 `rclpy`、`action_msgs`、
`nav2_msgs` 和 PyYAML。客户端仅依赖 Python 标准库，可以在 Agent 虚拟环境内运行。

从 SDK 根目录进入本目录。仿真时在 launch 命令后加 `use_sim_time:=true`，服务启动不会发目标。

```bash
source output/staging/setup.bash
cd application/native/humanoid_unitree_g1/integrations/omni_agent
# 安装后也可从 SDK 根目录进入 output/staging/share/humanoid_unitree_g1/omni_agent
ros2 launch "$PWD/g1_navigation_server.launch.py"
```

另一个终端用同一用户进入同一目录查询。`list_places` 返回可用地名，
`get_navigation_health` 只检查 Nav2 Action 服务是否可达。定位和路径执行由 Nav2 处理。

```bash
python3 g1_navigation_client.py list_places
python3 g1_navigation_client.py get_navigation_health
```

下列提交命令会向 Nav2 发送真实目标。先在仿真验证，独占 Nav2，避免 RViz 或其他客户端同时下发目标。

```bash
python3 g1_navigation_client.py navigate_to_place nav_001 会议室
python3 g1_navigation_client.py get_navigation_status nav_001
# 途中需要取消时执行，然后继续查询至终态
python3 g1_navigation_client.py cancel_navigation nav_001
```

Agent 可以直接引入 [Python 标准库客户端](g1_navigation_client.py)。
在本目录可直接导入，无需安装 ROS 2。每次请求使用一个本机
Unix Stream 连接，收发各一行 UTF-8 JSON。路径默认是 `$XDG_RUNTIME_DIR/g1-navigation.sock`，
未设置时用 `~/.ros/g1-navigation.sock`，权限 `0600`。也可以在 launch 设置 `socket_path`，
客户端传相同的 `socket_path=` 或命令行子命令前加 `--socket-path`。

```python
from g1_navigation_client import request

# 等价的请求为 {"op":"navigate_to_place","task_id":"nav_001","place":"会议室"}
reply = request("navigate_to_place", task_id="nav_001", place="会议室")
if reply["ok"]:
    print(request("get_navigation_status", task_id="nav_001"))
else:
    print(reply["code"])
```

- 一次执行一个目标。新任务使用新 ID。进程内保留最近 64 个任务，同 ID 同地点重试返回原状态。
  常见拒绝码有 `unknown_place`、`busy`、`task_id_reused` 和 `nav2_unavailable`。
- `ok` 表示请求已处理。`accepted` 是本地受理，Nav2 接受后转为 `running`。收到反馈后有
  `distance_remaining_m` 和 `recovery_count`。终态为 `succeeded`、`failed` 或 `canceled`。
  状态、剩余距离和终态来自 Nav2，服务不订阅 TF，也不设任务超时。
- 仅收到 `cancel_navigation` 且任务 ID 匹配时，服务才向 Nav2 请求取消。
  `canceling` 期间拒绝新任务，等待 Nav2 终态。超过 2 秒仍未确认时返回
  `cancel_unconfirmed: true`。若 Nav2 拒绝取消，状态回到 `running`，标记 `cancel_rejected`。
- **断开客户端或退出服务不会取消 Nav2 目标。** 重启会丢失本地任务记录，无法再用原 ID 取消。
  需要停止时先明确发送取消指令，确认 Nav2 终态及机器人停稳后再退出。
- 这是导航后端，尚未实现 Omni Agent 的 `body/1` 运动授权、速度闸门和停稳确认。
  Nav2 的终态不能直接作为整机 `halted` 依据。接入实机前需由 Runtime 统一管理速度出口，
  在停止、失联或人工接管时关停导航输出、取消目标并核实。服务异常退出后先核实并清理原目标，确认原进程退出后再清理遗留的 socket。

仅测试导航时，在已加载 ROS 2 的本目录运行以下命令。测试使用本机独立命名空间的模拟 Nav2，不发布 TF，无需启动机器人。

```bash
python3 -m unittest discover -s tests -p 'test_g1_navigation_server.py' -v
```

## 离线测试

在源码的本目录执行。安装上述 wheel 后会运行快脑、配置检查和严格的本体契约测试。契约测试用模拟 HMI 和临时套接字，按 [测试配置](tests/conformance.toml) 跳过数值参数、相对移动和定位，连续节点输出不适用。

```bash
python -m unittest discover -s tests -v
```
