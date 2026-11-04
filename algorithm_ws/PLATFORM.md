# H7 统一算法与传感器平台

工程根目录为 `/home/norco/algorithm_ws`。`install/`、`build/`、`log/` 是构建产物；不在 `install/slam_toolbox` 下存放自定义源码。

## 模块边界

| 目录或包 | 单一职责 |
|---|---|
| `third_party/Livox-SDK2` | 雷达厂商 SDK，独立 CMake 构建至私有 vendor_install 前缀 |
| `src/drivers/livox_ros_driver2` | UDP 数据接收和 ROS 雷达消息输出 |
| `src/perception/h7_lidar_fusion_cpp` | 双雷达配对、外参、逐点补偿、滑窗和融合点云 |
| `src/perception/h7_scan_filter_cpp` | 可选独立扫描过滤器，默认链路未启用 |
| `src/chassis/h7_odometry` | 保留原编码器里程计语义、时间戳与 TF |
| `src/perception/h7_lidar_checks` | 只读输入与 TF 验证 |
| 系统 `pointcloud_to_laserscan` | 融合点云的高度切片、二维投影，继续使用已安装官方包 |
| `src/mapping/cartographer_ros` | 默认 Cartographer C++ 建图接口，复用已验证的系统核心库 |
| `src/slam_toolbox` | 原建图源码，保留作历史比较和回退 |
| `src/navigation2` | 官方 AMCL 与 Nav2 源码，不改算法 |
| `src/bringup/h7_platform_bringup` | 独立功能 launch、分目录参数和行为树 |
| `src/web/h7_telemetry` | 只读地图、扫描、TF、生命周期与健康状态缓存 |
| `src/web/h7_web_gateway` | 模式、任务、ROS action、进程管理和本机 socket，各自独立 Python 模块 |
| 现有 `/home/norco/car_controller` | 8080 HTTP、登录、网页、地图库和底盘 IPC，作为明确的外部适配层 |

SDK/驱动保留导入时的实车源码（包括原有补丁），文件哈希在 `deployment/platform/vendor.lock.json`。融合 C++ 与实际参数原样导入；仅将可选扫描过滤器拆成独立包。

## 数据链路

雷达 → SDK/ROS 驱动 → 两路原始 PointCloud2 → C++ 逐点融合 → /points_merged → 二维投影 → /scan_merged。

建图模式：/points_merged + /odom + odom TF → Cartographer 2D → /map、/map_metadata、map→odom。高度 0.28～0.33 m，建图距离 0.5～6 m；/scan_merged 保留给可视化、AMCL 和导航。

定位模式：地图服务器 + AMCL → map→odom；与建图互斥。

导航模式：AMCL + Nav2 → /cmd_vel_nav → velocity_smoother → /cmd_vel → 既有底盘 ROS 桥 → IPC → 电机服务。

浏览器 → 8080 HTTP 登录/权限检查 → `/run/h7-web-gateway/gateway.sock` → ROS 网关。网页地图与状态从独立遥测缓存读取。手动控制仍走现有底盘 IPC，运动授权协议不变。

`car-robot-description` 是唯一传感器外参与机器人模型来源，`h7-platform-odometry` 是选定里程计来源。平台不增加第二套 TF 或里程计。驱动、里程计、融合与扫描均由统一平台独立 systemd 单元管理，旧进程不得作为输入。

## 服务与网页

- `h7-platform.target`：完整部署入口，汇集现有底盘、模型、网页和新平台。
- `h7-platform.service`：网关及其按需启动的独立 ROS 子进程。
- `h7-platform-telemetry.service`：独立只读遥测。

平台服务启动后算法模式为 IDLE，基础传感器链路由目标单元自动启动。通过 `http://norco.local:8080` 的准备输入、开始建图、地图定位和导航按钮按需启动模块。启动导航节点不会自动发送运动目标。

保留原有 API：`/api/v1/inputs/start`、`/api/v1/mapping/*`、定位和导航接口及任务监督心跳，不新增第二套网页控制。网关状态增加 `platform` 字段，表明运行工程及源码模式。

地图目录 `data/maps` 是指向既有地图的兼容链接；网页 SQLite 地图库和任务数据库原位置保留，避免重复数据源。历史地图、标定和任务数据不随源码构建删除。

## 构建和运维

```bash
bash /home/norco/algorithm_ws/scripts/platform/build.sh
bash /home/norco/algorithm_ws/scripts/platform/install_services.sh
systemctl status h7-platform.service h7-platform-telemetry.service
journalctl -u h7-platform.service -f
```

SDK 构建不安装到 `/usr/local`，驱动明确链接私有 SDK。平台环境仅加载系统 ROS 和 algorithm_ws。Cartographer 与业务集成使用 `scripts/platform/build_mapping.sh`；新增模块使用 `scripts/platform/build.sh`；Nav2 和保留的旧 SLAM Toolbox 使用原 `scripts/build.sh`。

驱动、里程计、融合和扫描日志在各自 systemd journal；按需算法日志在 `logs/platform/{mapping,localization,navigation}.log`。网关只清理自己启动的算法进程，重启网关不关闭独立输入服务。服务重启撤销旧导航授权，不恢复旧运动任务。

首次迁移前核对网关无任务、底盘静止；保存旧服务状态和源文件。停止旧网关和遥测后启用新服务；已有网页会话和数据库保留。旧进程独占迁移后停用旧自动回退入口；原始代码、服务和启动脚本保存在 exclusive 迁移备份目录。

## 验证范围

需要通过：模块编译、私有 SDK 链接检查、旧网页客户端与新网关 RPC 兼容、重复实例拒绝、进程归属清理、隔离域合成点云融合及二维扫描、SLAM 回放、AMCL/Nav2 规划检查、在线只读状态检查。

合成输入只能在隔离 ROS 域和本机通信运行。隔离验证不验证物理精度或实际到点。保留现有导航参数；当前配置没有实时雷达障碍层，不能把本次服务集成视为新增避障能力。


2026-10-30 独占迁移：输入由 h7-platform-{lidar,odometry,fusion,scan}.service 管理。旧点云 frame 转发、旧里程计服务和手工雷达驱动退出。新增 /api/v1/inputs/stop 与 /api/v1/platform/idle；网关重启不重启输入。详见 服务与网页接口.md。
