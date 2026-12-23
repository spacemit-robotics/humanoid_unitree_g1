# 连续移动操作仿真（GR00T + SONIC v1.1）

在同一场景里可以遥控行走、播放动作、进入移动操作并连续下达指令。进入、换指令、停止、继续和退出
都保留仿真时间、机器人位置和物体状态。场景判定仅记日志，不会为下一条指令复位环境。

`vla_runtime` 将相机图像、本体状态和指令交给 GR00T N1.7。control 中的“移动操作”规划器
接收动作段，SONIC v1.1 解码身体动作，Dex3-1 执行手指目标。策略和规划器都仅在仿真下启用。
进程间的数据流和消息格式见 `humanoid_common` 的 README“大脑进程（vla_runtime）”。

以下命令在 SDK 根目录执行。

## 资源

| 路径（相对机型目录） | 内容 |
| --- | --- |
| `policy/sonic_v1_1/model_encoder_int8.onnx`、`model_decoder_int8.onnx` | SONIC v1.1 编码器和解码器，由 LocoManiLab 的 `external/g1_backend/checkpoints/sonic/v1_1/g1/` 中的模型做 INT8 动态量化得到，x86_64 和 K3 共用 |
| `policy/sonic/references/standing/` | 待命参考，与 SONIC 运控共用 |
| `policy/gr00t_n17/model.gguf`、`policy/gr00t_n17/mmproj.gguf` | GR00T N1.7 配套的两个文件，分别对应 `vla_runtime.model.assets` 和 `auxiliary` |

`download_models_g1.sh` 不下载这两套权重。单独准备 SONIC v1.1。在线推理还需将
[GR00T N1.7 G1 模型包](https://archive.spacemit.com/spacemit-ai/model_zoo/vla/GR00T-N1.7-LocoManiLab-G1-GGUF.tar.gz)
解压到运行 `vla_runtime` 的机型目录下的 `policy/`，保留包内的 `gr00t_n17/` 目录。
两个文件须来自同一包。旧版 `model/` 和 `auxiliary/` 目录不能直接使用。回放无需 GR00T 权重。

K3 上按 `components/model_zoo/vla/README.md` 安装配套的 `mtmd-vla.h`、`libsmt-vla.a`、`libmtmd.so` 和引擎依赖，
依次在 `components/model_zoo/vla`、`application/native/humanoid_common` 和机型目录执行 `mm`。
从旧版升级时一起更新运行库和机型配置。

## 场景

`run_g1.sh` 和 `run_driver_g1.sh` 用选项选择场景，场景决定可用的机器人模型和物体。平地场景随仓库提供。首次使用移动操作场景时，在 SDK 根目录执行：

```bash
bash application/native/humanoid_unitree_g1/scripts/download_scenes_g1.sh locomanilab
```

脚本校验并安装 LocoManiLab v1.0 的 50 个固定场景。离线安装时在命令末尾追加压缩包路径。
模型和场景分开下载，普通运控无需安装此包。

| 选项 | 场景文件 | 内容 |
| --- | --- | --- |
| `--dex3` | `resources/xml/scene_dex3.xml` | 平地，支持动态换手和头部相机 |
| `Tab` 选择办公室或 `--office` | `resources/xml/scene_office_manipulation.xml` | 两层办公室，带 Dex3-1、头部相机、可开合家具和桌面物体 |
| `--kitchen` | `resources/xml/scene_lml_ithor_kitchen_open_fridge_13.xml` | 厨房，任务为打开面前的冰箱门；机器人同上 |

其它任务按 `resources/scenes/locomanilab/manifest.json` 的 `xml` 文件名去掉 `scene_lml_` 和 `.xml`
选择，例如 `run_g1.sh --sim --lml=ithor_bedroom_open_drawer_329`。此选项只选择仿真环境，
指令应与当前环境匹配，网页不会根据指令自动换场景。清单中 `success_check` 为空的场景没有 SDK 自动成功判定。
Holodeck 117 省略了两幅仅限非商业使用的挂画，素材来源与授权见包内 `scenes/locomanilab/NOTICE.txt`。

装好场景包后，默认平地可以用 `Tab` 热切换到两层移动操作办公室。两者都用 1 ms 步长。
选择机器人能在两个场景中站稳的公共地面，避免站在墙体、家具和楼板边缘。场景加载期间原仿真继续，
若支撑面或机器人接触不兼容，仿真会保留原场景。退出移动操作并卸下灵巧手后可再切场景。
更换地图会初始化目标场景里的家具和物品。按 `Backspace` 会重置整场仿真。

带手的机器人模型是 `resources/xml/g1_29dof_dex3_rev_1_0.xml`：身体 29 个关节与
`g1_29dof_rev_1_0.xml` 相同，14 个手指关节在 `g1.yaml` 的 `robot_base.auxiliary_joints`
中声明，每只手按 Dex3 电机顺序排列（thumb_0、thumb_1、thumb_2、index_0、index_1、
middle_0、middle_1）。场景里没有手指执行器时这组配置不起作用。头部相机 `head_camera`
固定在躯干上，经 `simulation.mujoco.cameras` 发布为相机流 `ego_view`（320×240，20 fps）。

仿真加载场景时准备普通和带手两种物理模型，运行时只步进其中一个。平时使用原版假手和 29 个身体执行器。
进入移动操作时需站稳并留出双手空间，仿真切换到 43 个执行器，收到手指反馈后进入待命。
停止指令或改发新指令都保留 Dex3。退出时手指先回位，仍碰着物体时等待分离，再恢复原版质量、惯量和假手。
换手保留基座、身体关节、家具和物品的位姿、速度及仿真时间。默认平地本身没有灵巧手，可先切到办公室。

### 在两层办公室连续操作

首次下载后，从 SDK 根目录启动普通仿真。指令执行还需启动下文的大脑进程。

```bash
output/staging/bin/run_g1.sh --sim --no-tui
```

在 MuJoCo 窗口按 `Tab`，用方向键选择 `scene_office_manipulation.xml` 并按回车，等左上角显示
`Active`。热切换保留当前位置、朝向和运控。也可在启动时加 `--office`，出生点为一楼原点，面朝 +X。
正前方是三跑楼梯，左转面向茶水区，右转面向操作桌。
可先用遥控走近目标，停稳后在 SONIC v1.1 下进入移动操作。完成一项后退出，遥控走到下一处，
再次进入。换手和换令保留物体状态。上楼方向依次为 +X、−Y、−X，二楼地面高 4.62 m。

| 楼层和位置 | 物体与操作 | 可输入的指令示例 |
| --- | --- | --- |
| 一楼北侧，面向 +Y | 冰箱在 x=0，四抽屉柜在 x=−2.48 | `open the fridge door in front of you`、`open the drawer in front of you` |
| 一楼南侧，面向 −Y | x=−0.5 的桌上有盒装食品与篮子，x=−3 的桌上有杯子 | `put the boxed food in the basket` |
| 二楼南侧，面向 −Y | x=−0.5 是打开的笔记本电脑，x=−3 是书和篮子 | `close the laptop lid in front of you`、`pick up the book and place it in the basket` |
| 二楼北侧，面向 +Y | x=−0.5 是四层抽屉柜，可练习低位操作 | `open the lower drawer` |

坐标单位为米，表中给出物体位置。示例指令供在线推理使用，回放只按录制的动作执行。
组合场景不自动导航、传送或计算任务成功率。未安装场景包时，菜单和 `--office` 均使用普通办公室。

启动时，`scripts/prepare_office_scene.py` 以 `scene_office.xml` 为基础生成本地 MJCF，
复用原有楼板、楼梯、扶手和四张桌子。脚本从已安装的 LocoManiLab v1.0 场景中提取选中物体、
碰撞排除规则和资源引用。网格和纹理沿用场景包中的文件，评测的初始位姿和任务判定留在原场景。
装配只依赖 Python 标准库。工位位置在脚本的 `STATIONS` 中，墙面和隔断在 `office_interior.xml` 中。

### 从源码导出单个场景（可选）

开发时也可以用本地 LocoManiLab 导出，生成的文件不纳入 Git。未安装场景包时，
`--kitchen` 仍可使用以下命令生成的 `scene_kitchen.xml`。

```bash
# python 取能运行 LocoManiLab 仿真的环境（带该检出配套的 mujoco、robosuite 和 robocasa）
PYTHONNOUSERSITE=1 python -u application/native/humanoid_unitree_g1/scripts/export_kitchen_scene.py \
  --locomanilab /path/to/LocoManiLab
```

脚本默认导出任务 `IThorKitchenOpenFridge` 的 13 号场景，写出 `resources/xml/scene_kitchen.xml`
和 `resources/scenes/kitchen/`：

- 场景坐标系取该任务重置后机器人所在的位置和朝向，机器人从原点面向 +X 出生；
- 场景的碰撞 geom 放在分组 3，外观 geom 保持原分组，相机流只画分组 1 和 2；
- 物体的初始位置写入关键帧 `scene_init`；
- 任务的判定条件写入 `<custom>`：冰箱门开度不低于 0.5 并保持 1 s，初始开度 0.1。

厨房场景约 3000 个 geom，`g1.yaml` 的 `simulation.mujoco.scenes` 为它把仿真步长设为 2 ms。

## 运行

单机，使用回放的动作段（不加载 GR00T）：

```bash
run_g1.sh --sim --kitchen --no-tui                            # 终端 1
run_vla_g1.sh --replay chunks.npz --replay-latency 400          # 终端 2
```

`--replay` 的文件格式见 `humanoid_common` 的 README：每个数组是一个输出字段，这里是
`motion_token`（64 维）、`left_hand_joints`、`right_hand_joints`（各 7 维）。

加载 GR00T 推理时去掉 `--replay` 选项：

```bash
run_vla_g1.sh
```

K3 启动脚本默认设置 `GGML_SPACEMIT_BACKEND=1`，显式设置的环境变量优先。
在线模式加载双 GGUF 后，按 `vla_runtime.model.warmup` 做一次离线预热。
等日志出现 `vla runtime started` 再发令。预热结果会丢弃，不会传给 SONIC，也不计入动作段。

`components/model_zoo/vla` 的 GR00T 后端只在 K3 上运行，x86_64 上 `vla_runtime` 只支持
`--replay`。PC 运行仿真、K3 运行 control、HMI 和大脑进程时，按 README 的跨机方式配置 UDP，
并把 K3 上 `vla_runtime.camera.endpoint` 改为 PC 的地址；规划器与大脑进程在同一台机器上，
`state_endpoint` 和 `action_endpoint` 不用改。

## 网页操作

1. 打开[本机控制页](http://127.0.0.1:8766/)，接管控制。按正常流程进入 DAMP，选择“SONIC v1.1 运控”，
   经 HOME、ZERO 进入 RL。也可从兼容的站立策略在线切入。先结束正在执行的交互动作或步态规划器。
2. 点“进入移动操作”。状态变为“等待指令”，此时可一直站立等待，规划器不会自动发送第一条预设。
3. 点“走到冰箱前”“开冰箱”“关冰箱”“拉开抽屉”或“关抽屉”，也可输入指令并发送。中文预设
   转为配置里的英文提示词，其他文本直接交给模型，建议用英文，最多 255 字节。“等待动作”表示
   尚未收到可用的动作段，“执行中”表示已收到动作段。回放按文件顺序供给动作，无法验证语言理解。
4. 运行中直接发新指令即可替换旧指令。点“停止动作”会撤销动作，回到站立、手指松开，仍留在移动操作。
   点“继续”从当前观测重新发起上一条指令。抓取状态可能已改变。输入“停止”或“继续”也可执行对应操作。
   键盘焦点在输入框外时，按空格可以停止当前指令。
5. 点“退出移动操作”交还控制，可继续使用交互动作、SONIC 规划行走或通用步态摇杆，随时再次进入。
   控制权丢失也会停止指令规划器。

发出指令后 10 s（`first_chunk_timeout`）内没有可用的首段，或末段播完 0.5 s（`hold_timeout`）
后仍无新段，规划器进入失败状态并回到待命。检查大脑进程和连接后可重新进入。G1 使用 TCP 5580
传输图像、5581 传输状态与指令、5582 传输动作段，跨机配置时需同步对应两端。若只启动仿真，
网页可以进入待命，但不能执行指令。

SONIC v1.1 待命时每步运行编码器和解码器，GR00T 接管后只运行解码器。推理超过 20 ms 的期限并连续超时
后报 `policy/command_timeout`，进入 SAFETY。K3 上 GR00T 与 SONIC 共用内存带宽，模型用 INT8 版本，
推理使用 CPU 4–7；其他进程不要占用这四个核。

## 结果与日志

| 文件 | 所在进程 | 内容 |
| --- | --- | --- |
| `sim_scene_task.csv`、`events.log` 中的 `[scene_task]` | driver | 单任务厨房的冰箱门关节位置、开度、已保持时间和是否完成；完成时记录一行事件 |
| `control_latent_stream.csv` | control | 每采用一段动作的观测时刻、到达延迟、推理耗时和行数 |
| `control_aux_joint.csv` | control | 每个手指关节的位置、速度和目标位置 |
| `vla_chunks.csv` | vla_runtime | 每发布一段的帧时间、配对的状态时间、推理耗时和步数 |

自动化入口见 [策略仿真](../tests/policies/README.md) 的 `--scene` 和 `--vla-replay`。
