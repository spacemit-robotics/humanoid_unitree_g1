# G1 动作预览

网页和 Android App 共用 G1 仓库中的[动作清单](../resources/action_previews/manifest.json)
和 [MP4 视频](../resources/action_previews/clips/)。同步代码后，PC 仿真和实机的 HMI 都从
本机的 `resources/action_previews/` 读取资源。无需单独下载或安装视频，APK 内也不存放视频。

[机型配置](../config/g1.yaml) 的 `operator_service.action_preview_root` 相对于
`robot_base.robot_dir`。目前覆盖 SONIC、SuperMimic 和 BFM-Zero 的实机交互动作。
仿真专属动作和由规划器执行的“遥操”没有样片。点预览只播放视频，实际动作需要另外点击播放。

## 更新仓库里的预览

下方的批量和单独录制工具都会生成 `<策略名>.<动作键>.json` 及 MP4 文件。
JSON 中 `clip` 可引用其他动作的视频，`source` 说明轨迹来源。页面上的名称随实时菜单更新。
选好样片后，从 SDK 根目录运行清单生成工具。工具需要 Python 3 和 ffprobe，输出目录须尚未创建。

```bash
g1=application/native/humanoid_unitree_g1
python3 "$g1/scripts/g1_action_previews.py" temp/g1-previews/g1 temp/g1-previews/full
```

只补录个别动作时，用 `--base` 带上已有清单，保留未变的动作。删除动作时使用上面的全量生成方式。

```bash
python3 "$g1/scripts/g1_action_previews.py" temp/g1-previews/changes temp/g1-previews/updated \
    --base "$g1/resources/action_previews/manifest.json"
```

两种方式都会输出完整的 `manifest.json` 和 `clips/`。视频按 SHA-256 命名，相同内容只保留一份。
检查样片后，将所选输出目录的内容同步到 `resources/action_previews/`，移除已无引用的旧视频。
运行下面的检查，再将菜单、清单和对应 MP4 一起提交。原始仿真记录和中间文件留在工作区外层的
`temp/`。只更新预览资源时，刷新网页或重新连接即可。

```bash
python3 -B application/native/humanoid_unitree_g1/tests/launcher/test_action_previews.py
```

## 批量生成实机菜单预览

准备本仓库的配置、模型和动作资产，以及 MuJoCo、NumPy、SciPy、PyYAML 和 FFmpeg
（libx264）。在 SDK 根目录运行以下命令，两个输入目录替换为本地路径。输出目录须尚未创建。

```bash
source build/envsetup.sh
MUJOCO_GL=egl python3 application/native/humanoid_unitree_g1/scripts/render_g1_catalog.py \
    --bfm-traces /path/to/reviewed-bfm-poses \
    --sonic-examples /path/to/gear_sonic_deploy/reference/example \
    --output temp/g1-previews/g1
```

- 读取 `g1.yaml` 实机开放的交互动作。SuperMimic 使用 NPZ 参考轨迹。SONIC 按关节映射
  还原 CSV，采样率、关节和基座朝向逐帧匹配时共用对应的 SuperMimic 视频。其余动作优先从
  原始示例的同一轨迹读取基座位置，省略示例目录或无匹配记录时按脚底支撑估计位移。
- BFM-Zero 的策略编码不含可直接播放的关节序列。`--bfm-traces` 需提供逐项核对过的
  `<动作键>.npz`，包含标量字符串 `key`、采样率 `fps` 和形状为 `[帧数, 36]` 的 `qpos`。
  每帧依次为基座 xyz（米）、四元数 wxyz、G1 MJCF 顺序的 29 个关节角（弧度）。
  可使用下方录制工具的 `trajectory()` 按交互状态裁出这些姿态。
- 工具只做姿态回放和渲染，不启动运控或推理。核对动作名、脚底高度和成片后，
  按上节步骤生成清单和去重后的视频目录。

## 单独录制闭环仿真样片

在已构建 G1 PC 仿真、备齐相应策略资产的 SDK 根目录运行。Python 环境需提供
MuJoCo、NumPy、SciPy 和 PyYAML，另需 FFmpeg（libx264）。可用 `G1_CONFIG` 指定
PC 仿真配置，例如使用本机支持的 SONIC 解码器。每次指定一个策略和一个或多个会自行结束的动作。

```bash
source build/envsetup.sh
MUJOCO_GL=egl python3 application/native/humanoid_unitree_g1/scripts/render_g1_preview.py \
    bfm_zero dance1_subject2_2877 dance2_subject4_700 --output temp/g1-previews/changes
```

工具调用 G1 的 `tests/policies/test_runtime.py`，使用隔离的 MuJoCo 仿真和本地操作服务。
录制成功后，工具读取 `simulation_state.csv` 的 `interaction_phase`，从本次动作首次进入
`BLEND_IN`、`PLAYING` 或 `HOLDING` 开始，截到随后首次 `FINISHED`，再保留最多
0.75 秒仿真时间的收尾。工具按仿真时间采样，输出 360×360、20 fps、无声 H.264 视频。
两种工具均保持固定缩放，长距离移动时镜头平滑跟随。

若只调整镜头或压缩参数，可在原命令后追加 `--reuse <上次打印的仿真输出目录>`。
策略与动作顺序须一致。缺少 `interaction_phase` 列的旧记录需要去掉 `--reuse` 重新录制。
用 `--output` 指定独立目录，避免覆盖多个动作共用的视频。
