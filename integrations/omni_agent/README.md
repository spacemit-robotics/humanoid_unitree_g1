# G1 语音动作

推荐用 `--listen` 启动。操作员仍可遥控，语音端只对话。要执行动作，先让 G1 在支持语音的 RL 策略下站稳、释放遥控权，再在网页、Android 操作台或本机授权。编译 G1 不会自动启用服务。

```text
VoiceKit（唤醒、识别、播报）或文字终端
    → Omni Agent Core（规则、打断、确认，可选 Planner）
    → 本机 body/1 套接字
    → G1 启动器内的 g1_runtime
    → operator_service 的 WebSocket v1
    → 当前策略的交互动作，或临时切到 SONIC 执行后切回
```

[启动器](g1_agent.py) 读取 [应用配置](robot.toml)，在用户私有目录下启动本体服务和独立的 Omni Agent 子进程。
[动作表](body.json) 将能力名映射到策略动作键。[本体适配器](g1_runtime/body.py) 只接受空参数，并在派发时复核当前策略、HMI 目录与现场禁用清单。
语音没有上电、任意选择策略、速度、步态规划、导航、移动操作、解锁或任意文件播放入口。

在 LocoMode、MJLab 或 BFM-Zero 下说“挥挥手”，本体会按 [G1 配置](../../config/g1.yaml) 的 `voice_action_policy` 切到 SONIC，确认策略切换、等待 0.5 秒过渡并复核站稳后才播放。动作正常完成并收稳后切回原策略，再次站稳后交权。SONIC 和 SuperMimic 优先执行本策略已有的动作。SuperMimic 没有对应映射时才借用 SONIC。RL Gym 未配置语音切换。

每个动作从切换到返回都使用同一次独占控制权。动作间释放执行租约，保留语音授权。接管或取消后不再发起新的切换，也不补播动作。接管时以操作台显示的实际策略为准。

| 口令示例 | SONIC | SuperMimic | 条件 |
| --- | --- | --- | --- |
| 挥挥手、跟大家挥个手 | `wave_high` | `sm_wave_high` | 快脑 |
| 鼓掌、拍拍手 | `clap_short` | `sm_clap_short` | 快脑 |
| 飞吻、来个飞吻 | `blow_kiss` | `sm_blow_kiss` | 快脑 |
| 握手、握个手 | `handshake` | `sm_handshake` | 启用慢脑，确认对方站稳且愿意握手 |
| 跳个舞、跳玛卡莲娜舞 | `macarena` | 借用 SONIC | 启用慢脑，确认周围有足够空间 |

后两项按 `elevated` 注册，由核心对慢脑的动作提议发起确认。未启用慢脑时不公布这两项。
慢脑指 Omni Agent 的语言模型规划进程，和 SONIC 的步态规划器分别运行。此入口要求步态规划器空闲。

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

- 新建站点默认使用 SenseVoice 中文识别，适合中文短口令。已有站点需在 `draft/voicekit.json` 里将 `audio.asr.language` 设为 `zh`。如需多语言识别，可改为 `auto`。未匹配快脑且慢脑离线时，通过 `robot.toml` 的 `core.lines.planner_offline` 提示重说。保持误识别文本与实际意图分开，避免把含义不明的片段绑定到动作。
- 语音动作已授权时，由 VoiceKit 负责语音应答。配套的 `operator_audio` 不再重复播报临时接管、策略名和动作名。故障、掉电和安全状态提示保留。人工接管时恢复遥控提示。

- [robot.toml](robot.toml) 中的 `[core.fast.phrases]` 定义整句口令，`misheard` 修正听错的整句，`beyond` 把否定、转述和混合请求等交给慢脑。“挥手”和“打招呼”沿用 SDK 的标准语法。规则只能覆盖已知情形。未配慢脑时，无法处理的请求只有固定应答。
- `[core.fast.judge_labels]` 定义判断服务可选的动作。默认不开判断模型。通用 Laya 在 PC 测试中曾把“不挥手”判断成挥手，提高置信度门槛也无法消除这类误判。`laya-multilingual-v1` 和 Go2 专用的 `laya-go2-pilot-q-v1` 仅允许仿真评估。要试用 `[plugins.judge]`，需先安装匹配的 Intent 和模型。SDK 的 Laya 插件默认需要 SpaceMIT EP，纯 CPU 构建不能直接运行此插件。
- 慢脑由 `[planner.model]` 或命令行 `--planner "$MODEL_BASE_URL" "$MODEL_NAME"` 二选一。模型需支持流式工具调用，按示例准备 32768 上下文。设置 `LLM_API_KEY`，启动器只把密钥传给 Planner 子进程。`[[planner.skills]]` 描述组合动作的顺序与中断处理。
- 按唤醒词“小进小进”唤醒。动作中再次唤醒或丢失收音时，Core 请求取消。握手和舞蹈先试“不要”，核对无动作后再试“确认”。播报“好的”只表示收到请求。慢脑确认由 Core 执行，整个进程组和同账号下的本地客户端应可信。

## 动作交接

启动器从 `${XDG_STATE_HOME:-$HOME/.local/state}/humanoid-operator/g1/connection.json` 读取本机 HMI 凭据，可用 `--connection` 指定文件。仿真和实机的会话目录分开。需要配套的 `humanoid_common` 和启用 `operator_service.managed_motion` 的 G1 配置。常驻连接仅用 `voice_token`。本机命令经私有的 `operator.sock` 请求授权，启动器用单独的人工连接执行与网页相同的 `voice_grant`。大脑使用的 `body/1` 没有授权指令。人工持权、本次语音请求以外的策略改变、故障或反馈过期都会撤权，遥控释放后需重新授权。

- 大脑租约 2 秒。仅派发时申请 HMI 独占控制权，复核当前策略、RL 状态、步态规划器空闲、速度归零和反馈。每约 200 ms 续租，状态约每 50 ms 更新，单次请求限时 400 ms。重复动作键不会重复播放。
- 普通动作上限 30 秒，舞蹈 120 秒。取消走现有 `cancel`，由控制器收回到 RL 待命。语音端不写速度、关节目标、阻尼或电源状态。收回限时 2.5 秒，Core 取消限时 3 秒。超时或回报不匹配时终止连接，不重发。HMI 负责处理失联后的控制权和动作。
- `request.completed` 只确认请求已处理。核对请求序号、动作和播放序号，收到 `interaction.FINISHED` 后重新累计反馈，再释放 HMI 并复查。29 个关节的最大绝对速度应不超过 0.5 rad/s，陀螺仪角速度模长不超过 0.2 rad/s，连续至少 200 ms。重复帧不计时，反馈超过 500 ms 失效，结束后最多等待 1.5 秒。这些是 PC 仿真的语音交接初值，未改运控保护参数。回执保留 `unverified`，关节和 IMU 数据无法证明手部到达指定位置。

## 现场配置与用户服务

在稳定的安装目录、运行 HMI 的普通用户下执行。准备设备版 `voicekitd` 和可长期使用的 Python 环境。下面的工具不启动服务，也不申请运动权限。

```bash
cd output/staging/share/humanoid_unitree_g1/omni_agent
python g1_site.py init
```

默认现场目录是 `~/.config/g1-agent`。重复初始化会保留已有的 `draft/`。可用 `--site` 指定其他用户私有目录。

| 文件 | 用途 |
| --- | --- |
| `draft/voicekit.json` | 选择输入、输出设备和通道，校准增益。初值为单声道 16 kHz、xiaojin-v1、Silero、SenseVoice、Matcha。唤醒应答音增益 −18 dB。 |
| `draft/robot.toml` | 现场唤醒词、快脑、慢脑和技能。唤醒词需匹配 VoiceKit 模型。 |
| `draft/body.json` | 仅能禁用动作，如 `{"disabled":{"macarena":"空间不足"}}`。不能重映射动作或降低确认要求。 |
| `secrets.env` | 可选的用户服务密钥文件，权限 0600。检查配置的终端也要设置对应环境变量。 |

```bash
python g1_site.py prepare
python g1_site.py check
```

`prepare` 会按需联网准备应答音、判断模型及 VoiceKit 音频模型。已有资源时可直接运行 `check`。两步均可用 `--voicekitd` 指定设备版可执行文件。配置检查不测试麦克风、扬声器或远程推理。

实机使用前，须先独立验证现场停止通道。按已验证的类型指定 `--stop-source estop` 或 `--stop-source remote`，该参数只用于声明。`g1_site.py install` 加上此参数会校验并生成 `g1-agent-voice.service` 和 `g1-agent.service`，原子切换 `current` 配置。用 `rollback` 和相同停止通道可切回 `previous`，只回退配置。工具不会启用、停止或重启用户服务。用户服务固定使用 `--real --listen`，需按本机环境管理用户会话和服务，可用管理页面或同账号的 `g1_agent.py --real --unlock` 授权。

网页与 Android 共用[控制权栏](../../docs/phone_teleop.md)。人工选“撤销语音并接管”时，HMI 立即收权，负责取消并等待动作平滑结束。Agent 只等待确认并回到对话，未确认收回时仍报告失败。被接管后，即使人工释放也要再次授权。独立 `--stop` 则会锁存并退出。导航持权时允许问答，拒绝语音动作。要从导航切回语音，先让导航停止并交权，进入支持的策略后再授权。

**实机尚待验收。**上板还需验证独立停止、断连、实际音频、误唤醒、真实慢脑确认和取消、负载下的时延、收稳阈值及受保护的动作回归。语音发起导航和移动操作尚未接入。

## 离线测试

在源码的本目录执行。安装上述 wheel 后会运行快脑、配置检查和严格的本体契约测试。契约测试用模拟 HMI 和临时套接字，按 [测试配置](tests/conformance.toml) 跳过数值参数、相对移动和定位，连续节点输出不适用。

```bash
python -m unittest discover -s tests -v
```
