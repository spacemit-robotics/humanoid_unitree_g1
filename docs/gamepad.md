# GameSir 手柄遥控

使用 PS4 兼容模式。接收器未连接手柄时可显示为 `3537:2106`，
连接后输入设备为 `054c:09cc`；这是兼容协议标识。
通过稳定的 by-id 路径选择设备，部署前用 `hmi_gamepad --dry-run` 检查物理按键映射。
M 是内部设置键，SDK 的故障确认使用 R3。

`run_g1.sh --real` 启动可选手柄客户端，不依赖网络、不自动获取控制权。
输入与震动在非实时线程处理，客户端退出不关闭三个核心进程。

## 操作表

按键按外壳的 Xbox 字母标记：A 下、B 右、X 左、Y 上。
点按在松开时触发；长按在持续满 1 秒时触发一次，不需要松开，保持不重复。
组合从第二个键按下计时；建议先按 LT/RT，再迅速按动作键。
LB/RB 单键未满 1 秒时加入另一肩键，只计 LB+RB，不再发送 HOME/ZERO。
RT+动作键使用过后，松开动作键但仍按住 RT，不会补发取消；取消须重新单独按住 RT 1 秒。
单独 RT 或 LB/RB 已满 1 秒时，单键命令已经触发；不要提前按住一秒再凑组合。

| 按键 | 触发 | 功能／适用模式 |
| --- | --- | --- |
| 截图键（G 圆键下方小横键） | 点按 | 接管／释放控制权；接管前两个摇杆回中 |
| BACK | 长按 1 秒 | POWER_OFF 掉电；机器人须已由吊装/支撑接住 |
| START | 长按 1 秒 | DAMP 上电阻尼 |
| LB | 长按 1 秒 | HOME |
| RB | 长按 1 秒 | ZERO |
| LB + RB | 长按 1 秒 | RL |
| R3（右摇杆按下） | 点按 | 确认故障，不自动上电或切 RL |
| LT + A/B | 长按 1 秒 | 分别选择常规运控（LocoMode，默认）／常规运控（MJLab） |
| LT + X | 长按 1 秒 | 选择舞蹈运控，进入后站立等待动作；仅仿真可用，实机上请求被拒绝 |
| LT + Y/↓ | 长按 1 秒 | 分别选择 SONIC 运控／常规运控（RL Gym） |
| LT + → | 长按 1 秒 | 仅仿真，选择感知行走与跑酷，自动启动“通用步态摇杆” |
| LT + ↑ | 长按 1 秒 | SONIC 启动“SONIC 规划行走”，感知行走与跑酷重新启动“通用步态摇杆” |
| LT + L3（按下左摇杆） | 长按 1 秒 | 在 SONIC、SuperMimic 或 BFM-Zero 中启动“通用步态摇杆” |
| ← / → | 点按 | SONIC 规划器运行时：上一个／下一个走法 |
| ↑ / ↓ | 点按 | 原地下蹲时：身体目标高度升／降 10 cm；默认 40 cm |
| LT + ← | 长按 1 秒 | 选择 SuperMimic 运控，进入后站立等待动作 |
| RT + A/B | 长按 1 秒 | 舞蹈运控：分别触发舞蹈／功夫 |
| RT + X/Y/↑ | 长按 1 秒 | 舞蹈运控：分别触发 Dance 1／Packed／Jumps 1 |
| RT + A/B/X | 长按 1 秒 | SONIC 运控：分别触发平稳站立／行走转身／玛卡莲娜舞 |
| RT + ↑ | 长按 1 秒 | SONIC 运控：慢走，起步后向前四步并停稳 |
| Y | 点按 | 在常规运控（MJLab／RL Gym）或 SONIC、SuperMimic、BFM-Zero、感知行走与跑酷的规划器运行时切换慢速／快速 |
| RT + A/B/X/Y | 长按 1 秒 | SuperMimic 运控：分别触发走路／鼓掌／指向／闪身步 |
| RT + Y/A/B/X | 长按 1 秒 | 感知行走与跑酷：停止摇杆规划器后分别触发前滚／跪撑上台／跳坐／翻越 |
| RT | 长按 1 秒 | 取消当前动作，交接回本模式待命，不退出 RL；规划器准备或运行时改为停止规划器 |

M、G 圆键、右摇杆上下未绑定机器人功能；保留手柄自身设置、开关机等功能。
BACK+START 不再接管，避免与手柄自身长按切换协议冲突。

左摇杆上/下为前进/后退，左/右为左移/右移；
右摇杆左/右为左转/右转，右摇杆上下不使用。推幅决定速度，松开回零。
LocoMode 为单档，前进 0.7、倒退 0.4、横移 0.4 m/s，转向 1.57 rad/s。
MJLab／RL Gym 慢档前进为 0.6 m/s，快档分别为 1.0／0.8 m/s；
两档横移均为 0.5 m/s，转向分别为 1.0／1.57 rad/s，倒退分别为 0.5／0.6 m/s。
SONIC 规划行走时，左杆控制相对目标朝向的移动；右杆调整目标朝向，回中后保持。
SONIC 规划行走保持慢档前进 0.6、快档 0.8 m/s；倒退、横移 0.3 m/s，两档转向上限均为 2.0 rad/s。
速度配置依据与完整参数表见[手机遥控](phone_teleop.md)。
各策略的 `command.limits` 同时约束手柄、网页与 TUI。
使用配置的加减速度平滑；舞蹈、SONIC、SuperMimic 和 BFM-Zero 动作播放不接受移动速度。
SONIC、SuperMimic 和 BFM-Zero 运控启动规划器并进入运行后接收摇杆速度，经规划器生成连续参考动作；规划器加载、
预热期间和未启动时摇杆不产生移动。停止规划器后回到站立待命，可再触发目录动作。
LocoMode 沿用 `stand` 策略键和模型路径，支持站走，不再限制为零速度。

舞蹈运控和 SuperMimic 运控选择后不会播放动作；动作结束仍留在原模式，保持站立等待。
动作按键仅在对应模式有效，长按保持不会循环重播。

同组策略可在 RL 中切换，当前策略持续控制并等待目标模型准备和动作交接点。
切换中的请求不叠加；定时动作到末帧交接，SONIC、SuperMimic 先收回。
动作取消的返回时长见 [运控与动作](../resources/motion_modes/README.md)，取消不是掉电急停。
状态切换仍遵守 DAMP→HOME→ZERO→RL。
HOME 完成再 ZERO，ZERO 准备完成再 RL；过早触发会拒绝，松开后重新长按，不自动补发。

手柄不自动抢网页控制权；先在网页释放，再点按截图键接管。
手柄关机/拔接收器只清零并释放控制权，保持当前 FSM；不是掉电急停。
重新开机后先回中、再手动接管。独立硬件急停不能用普通无线手柄替代。

手柄输入设备连接／断开由独立语音进程播“手柄已连接／手柄已断开”。
仅插接收器但未开手柄不播连接，启动时未连接不播断开，接管/释放控制权不触发这两句。
该播报不改变接收器/蓝牙连接方式；生效条件及验证范围见 [语音说明](audio_prompts.md)。

手柄发起的 FSM／运控模式切换，在实际完成回执和目标状态一致时短震一次：
500 ms、强度 180/255。刚按下、模型准备中、请求失败、重复选择当前状态不震；
动作、接管和快慢档目前不额外震动。`--dry-run` 不写震动接口。

## 检查按键

先固定机器人并保持 POWER_OFF，停止会响应按键的运行服务，再在 SDK 根目录执行：

```bash
output/staging/bin/hmi_gamepad application/native/humanoid_unitree_g1/config/g1.yaml --dry-run --policy stand
```

dry-run 不连接 HMI、不发控制命令或震动。用 `--policy dance_mode`、`--policy supermimic_mode` 检查动作绑定，
该参数不切换实际机器人模式。仅有设备键码不代表外壳按键映射正确，应逐键确认。

震动使用 USB DS4 output report，在设备身份和报告长度核对后发送。
安装器提供精确匹配 `054c:09cc` 的 hidraw 规则，授予 input 组写权限；
接口不可用时只关闭震动，不中断控制输入。协议定义参考
[Linux hid-playstation](https://github.com/torvalds/linux/blob/master/drivers/hid/hid-playstation.c)。


### 通用步态摇杆

默认配置 `config/g1.yaml` 在实机和仿真中都提供该规划器。请在控制进程所在设备的机型目录下准备 `policy/bfm_stick/gaits.npz` 和 `policy/bfm_stick/mocap_cycles.npz`。

- 实机使用常规 G1 实机服务和板端模型。
- PC 仿真从 SDK 根目录执行 `source build/envsetup.sh`，再执行 `bash application/native/humanoid_unitree_g1/scripts/run_bfm_stick_sim.sh`。该入口在仿真配置副本中使用 FP32 SONIC 解码器，网页地址为 http://127.0.0.1:8766/ 。

在网页接管并进入 RL，选择 SONIC、SuperMimic 或 [BFM-Zero](bfm_zero_sim.md)，应用后在「动作规划器」选「通用步态摇杆」、点「启动」。
实体手柄在这些模式下长按 LT + L3 一秒启动，Y 切慢／快档。左杆平移、右杆左右转向，两个杆可组合。网页可用双摇杆，键盘用 W/A/S/D 配合 J/L。停止规划器后可点播目录动作。

比较不同跟踪策略时，在平地依次试轻推到满推、前进带转向、斜前／斜后、纯侧移、原地转、掉头、短点、松杆和连续反向。在「常规运控（MJLab）」中用相同杆量作手感对照。摇杆上限由各策略配置，界面会显示当前采用的速度。

机型资产 `policy/bfm_stick/gaits.npz` 由 `scripts/prepare_bfm_gaits.py` 从 LoCoFT 的 `g1_loco_mix_v1.tar.gz` 和 BONES G1 120 Hz CSV 生成。额外动作来自 BONES 查看器的 G1 CSV 接口，名称如下，导出同时生成左右镜像：

```text
idle_turn_270_R_001__A265
idle_turn_360_R_001__A255
neutral_turning_around_R_001__A097
turn_walk_270_001__A049
walk_arc_cw_loop_R_normal_pace_001__A443
walk_ff_loop_225_R_001__A234
walk_ff_loop_270_R_001__A234
walk_ff_loop_315_R_001__A234
walk_ff_loop_360_R_001__A265
walk_sideway_045_loop_001__A021
```

这 45 个条目包含续训包中的 20 条 BONES-SEED、5 条 LAFAN1，以及另外挑选的 10 条 BONES-SEED G1 动作和它们的 10 条镜像。斜向、弧线等组合指令会从中匹配参考。

前进、后退、纯横移、原地转使用 `policy/bfm_stick/mocap_cycles.npz` 的 12 个循环。慢速和中速前进分别截取 SONIC「行走转身」A428 中的一个完整步态周期，保留原有摆臂和躯干运动。快速前进取 BONES A443，后退取 A021。横移取真人侧步 A028／A072，原地转取 A067／A148；左右方向由同一段动捕镜像生成。左杆定平移，右杆定转向，松杆沿用规划器的减速收步。在同一次仿真中切换 SONIC 和 SuperMimic，可以用相同的参考比较两个策略。

在机型目录重建真人周期库：

```bash
/usr/bin/python3 scripts/prepare_bfm_human_cycles.py policy/bfm_stick/sources policy/bfm_stick/mocap_cycles.npz
```

输入包括上面的 45 条库、SDK 的 A428 动作目录 `policy/sonic/references/walk/`（包括 `body_pos.csv`），以及 BONES G1 查看器的四个 120 Hz CSV。文件名和裁剪帧在生成脚本中，帧号按转换后的 50 Hz 计算。上版对照保留在 `policy/bfm_stick/cycles.npz`：前进／后退来自 BONES，横移和原地转来自本机 `walk_mjlab` 仿真。规划器分支和过渡时序见 Common 的 `src/behavior_manager/motion_planner/README.md`。
