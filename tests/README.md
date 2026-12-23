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
| waist_damping | 按录制时的腰部横滚、俯仰 KD（均为 2.4）复现历史力矩，用当前配置验证电机阻尼命令、串口增益量化和异常速度保护 |
| rl_entry | 观测到目标、关节范围、腕部力矩与耦合指令回归 |

航空箱坐姿测试单独启用。在已构建 MuJoCo 的 x86 SDK 根目录执行：

```bash
source build/envsetup.sh
cmake -S application/native/humanoid_unitree_g1/tests -B output/build/g1_tests -DG1_TEST_SEAT=ON
cmake --build output/build/g1_tests --target test_g1_seat
ctest --test-dir output/build/g1_tests -R '^g1_seat$' --output-on-failure
```

同一目标还提供 `ctest --test-dir output/build/g1_tests -R '^g1_seat_startup$' --output-on-failure`。该测试直接加载机型的 `config/g1.yaml`，用合成的实机反馈验证默认悬挂、掉电切换、阻尼锁定、起身和显式返座的目标连续性、中断及恢复悬挂流程。退出 RL 后还会验证策略重新加载期间拒绝复位、就绪后允许重新请求。测试使用本地 stand 模型，不打开设备。

`g1_seat_startup` 还验证后倾时能从掉电进入手动阻尼、复位与起身分别判断、复位从实测髋角和零刚度开始，以及手动阻尼与中断起身时各自的倾角保护。被拒绝的上电请求在持续按键、仅更新传感器、HMI 超时清零后重连三种情况下均须保持掉电，松键后可重新请求。
此外覆盖了非零键穿插、松键后迟到的上电、复位和起身请求、同批取消先到、过期松键和序号回绕，以及关节数不符、非有限关节值、传感器故障、反馈过期和时间戳停滞。

`g1_seat` 加载真实场景和初始关节配置，检查箱高 370 mm，禁用执行器并保留模拟人工扶正的躯干约束，仿真 300 秒。此项只验证等待接管时的姿态，不能证明卸力后能独自坐稳。前 5 秒用于自然沉降，之后每 100 步测量骨盆相对座面的漂移、倾角和速度。世界坐标仅用于此离线检查，运行时按钮与控制器不依赖这些坐标。网页切换阻尼、复位及起坐需另用三进程仿真验证。

耦合测试需要 `resources/kinematics/` 下配套 CSV；策略测试需要 `policy/` 下模型。
腰部测试同时加载 `g1_waist_triangles.csv`，独立计算三角平面及命令字段。
`tests/data/` 是确定性数值回归夹具，不是运行配置或机器标定参数。
`test_policy_target_limits.py` 检查 SONIC 推理线程避开中断核，以及每个 RL 策略和 HOME 都按 `g1_hardware.yaml` 的
`position_limit` 截幅关节目标；缺少截幅的策略在实机上会被 whole_body 整条拒收。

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
实机接线、机械范围与承载测试需在实际硬件上单独进行。
