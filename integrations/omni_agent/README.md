# G1 语音动作与地点导航

对 G1 说“挥挥手”，它会做动作；说“去会议室”，它会走过去。编译后默认不启用，每次还要有人授权，它才会动。

**使用前先确认手机、手柄或急停能让机器人停下。** 语音叫停要靠机器人上的程序正常运行，不能代替急停。

## 第一次使用

在导航板上操作，SDK 须放在 `~/spacemit_robot`。

1. 从 SDK 根目录编译。编译完，这个终端就能用 `g1-agent`：

   ```bash
   source build/envsetup.sh
   lunch k3-com260-kit-humanoid-unitree-g1
   m
   ```

2. 准备导航。只用语音动作时跳过，以后再补也可以。

   - 按 `application/ros2/humanoid/slam_nav2_g1.md` 安装 ROS 2、FAST-LIO 和相机驱动，相机服务见同目录的 `scripts/g1/README.md`。再补一个包，并编译导航包：

     ```bash
     sudo apt install ros-humble-imu-complementary-filter
     (cd application/ros2/humanoid && mm --with-deps)
     ```

   - 建一张地图。建图会清空目标文件，每张图都要用新的文件名：

     ```bash
     ros2 launch humanoid g1_rgbd_slam.launch.py database_path:=$HOME/maps/office.db
     ```

3. 启动运控板的 G1 服务，回到导航板执行：

   ```bash
   g1-agent setup
   ```

   照提示选运控板、大模型和地图，最后选“保存并启动”。第一次会下载约 1.3 GB 的语音模型。大模型要填 API Key，不配也能喊固定口令，但不能导航。

以后改配置，或者更新代码重新编译后，再执行一次 `g1-agent setup` 并保存。新开的终端找不到 `g1-agent` 时，重新登录，或者在 SDK 根目录执行 `source build/envsetup.sh`。

## 语音动作

1. 用手机或手柄让机器人在 LocoMode、MJLab、SONIC、SuperMimic 或 BFM-Zero 下站稳，然后释放控制权。
2. 在手机上点“授权语音动作”，或者在导航板执行 `g1-agent unlock`。
3. 说“小进小进”，再说“挥挥手”。

还可以说“握个手”“鼓掌”“来个飞吻”“律动一”，全部口令见[口令与策略](ADVANCED.md#口令与策略)。**“走路”和“慢走”会真的走动，先留出空间。**

## 地点导航

```bash
g1-agent nav up      # 启动导航，机器人不会走
g1-agent nav arm     # 授权，之后喊它就会走
g1-agent nav down    # 用完关掉，回到语音动作
```

1. 执行 `nav up`。第一次还没有地点，先[标地点](#标地点)。
2. 用手机让机器人进入常规运控（LocoMode）并站稳，释放控制权。
3. 人站到机器人旁边，执行 `nav arm`。
4. 说“小进小进”，再说“去会议室”。一次只说一个地点。

- 听懂“去哪里”要连互联网。断网时不能导航，但仍然可以喊停。
- 停稳后可以喊挥手、握手、鼓掌和飞吻，走路时不行。不用在手机上点“授权语音动作”。
- 有人用遥控接管，授权就作废。放开后要再执行一次 `nav arm`。

### 标地点

先执行 `nav up`，把机器人遥控到目标点站稳，再执行：

```bash
g1-agent place add 会议室            # 把现在站的位置记成“会议室”
g1-agent place add 会议室 --replace  # 改成现在的位置
g1-agent place list
g1-agent place rm 会议室
```

标完第一个地点，再执行一次 `nav up`。以后增删马上生效。

换地图时先 `nav down`，在 `g1-agent setup` 里选新地图，再 `nav up`。旧地点要重新标。

## 让它停下

| 方法 | 效果 |
| --- | --- |
| 说“停下” | 停止当前的动作或导航。等它回答了再说下一句 |
| 用手机或手柄接管 | 控制权立即交给人，授权作废 |
| `g1-agent disarm` | 停住并收回授权，仍可对话 |
| `g1-agent stop` | 停住并锁定。检查机器人后重新授权，导航时要先 `nav down` 再 `nav up` |
| 硬件急停 | **有危险时直接用它** |

喊停之后机器人还要一点时间才能站稳。靠近它之前，先看手机上的“正在收稳”已经消失。

## 遇到问题

| 现象 | 怎么办 |
| --- | --- |
| 喊了不走 | 执行 `g1-agent nav status`，它会说明原因和下一步 |
| 喊了不做动作 | 执行 `g1-agent status`，检查服务、密钥和授权 |
| 一直提示没有定位 | 把机器人遥控到建图时走过的地方 |
| 手机上显示导航已暂停 | 点“允许导航”，再执行 `nav arm` |
| 导航时做动作，中途喊停后不能授权 | 在手机上切回常规运控，再执行 `nav arm` |
| 运控板重启后连不上 | 再执行一次 `g1-agent setup` |
| 换大模型的密钥 | 执行 `g1-agent secret` |

导航日志在 `~/.local/state/g1-agent/nav/logs/`。在手机上看识别和回复，见[手机遥控](../../docs/phone_teleop.md)。

手动配置、限速、PC 仿真和开发说明见 [ADVANCED.md](ADVANCED.md)。
