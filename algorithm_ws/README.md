2026-11-03 默认建图切换为 Cartographer；当前操作请参见 [Cartographer 建图接入](Cartographer建图接入.md)。以下保留原说明。

# H7 实车 SLAM / Nav2 源码工作空间

> 2026-10-30：统一平台已部署，新平台服务固定加载源码版，旧雷达、融合、里程计及算法启动入口已退役。当前服务、接口与命令见 [服务与网页接口](服务与网页接口.md)、[操作说明](操作说明.md) 与 [平台架构](PLATFORM.md)。下文为历史基线记录，其中旧工作空间启动、默认版本和回退方法不适用于当前独占部署。

当前开发板：`norco@10.10.24.126`；目录：`/home/norco/algorithm_ws`；ROS 2 Humble，Ubuntu 22.04，ARM64。

本次建立与原安装版对应、未修改算法的源码基线。源码已编译并完成二进制版与源码版的离线对比，实车静止输入检查已通过。实车定位初始位置尚未设置，运动路测尚未进行，因此默认启动仍选择原二进制版；可以通过下面的包装脚本明确选择源码版。

## 1. 固定版本与目录

| 项目 | 版本 | 固定提交 |
|---|---|---|
| Navigation2 | 1.1.20 | `a097086719c88f781aa59788eca29ac6ca5e56db` |
| SLAM Toolbox | 2.6.10 | `8293d21fe5c816d0405e0cc1f3eb46c70659c267` |

官方来源：

- https://github.com/ros-navigation/navigation2/tree/1.1.20
- https://github.com/SteveMacenski/slam_toolbox/tree/2.6.10

完整源码分别位于：

```text
/home/norco/algorithm_ws/src/navigation2
/home/norco/algorithm_ws/src/slam_toolbox
```

当前分支均为 `codex/h7-humble-baseline`。两者的工作区保持干净，未修改算法。

```text
/home/norco/algorithm_ws/
  src/                  官方源码
  build/                编译中间文件
  install/              按包隔离的安装目录，未使用 merge-install
  scripts/              编译、验证和环境切换脚本
  config/default_mode   默认选择，当前为 binary
  baseline/20261028_105821/
                        原包版本、参数、地图、脚本和服务配置快照
  artifacts/            官方源码归档、校验信息、固定回放输入和测试地图
  validation/           离线对比与实车静止检查结果
  logs/                 构建、验证和本次实车启动日志
  sources.lock.json     官方提交、源码树和归档 SHA256
  algorithm.repos       可供 vcs 导入的固定提交清单
```

原来的 `/home/norco/h7_mapping_ws` 继续保存实车参数、双雷达融合、启动文件和地图；本工作空间负责 SLAM、AMCL、Nav2 的算法源码。原 `/opt/ros/humble` 二进制安装保持可用。

## 2. 已完成的基线检查

1. 备份全部已安装包版本，以及原实车源码、参数、脚本、地图和相关 systemd 配置。
2. 固定对应官方提交。下载归档后，计算 Git 源码树并与官方提交的 tree 对比；两套源码完全一致。
3. `rosdep` 检查当前 21 个运行所需包及依赖，已有依赖齐备；无需系统升级。
4. Release 编译 21 个包成功，用时约 17 分 40 秒。构建中有 CMake 未使用变量等警告，没有失败包。
5. 核对 56 个消息、服务和 Action 源定义，与安装版内容一致。
6. 同一份约 90 秒历史转弯记录，分别向二进制版与源码版回放：899 帧扫描、2698 条里程计，均生成地图；两者占用点的位置一致，双向墙体距离中位数与 P95 均为 0。
7. AMCL / Nav2 隔离测试：map_server、amcl、controller_server、planner_server、bt_navigator、velocity_smoother 均 active，`ComputePathToPose` 成功，两个版本结果一致。
8. 核对 21 个包的实际前缀，并检查主要程序的 ELF 动态库。源码模式加载 `/home/norco/algorithm_ws/install/...`，二进制模式加载 `/opt/ros/humble`，没有缺失库。
9. 用户确认停车后恢复实车输入：两台雷达、C++ 点云融合、`/scan_merged`、原始编码器 `/odom` 和动态 TF 正常。12 秒检查得到约 120 帧 scan 与 121 条 odom；源码版 map_server、AMCL active，等待人工初始位置。

回放使用 ROS 域 91 / 92、仅本机通信，与实车域 0 隔离，没有发送 `NavigateToPose` 目标或运动指令。历史 NPZ 保留了扫描距离与里程计，但部分 LaserScan 元数据需重建；它不是原始 rosbag，也不是物理精度真值。AMCL / 规划检查使用真实保存地图上的合成静态扫描，仅验证软件集成。

证据：

```text
/home/norco/algorithm_ws/validation/acceptance.json
/home/norco/algorithm_ws/validation/slam_comparison.json
/home/norco/algorithm_ws/validation/binary/slam/replay_result.json
/home/norco/algorithm_ws/validation/source/slam/replay_result.json
/home/norco/algorithm_ws/validation/binary/nav/nav_result.json
/home/norco/algorithm_ws/validation/source/nav/nav_result.json
/home/norco/algorithm_ws/validation/overlay_source.json
/home/norco/algorithm_ws/validation/overlay_binary.json
/home/norco/algorithm_ws/validation/interfaces.json
/home/norco/algorithm_ws/validation/real_localization_source.json
```

## 3. 使用源码版，以及确认实际路径

在开发板 Bash 终端执行。包装脚本会清理旧 ROS 环境变量，再按顺序加载系统 ROS、选定算法版本、实车工程。避免在已经 source 多套工作空间的旧终端里直接叠加。

```bash
bash /home/norco/algorithm_ws/scripts/with_algorithm.sh source \
  ros2 pkg prefix nav2_amcl

bash /home/norco/algorithm_ws/scripts/with_algorithm.sh source \
  ros2 pkg prefix slam_toolbox
```

应分别返回：

```text
/home/norco/algorithm_ws/install/nav2_amcl
/home/norco/algorithm_ws/install/slam_toolbox
```

需要连续操作时，打开一个源码环境的交互终端：

```bash
bash /home/norco/algorithm_ws/scripts/with_algorithm.sh source bash --noprofile --norc
```

之后该终端内正常使用原实车脚本，例如：

```bash
# 只在停车时恢复缺失输入；保留当前选择的纯编码器里程计。
bash /home/norco/h7_mapping_ws/scripts/start_localization_inputs.sh

# 需要先停止现有建图 / 定位实例，不能重复启动。
bash /home/norco/h7_mapping_ws/scripts/start_localization.sh \
  /home/norco/h7_mapping_ws/maps/test05.yaml
```

AMCL 启动后，在另一个源码环境终端打开视图：

```bash
bash /home/norco/h7_mapping_ws/scripts/rviz_localization.sh
```

在 VNC 的 RViz2 中设置实际的 `2D Pose Estimate`，确认红色实时扫描与地图吻合，再检查并启动导航：

```bash
python3 /home/norco/h7_mapping_ws/scripts/verify_localization.py \
  --seconds 12 --require-pose

bash /home/norco/h7_mapping_ws/scripts/start_navigation.sh
```

当前本次会话已经恢复输入、启动源码版 AMCL 并打开开发板 RViz2；尚未设置初始位置时，不要重复运行启动命令。`map → odom` 在 AMCL 初始化后产生；当前没有这条 TF 不代表里程计 TF 中断。

现有 `start_mapping.sh` 包含融合和扫描启动，如果这些节点已经运行，会拒绝重复发布。需要切换建图模式时，先结束 AMCL 与导航；输入已经齐备的情况下，只启动 SLAM：

```bash
# 必须在现有定位/建图实例已停止后执行。
ros2 launch slam_toolbox online_async_launch.py \
  slam_params_file:=/home/norco/h7_mapping_ws/src/h7_lidar_mapping/config/slam.yaml \
  use_sim_time:=false
```

参数继续采用原实车配置：扫描高度 0.25～0.30 m，扫描范围 0.5～20 m，SLAM 最大使用距离 6 m。算法源码迁移没有调整这些值。

## 4. 修改、编译与回放

先在相应仓库建立自己的修改分支，例如：

```bash
git -C /home/norco/algorithm_ws/src/navigation2 switch -c codex/my-nav-change
```

修改后的统一构建入口：

```bash
bash /home/norco/algorithm_ws/scripts/build.sh \
  > /home/norco/algorithm_ws/logs/build_manual.log 2>&1
```

该入口按依赖顺序覆盖编译当前实车使用的 21 个包，采用 Release、双并发、关闭上游测试构建。这里的 21 个包不是整个 Navigation2 仓库的全部包；完整仓库源码已保留，未启用的规划器、控制器等不在当前编译目标中。

重新构建会使上一次离线通过标记失效。重新执行整套基线验证后，源码启动环境才重新放行：

```bash
bash /home/norco/algorithm_ws/scripts/run_validation.sh \
  > /home/norco/algorithm_ws/logs/validation_manual.log 2>&1
```

验证会覆盖 `validation/` 内同名结果，重要实验应先另存结果。域 91、92 应保持空闲；验证不会清除或覆盖实车地图，不会调用实车导航 Action。

当前公共接口没有修改。如以后改变 `nav2_msgs`、`nav2_core`、`nav2_util` 等公共消息、头文件或 ABI，必须重新检查所有直接和间接依赖，包含其他工作空间和新增插件。不能只加 `--allow-overriding` 就认为兼容；该选项只确认覆盖行为，不负责重建缺失的依赖。具体原则见 [colcon 覆盖说明](https://colcon.readthedocs.io/en/released/user/overriding-packages.html)。

`run_validation.sh` 中墙体差异阈值是基线回归阈值。后续有意改变算法时，应解释差异并补充对应验证，不应仅放宽阈值来获得通过。

## 5. 实车验收和默认版本

用户本次选择先完成源码工程，暂不设置实车初始位置，因此完整运动验收仍待进行。建议同一路线、同一地图、同一速度，依次检查：

1. 静止 30 秒，检查 `/odom`、`/scan_merged`、TF 是否连续。
2. 人工低速直线、转弯、整圈返回，比较扫描与地图的重影和位姿漂移。
3. AMCL 设置实际初始位姿后，验证移动中的持续定位。
4. 再由操作员发送一个短距离、空旷区域目标，比较到点误差、末端朝向和速度输出。
5. 记录地图、参数、源码提交、测试结果，确认通过后再更改默认版本。

实车验收通过后，可执行：

```bash
printf 'source\n' > /home/norco/algorithm_ws/config/default_mode
```

这只影响之后启动的进程；需要先正常结束旧的建图 / 定位 / 导航进程，再从新终端启动。修改文件不会把正在运行的二进制进程替换成源码进程。

## 6. 回退原二进制版

保持停车，正常取消导航、结束相关算法节点；然后在新终端使用：

```bash
printf 'binary\n' > /home/norco/algorithm_ws/config/default_mode

bash /home/norco/algorithm_ws/scripts/with_algorithm.sh binary \
  ros2 pkg prefix nav2_amcl
```

应返回 `/opt/ros/humble`。后续使用 `with_algorithm.sh binary ...` 启动相同的原实车脚本即可，不需要删除源码或卸载系统包。

如需连启动环境修改一起回退，原文件保存在：

```text
/home/norco/algorithm_ws/baseline/20261028_105821/env.sh.before_overlay
```

将其恢复到 `/home/norco/h7_mapping_ws/scripts/env.sh` 后从新终端启动。旧进程和已经污染的终端都不会自动切换版本。

## 7. 无显示器 VNC 修复记录

本次还修复了 VNC 黑屏：原 Xorg 使用 modesetting，HDMI 均断开时显示器数量为 0，直接读取开发板桌面的截图也是全黑。已安装 `xserver-xorg-video-dummy`，新增 `/etc/X11/xorg.conf.d/30-h7-headless.conf`，提供固定 1600×900 虚拟显示器，并重启图形服务与 VNC。桌面和 RViz2 已恢复，用户确认可见；重启图形服务后，实车扫描、里程计和 AMCL 检查仍通过。

配置和原文件备份在 `/home/norco/algorithm_ws/baseline/vnc_headless_20261028`。当前采用虚拟显示器，后续若需恢复 HDMI 实体桌面，应移出上述 `30-h7-headless.conf` 后重启图形服务和 VNC；原 modesetting 配置已保留。配置文件已持久保存，本次没有进行整机重启验收。

## 8. 后续双雷达 20 Hz 调整

已将原始点云与 C++ 融合、二维扫描提升至约 20 Hz。融合新增可配置的顺序处理方式，避免等待 10 Hz 里程计 TF 时跳过中间帧；逐点补偿保留。后续针对二维空帧增加了 100 ms 滑动采样窗，每 50 ms 更新，先在 0.25～0.30 m 高度下验证，再按用户要求将高度改为 0.28～0.33 m。详细配置、验证结果和回退方法见 [20Hz 融合说明](20Hz融合说明.md)。此调整位于实车 `h7_mapping_ws`，官方 SLAM / Nav2 源码保持原样。
