# G1 语音动作

操作员先让 G1 在 SONIC 或 SuperMimic 下站稳并交权，再启动一次前台会话。
退出会话即可继续使用原遥控端。此入口默认关闭，不改变开机服务、模型或运控参数。

```text
VoiceKit（唤醒、识别、播报）或文字终端
    → Omni Agent Core（规则、打断、确认，可选 Planner）
    → 本机 body/1 套接字
    → G1 前台进程内的 g1_runtime
    → operator_service 的 WebSocket v1
    → 当前 RL 策略的交互动作
```

[启动器](g1_agent.py) 读取 [应用配置](robot.toml)，在用户私有目录下启动本体服务和独立的 Omni Agent 子进程。
核心只看见能力名和空参数。动作键在 [本体适配器](g1_runtime/body.py) 内映射，并与当前策略下操作服务公布的目录取交集。
语音没有上电、切策略、速度、步态规划、导航、移动操作、解锁或任意文件播放入口。

| 口令示例 | SONIC | SuperMimic | 条件 |
| --- | --- | --- | --- |
| 挥挥手、跟大家挥个手 | `wave_high` | `sm_wave_high` | 固定口令 |
| 鼓掌、拍拍手 | `clap_short` | `sm_clap_short` | 固定口令 |
| 飞吻、来个飞吻 | `blow_kiss` | `sm_blow_kiss` | 固定口令 |
| 握手、握个手 | `handshake` | `sm_handshake` | 启用慢脑，确认对方站稳且愿意握手 |
| 跳个舞、跳玛卡莲娜舞 | `macarena` | 不开放 | 启用慢脑，确认周围有足够空间 |

后两项按 `elevated` 注册，由核心对慢脑的动作提议发起确认。未启用慢脑时不公布这两项。
慢脑指 Omni Agent 的语言模型规划进程，和 SONIC 的步态规划器分别运行。此入口要求步态规划器空闲。

## 在 PC 仿真上试用

1. 从 SDK 根目录编译 G1，准备仿真依赖和动作资产。PC 用 SONIC 时按 [G1 说明](../../README.md) 选用 FP32 解码器。先用原遥控验证所选动作能正常播放。
2. 在 Python 3.11 以上的独立虚拟环境中安装当前 SDK 的 `spacemit-omni-agent` wheel 和 `aiohttp`。以下命令假定在 SDK 根目录，使用同一普通用户、同一 `XDG_STATE_HOME` 和已激活的虚拟环境。已有对应 wheel 时可跳过构建。

```bash
source build/envsetup.sh
(cd components/omni_agent && mm)
(cd application/native/humanoid_unitree_g1 && mm)
python -m pip install output/staging/share/omni-agent/wheels/spacemit_omni_agent-*.whl 'aiohttp>=3.9,<4'
run_g1.sh --sim --no-tui
```

3. 在网页或手柄上选择策略，按常规流程进入 RL，确认站稳、速度归零、无故障、无动作、步态规划器为 `IDLE`，再释放控制权。若有其他客户端持权，启动器会退出。
4. 在另一个终端执行。首次启动、停止锁存或异常退出后，操作员检查现场再单独执行 `--unlock`。此命令只修改本机语音会话的许可，不更改机器人状态。

```bash
agent=output/staging/share/humanoid_unitree_g1/omni_agent/g1_agent.py
python "$agent" --sim --unlock
python "$agent" --sim --text
```

5. 另开终端运行启动器打印的 `python -m omni_agent --root ... chat` 命令。输入“挥挥手”，核对播放和收回，再输入“鼓掌”，播放中输入 `/stop`。用 `/quit` 退出文字客户端，在启动器终端按 Ctrl+C 结束本次交权。

仿真可另开终端独立遥控停止。以下命令直接通过本体套接字撤销语音会话，等待动作收回并锁存。它不依赖语音、文字客户端或慢脑，仍依赖本体进程和操作服务在线。

```bash
python output/staging/share/humanoid_unitree_g1/omni_agent/g1_agent.py --sim --stop
```

## 接入语音和可选慢脑

语音模式需要已启动的 VoiceKit 设备服务。给运行启动器的用户分配 `controller` 角色并允许访问 `voice.sock`。仅开放 `api.sock` 无法收发唤醒和打断事件。可通过 `--voice-socket` 指定实际路径。
退出文字会话后，在同一终端按需选择一种启动方式。

```bash
python "$agent" --sim
```

启用慢脑前设置 `LLM_API_KEY`，准备支持流式工具调用、上下文至少 32768 的兼容模型。启动器只向 Planner 子进程传递此密钥。下面两个变量分别是兼容 API 的基础地址和模型名。

```bash
python "$agent" --sim --planner "$MODEL_BASE_URL" "$MODEL_NAME"
```

按设备的唤醒词唤醒后说口令。可在动作中再次唤醒来打断。收音丢失时核心会取消进行中的动作。
听到确认问题后回复“确认”或“不要”。先验证拒绝时没有下发动作，再验证确认和取消。播报“好的”只说明接到了请求。

## 交权与反馈

- 启动器从 `${XDG_STATE_HOME:-$HOME/.local/state}/humanoid-operator/g1/connection.json` 读取本机私有控制凭据。也可用 `--connection` 指向指定文件。使用受信任的本地文件，避免将令牌放入应用配置。目录和状态都要匹配所选环境。
- 本体租约 2 秒。语音空闲时只观察 HMI，检测到其他持有者便结束会话。动作派发时单独申请 HMI 控制权并复核状态，持权时每约 200 ms 续租。默认 HMI 租约 1 秒。状态每约 50 ms 轮询，单次请求限时 400 ms，超过 500 ms 的快照禁止发起动作。
- 本体唯一运动来源是有限交互动作。普通动作上限 30 秒，舞蹈 120 秒。HMI 的 `request.completed` 表示控制器已处理请求。运行时另行检查动作键、请求序号和播放序号，等 `interaction.FINISHED` 后释放控制权并复查。重复提交相同请求 ID 和内容只返回已有记录，`actions.list` 返回最近 32 条。运动效果为 `unverified`，仿真与实机均未通过此接口测量末端是否到位。
- 取消通过 HMI 的 `cancel` 收回动作，保留原 RL 站立。取消等待上限 2.5 秒，核心取消超时为 3 秒。状态过期、命令失败或回执不匹配时终止连接，不重发。断连后由 HMI 的失权处理取消交互。停止回执只依据运控状态、动作和速度命令，无法证明物理静止。
- 本体的独立 `stop` 连接与普通取消分开。收到停止、运动中失去本体租约或子进程异常时终止会话并保持锁存。许可文件位于 `${XDG_STATE_HOME:-$HOME/.local/state}/g1-agent/<环境>/unlocked`，启动前先消耗许可并同步目录，正常交还后才恢复。会话状态和凭据需由固定用户保管。
- **实机尚待验收。** HMI 使用独占控制权，普通网页和手柄在语音动作期间不能强抢。实机入口 `--real` 要求用 `--stop-source` 声明现场已独立验证的 `estop` 或 `remote`。参数只作声明。上线前还需验证独立停止、断网与掉进程、音频设备、误唤醒、播报打断、板端时延和带保护的动作回归。未完成 Omni Agent 全套本体一致性与整机验收。

## 离线测试

在本目录用装有 aiohttp 的 Python 环境运行。测试用模拟 HMI 和临时套接字，无需连接机器人。安装 Omni Agent wheel 后还会用正式启动器验证文字和语音两套配置。

```bash
python -m unittest discover -s tests -v
```
