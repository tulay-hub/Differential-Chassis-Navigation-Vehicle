# 双 MID360 RViz 视图优化

日期：2026-10-22。当前版本已按用户要求完全移除 RViz 的 RobotModel/URDF 显示，改用闭合矩形线框。适用主控板 `/home/norco/car_controller`，操作电脑项目 `/home/tulay/桌面/car`。

## 已发现并处理的问题

- 原 TF 检查配置相机距离约 67.7 m，小车附近结构不易辨认；新增总览俯视与近车、三维预设。
- 原双雷达配置默认关闭右后雷达；新预设两路均默认开启。
- 原 TF 检查视图显示大量超声波、CAD 和轮子框架名称；总览默认隐藏 TF 诊断层，对齐模式仅关注车体和两个扫描框架。
- 主控板实际桌面为 1024×768；新窗口 980×680，默认隐藏右侧面板，为点云留出空间。
- 主控板无 HDMI 连接时，RandR 视频模式列表为空。旧配置和新配置均在 OGRE GL 插件构造阶段 SIGSEGV，已用 gdb 和 XRandR 查询确认。GLX 本身可用。

## 视图选择

在操作电脑执行，脚本使用已有 SSH 密钥，优先热点地址、其次有线地址，不保存任何密码：

```bash
# 周边总览，橙色左前 116、青色右后 197
bash /home/tulay/桌面/car/scripts/start_lidar_view.sh overview

# 近车俯视，对比两路重叠及传感器扫描坐标
bash /home/tulay/桌面/car/scripts/start_lidar_view.sh alignment

# 三维视角，按高度着色，固定 0～2 m 颜色范围
bash /home/tulay/桌面/car/scripts/start_lidar_view.sh height

# odom 参考系，观察地面参考下的数据
bash /home/tulay/桌面/car/scripts/start_lidar_view.sh odom
```

窗口打开在小车主控板的桌面 `:0`，通过现有远程桌面连接查看。它不是在操作电脑上运行 RViz。指定主控板地址可附加 `--host 192.168.30.66`。在主控板本机可执行：

```bash
python3 /home/norco/car_controller/scripts/start_lidar_view.py overview --local
```

本工具只启动 RViz，不启动第二份 Livox 驱动，不发送底盘运动、使能或清故障指令。视图只保留 MoveCamera、Select、FocusCamera、Measure 工具。切换模式时只关闭工具自己管理的 RViz；信号退出超过时限时只结束匹配专用节点名的旧进程。

## 显示参数

- 使用 `/livox/points_116`、`/livox/points_197`；Best Effort、Volatile、Keep Last 5，与现有传感器流匹配。
- 点大小 2 pixels，显示衰减时间 0.15 s，RViz 刷新上限 20 FPS；雷达发布频率仍为 10 Hz。
- 深色背景、0.5 m 网格、浅绿色底盘矩形线框、车体前/左/上坐标轴。线框为 LINE_STRIP 的 5 个顶点，最后一点闭合回起点。
- 总览、对齐、高度预设 Fixed Frame=base_footprint；odom 预设 Fixed Frame=odom。当前相机跟随 base_footprint，切换到 Saved Views 的 World origin 可用固定参考系的相机。
- Saved Views 包含总览俯视、近车俯视、三维周边和固定参考视角；需要时从 RViz Panels/Views 显示右侧视图面板。
- 高度着色仅改变颜色，不裁剪 ROS 点云，不代表已经生成障碍地图。

## 无显示器启动兼容

`scripts/start_lidar_view.py` 先读取 xrandr 的输出连接状态。无显示器连接时，编译 `scripts/native/rviz_no_randr.c` 到用户缓存，并只在它启动的 RViz 进程中通过 LD_PRELOAD 使用。兼容库仅让 Xlib 对 RANDR 扩展查询返回不可用，触发 OGRE 使用已有屏幕宽高的回退分支；GLX 和其他扩展继续正常查询。

兼容环境仅作用于 RViz，使用 Mesa llvmpipe。未改 `/etc/X11`、系统 GL 库、X 服务、雷达外参或里程计。无需重启远程桌面。

依据：[OGRE 1.12.1 GLX 模式枚举及无 RandR 回退源码](https://github.com/OGRECave/ogre/blob/v1.12.1/RenderSystems/GLSupport/src/GLX/OgreGLXGLSupport.cpp)、[Mesa 软件渲染环境变量](https://docs.mesa3d.org/envvars.html)。

## 真实数据检查图

`diagnostics/2026-10-22/lidar_view/real_cloud_views.png` 来自本次实际采样：左前 178793、右后 183373 个有限非零点，分别累计约 1 秒，并按当时 TF 转到 base_footprint。为方便观察，离线俯视图只显示高度 0.12～1.8 m，侧视只显示 |Y|<0.25 m，且做了绘图抽稀；原始 capture NPZ 及 ROS 实时流未被修改。

这张图是离线数据图，不是 RViz 窗口截图。部分远处结构存在双边，可能与外参、采样高度或不同表面回波有关；本次未实施精确外参标定，也未通过修改外参强行重叠点云。

## 文件

- `config/rviz/lidar_overview.rviz`
- `config/rviz/lidar_alignment.rviz`
- `config/rviz/lidar_height.rviz`
- `config/rviz/lidar_odom.rviz`
- `scripts/prepare_lidar_views.py`：生成以上预设，使用系统 Python 的 PyYAML。
- `scripts/start_lidar_view.py` / `.sh`：启动及切换工具。
- `scripts/native/rviz_no_randr.c`：进程内兼容库源代码，主控板首次使用通过 cc 编译，不需要更换系统库。

旧视图配置未覆盖。本地原配置备份、点云、调用栈、安装记录、验证 JSON 位于 `diagnostics/2026-10-22/lidar_view/`；主控板安装记录位于 `/home/norco/car_controller/logs/source_backups/lidar_views_20261022T142553/`。

## 最终验收

- 四种预设均成功启动；两路 PointCloud2 和 /chassis/outline 订阅存在，且没有 /robot_description 订阅；本轮启动日志未发现插件加载错误。
- 专用 RViz 节点未发布 cmd_vel、goal_pose、move_base_simple/goal、initialpose、clicked_point。
- RViz 开启期间 `/livox/points_116`：150 帧/15 秒，9.998 Hz，最大接收间隔 0.108 秒。
- RViz 开启期间 `/livox/points_197`：150 帧/15 秒，9.993 Hz，最大接收间隔 0.116 秒。
- 本轮原始/转发共匹配 270 对，零字节不一致；当前保留 overview 总览进程。
- 本次可用工具未提供远端 RViz 窗口截图。视觉检查采用真实点云离线图，运行验证采用 RViz 加载日志及 ROS 图；未将离线图声称为 RViz 截图。

## 矩形线框版本

用户要求不在 RViz 加载 URDF/STL，已在四种预设中移除 RobotModel，改为 Marker 显示。原有 robot_state_publisher 继续提供底盘、轮子和雷达 TF；RViz 不订阅其 robot_description，也不加载模型网格。

- 配置：`config/chassis_outline.json`。
- 发布节点：`scripts/chassis_outline.py`，节点名 tulay_chassis_outline，话题 `/chassis/outline`，类型 visualization_msgs/Marker。
- LINE_STRIP，5 个点闭合四条边，frame=base_footprint，frame_locked=true，绘制高度 0.025 m，线宽 0.015 m。
- 初始长 0.67836465 m、宽 0.54 m，中心 X=-0.014182325 m、Y=0。来自 CAD 底盘下部 z<=0.5 m 的网格外廓及轮组包络；未包含双臂和上层机构。该尺寸是 CAD 值，并非新的实车尺量。
- 本地和主控板 base_link.STL 的 SHA256 一致，当前 base_footprint→base_link 变换也已核对相同。
- 通过启动工具自动启动/复用线框节点。修改长宽后重新执行原启动命令即可更新；视图配置发生变化也会自动重载同名视图。
- 只需读取 JSON 即可显示，不会在运行时解析 URDF 或读取 STL。

替换前文件备份见主控板 `/home/norco/car_controller/logs/source_backups/lidar_outline_20261022T145402/`。外廓计算记录及四种视图检查见 diagnostics/2026-10-22/lidar_view/chassis_bounds.json、outline_installation.json、outline_views_validation.json。

线框版本验收：四种预设均确认没有 robot_description 订阅，Marker 为 5 点闭合 LINE_STRIP，长宽读回一致。RViz 开启期间两路点云各 150 帧/15 秒，均约 10 Hz。odom 模式启动阶段日志出现过一次等待 TF 的队列提示，本次保持总览模式；未将其描述为所有模式完全无丢帧。最终记录 outline_acceptance.json。
