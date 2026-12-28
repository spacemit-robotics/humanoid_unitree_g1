# G1 验证入口

所有离线测试使用模拟设备，不打开电机或 IMU 串口。
先按依赖顺序编译 motor、imu、whole_body、rl、humanoid_common、humanoid_unitree_g1。
在 SDK 根目录执行：

```bash
cmake -S application/native/humanoid_unitree_g1/tests -B output/build/g1_tests
cmake --build output/build/g1_tests -j4
ctest --test-dir output/build/g1_tests --output-on-failure
```

| 测试 | 内容 |
| --- | --- |
| hardware_mapping | 29 轴映射、耦合表列序、镜像、正反速度与力矩转换、IMU 变换 |
| coupling_commands | 独立三角平面公式与命令五字段比较 |
| pre_rl | 失能反馈、DAMP/HOME/ZERO 过渡与策略准备、悬垂脚踝 HOME 目标范围 |
| waist_damping | 用录制的腰部摆动数据检查电机阻尼命令、串口增益量化和异常速度保护 |
| rl_entry | 观测到目标、关节范围、腕部力矩与耦合指令回归 |

航空箱坐姿测试单独启用。在已构建 MuJoCo 的 x86 SDK 根目录执行：

```bash
source build/envsetup.sh
cmake -S application/native/humanoid_unitree_g1/tests -B output/build/g1_tests -DG1_TEST_SEAT=ON
cmake --build output/build/g1_tests --target test_g1_seat
ctest --test-dir output/build/g1_tests -R '^g1_seat$' --output-on-failure
```

同一目标还提供启动流程测试：

```bash
ctest --test-dir output/build/g1_tests -R '^g1_seat_startup$' --output-on-failure
```

| 测试 | 内容 |
| --- | --- |
| g1_seat | 加载坐姿场景，禁用执行器，仿真 300 秒，检查机器人在有人扶稳时能否停在座位上。不能说明掉电后可以独自坐稳 |
| g1_seat_startup | 加载 `config/g1.yaml` 和本地 stand 模型，用模拟反馈检查启动方式切换、阻尼、复位、起身、返座及中途打断，以及迟到或重复的按键请求、异常反馈和倾角保护 |

网页上的完整起坐操作需要另外启动三进程仿真检查。

耦合测试需要 `resources/kinematics/` 下配套 CSV；策略测试需要 `policy/` 下模型。
腰部测试同时加载 `g1_waist_triangles.csv`，独立计算三角平面及命令字段。
`tests/data/` 是确定性数值回归夹具，不是运行配置或机器标定参数。
`test_policy_target_limits.py` 检查 SONIC 推理线程避开中断核，以及 HOME 和 RL 策略按 `g1_hardware.yaml` 的
`position_limit` 限制关节目标。新增策略时须配置这项限制，否则实机上 whole_body 会拒绝执行超限指令。
只用于仿真的 `instinct_walk` 和 `instinct_tracker` 例外，不要给它们加限制，否则测试不通过，仿真动作也会改变。

```bash
python3 -B application/native/humanoid_unitree_g1/tests/test_gamepad_bindings.py
python3 -B application/native/humanoid_unitree_g1/tests/test_policy_target_limits.py
python3 -B application/native/humanoid_unitree_g1/tests/test_record_g1_calibration.py
python3 -B application/native/humanoid_unitree_g1/tests/audio/test_audio_assets.py
python3 -B -m unittest discover -s application/native/humanoid_unitree_g1/tests/launcher -p 'test_*.py'
```

其中 `test_action_previews.py` 对照实机菜单核验[动作预览清单](../docs/action_previews.md)，
检查仓库内的 MP4 文件是否完整、大小和 SHA-256 是否匹配、是否有未引用的视频。无需模型或 FFmpeg。

[策略仿真](policies/README.md) 验证公开模型、状态机与交接，
[启动器测试](launcher/README.md) 验证三进程生命周期和服务配置。
离线测试不能代替实机检查。接线、机械范围与承载需在实际硬件上单独确认。
