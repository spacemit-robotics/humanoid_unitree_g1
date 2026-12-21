# Hiking 感知运控

修改 [g1.yaml](../config/g1.yaml) 对应配置，以下命令在 SDK 根目录执行。

Hiking 运行中，深度图超过 0.2 秒未更新会提示延迟，继续使用最近有效的深度和实时关节、IMU 反馈。超过 0.5 秒开始减速，1 秒内将速度降到零。
从最后有效帧起满 3 秒才切回常规运控。短时恢复不切换策略；超时切走后需手动重选 Hiking。

## 仿真

```yaml
perception:
  depth:
    publish_sim: true  # 启用仿真深度端点，有订阅时才渲染
    endpoint: "tcp://127.0.0.1:5560"
    clock: sim
    timeout_s: 0.2
  clock:
    publish: false

simulation:
  mujoco:
    sim_dt: 0.001
```

```bash
bash application/native/humanoid_unitree_g1/scripts/download_models_g1.sh
output/staging/bin/run_g1.sh --sim --stairs
```

`--stairs` 的直梯每级高 16 cm；换成 `--office` 可测两次右转的办公室楼梯（每级 16.5 cm）；不指定场景时使用 YAML 中的场景。仿真深度有订阅时才渲染。

## 实机

小脑 `g1.yaml`：

```yaml
perception:
  depth:
    publish_sim: false
    endpoint: "tcp://192.168.60.1:5560"
    clock: robot
    timeout_s: 0.2
  clock:
    publish: true
    endpoint: "tcp://0.0.0.0:5561"
    receive_delay_bound_s: 0.01
```

小脑 `g1.service` 启动 driver 时自动提供 `5561` 时间锚点服务。
大脑先启动 `640×360@30` 的 RealSense 相机（`ROS_DOMAIN_ID=73`），再执行：

```bash
source /opt/ros/humble/setup.bash
python3 middleware/ros2/control/humanoid/scripts/g1/realsense_depth_zmq.py \
  --sdk-config application/native/humanoid_unitree_g1/config/g1.yaml \
  --mode control --clock-endpoint tcp://192.168.60.153:5561
```

桥接自动运行时间同步，约 5 s 后出现 `[clock] ready`，深度状态应为 `state=ready`。

## 切换策略

`DAMP → 选择“感知运控（Hiking）” → HOME → ZERO → RL`。
同属 `full_body` 的策略支持在 RL 中切换；深度历史需至少 0.7 s。

## 深度发布与订阅

仿真 driver 使用 ZMQ XPUB，control 使用 SUB 并订阅空前缀（接收全部深度帧）。
准备 Hiking 时，control 开始订阅，driver 才开始渲染；切换到其他策略且没有剩余订阅时停止。
深度查看器也算订阅者，因此查看器运行期间仍会渲染。
`publish_sim: true` 表示启用深度端点，不表示持续渲染。
未编入深度发布模块的 driver 仍可运行普通 MuJoCo 仿真。

实机由大脑桥接使用 ZMQ PUB 发布，小脑 control 通过有线网络订阅。
大脑从同一帧生成 Hiking 和跑酷两路光轴深度，复用采集时间。实机跑酷在模型视角标定与硬件验证前保持仅仿真可选。

## 相机与模型输入

使用 SDK 的 `torso_link/rgbd_camera`，相机相对躯干的位置为
`[0.0576235, 0.01753, 0.42987] m`，方向 `xyaxes` 为
`[0, -1, 0, 0.738455340625884, 0, 0.674302387583723]`。
XML 垂直视场为 54.5°，独立深度渲染模型使用 58.29°，不改变机器人安装位姿或物理模型。
实机桥接按 CameraInfo 重采样到同一投影。

control 从 `64×36` 深度中裁出底部居中的 `32×18` 区域，用裁剪区域内的邻近深度修补小于 0.2 m 的读数，
经过 3×3 高斯滤波、截断到 `[0, 2.5] m` 并归一化；每隔 0.1 s 取一帧，共 8 帧交给 encoder，
再由 actor 输出 29 轴控制。策略频率为 50 Hz；实机深度按相机实际 30 FPS 发布，不复制帧补频率。
仿真物理步长为 `0.001 s`，加载后由 `simulation.mujoco.sim_dt` 统一覆盖 XML timestep。

## 消息协议

每帧为一个 ZMQ 消息，不带 topic，依次包含：

1. 4 字节小端整数：后续 JSON 头的字节数。
2. JSON 头：相机参数、采集时间、帧序号和会话等信息。
3. `64×36` 个小端 float32 深度：按行排列，单位为米，表示相机光轴方向的 Z 距离。

JSON 头的主要字段：

| 字段 | 含义 |
| --- | --- |
| `version`、`profile` | 固定为 `1`、`g1-sdk-hiking-v1`，标识协议版本和相机输入约定 |
| `width`、`height`、`dtype` | 固定为 `64`、`36`、`float32le` |
| `unit`、`distance` | 固定为 `m`、`optical_z` |
| `frame`、`fovy_deg`、`camera_pos`、`camera_xyaxes` | 对应上述 SDK 相机及 58.29° 投影，接收端会校验 |
| `clock`、`time` | 采集时刻及所属时钟域：仿真用 `sim`，实机用与机器人状态一致的 `robot` |
| `sequence`、`session` | 会话内递增的帧序号及发布会话标识；重启或时间复位时更换会话，接收端清空历史 |

接收端还检查时间递增、深度与状态时间差、到帧超时和历史完整性，默认超时为 0.2 s。
参数不能只改标签；真实安装位置和投影必须匹配。

## 实机时间映射

小脑 driver 提供 HI91 设备采样时间和主机接收时间；大脑以 10 Hz 查询，
通过四时间戳估计网络偏移，再拟合 ROS 采集时间到机器人时间的映射。
`receive_delay_bound_s: 0.01` 是 IMU 采样到接收的延迟预算，不是网络测得的绝对延迟。

映射默认最多保留 2 s，误差预算上限为 20 ms；缺失、过期或不满足限制时停止发布控制深度。
首次进入 Hiking 需要有效且完整的深度历史；运行中断流时按本页开头的规则处理。

## 感知行走与跑酷 LoCoFT v2（14750，G1 仿真）

从本工作树运行 `bash application/native/humanoid_unitree_g1/scripts/run_bfm_stick_sim.sh --parkour`。网页与手柄均可操作，一次由其中一个接管。手柄点按 CAPTURE 接管，依次长按 START、LB、RB，等回零完成后长按 LB+RB 进入 RL。长按 LT+方向键右 1 秒切换到感知行走与跑酷。先将摇杆回中，再推杆。

选中“感知行走与跑酷运控 14750”后自动启动[通用步态摇杆](gamepad.md#通用步态摇杆)，与 SONIC、SuperMimic 共用 45 条参考和 12 条周期步态。左杆平移，右杆左右转向，可以组合输入。点按 Y 切换慢速和快速。网页接管后也可以用 W/A/S/D 配合 J/L。松杆后要留出制动距离，尤其是后退时。

跑酷场景沿用默认地面和视角。出生点对准翻越起点，橙色台面前沿距机器人约 1 米。测试翻越时可以留在原地，停稳后停止规划器，再点“翻越”。走开后可回到白色箭头两侧，面向箭头所指方向。跳坐和跪撑上台的参考起点略有不同，策略不会自动对位。前滚请先转向空地。MuJoCo 窗口中按住 Shift 和鼠标右键拖动可沿地面平移视角。

网页点“停止规划器”后选择动作。手柄单独长按 RT 1 秒停止规划器，松开后长按下表组合 1 秒。动作完成并恢复站姿后回到行走。若仅停止了规划器，可长按 LT+方向键上重新启用。

| 动作 | 手柄 | 场地 |
| --- | --- | --- |
| 前滚 | RT+Y | 开阔平地 |
| 跪撑上台 | RT+A | 台面 |
| 跳坐 | RT+B | 台面 |
| 翻越 | RT+X | 台面 |

训练权重为 LoCoFT v2 的 `model_14750.pt`，SDK 读 `policy/instinctmj/sdk_actor_14750.onnx`。实时行走和四个动作共用同一份权重，输入包括参考、深度图和机器人状态。行走时由适配器把规划器的骨盆轨迹转换为躯干参考。原始场地编号用于[跑酷场景回归](../tests/policies/README.md#跑酷场景回归)。同一次仿真中，长按 LT+R3 选择 Hiking，长按 LT+方向键右选择跑酷。网页第一视角随当前接管的策略切换。Hiking 用 rgbd_camera，跑酷用躯干上的 `instinct_camera`，垂直视场 58°，采集 48×27、50 Hz 的光轴深度。SDK 的 `perception_input` 对单帧按 2 米截断并归一化，四边各裁 2 像素，再双线性缩放为 32×18，送入 14750。

仅仿真的 `instinct_walk` 和 `instinct_tracker` 沿用训练时的 PD 目标，不再把目标位置截到实体关节活动范围内。MuJoCo 关节、执行器约束和姿态保护仍生效。这两个策略禁止用于实机。

相机尺寸和裁剪取自 [InstinctMJ 训练配置](https://github.com/project-instinct/InstinctMJ/blob/03563ee02665f327425106372264070315673748/src/instinct_mj/tasks/shadowing/perceptive/perceptive_env_cfg.py#L238-L276)。

进入 RL 并选中跑酷后，在网页“运控”页可看到第一视角。左半幅是同一相机的彩色画面，右半幅是经过上述处理的深度伪彩放大图。预览用 Hiking 已有的 MediaMTX/WebRTC 通道，关掉网页也可以继续摇杆控制。
