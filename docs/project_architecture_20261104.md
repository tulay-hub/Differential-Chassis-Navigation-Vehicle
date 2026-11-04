# 灵心 tulay 导航底盘：当前项目结构、技术链路与功能清单

核对日期：2026-11-04。依据本地工程、主控板安装源码与配置、systemd、ROS 2 图、8 秒只读话题采样，以及运行节点的 GetParameters 查询。本次只新增文档与核验记录，没有修改远程配置、重启服务或发送运动指令。运行状态、IP、频率和参数均是本次检查的时间点结果，不代表永久值，也不等于完整实车自主导航验收。

## 1. 当前系统定位与状态

系统是单车双轮差速移动底盘平台，具备网页手动遥控、编码器到点、双 MID360 点云处理、Cartographer 建图、AMCL 定位、Nav2 地图导航、多点任务及记录、局域网访问和自定义 API。

| 项目 | 本次确认结果 |
|---|---|
| 主控板设备树型号 | EMB-3582-V11 |
| CPU 架构 / 系统 | aarch64 / Ubuntu 22.04.5 LTS，Linux 5.10.226 |
| Python / ROS | Python 3.10.12；ROS 2 Humble，`/opt/ros/humble` |
| 网页/API 标识 | 灵心 tulay；API v1.0.0 |
| 算法平台标识 | `algorithm_ws`，release 字段 2026.10.30，source 模式 |
| 网关状态 | NAVIGATION_READY，活动地图 test1103v2 · revision 1，检查时无活动任务 |
| 导航就绪检查 | 输入、地图、定位初始化/收敛、导航节点、控制来源检查通过；can_send_goal=true |
| 底盘状态 | DISABLED，owner=null；本次审计不主动使能 |
| 实测频率 | `/odom` 约 10.00 Hz，`/scan_merged` 约 19.94 Hz；依据本次短时采样 |

## 2. 三个工程根目录与职责

| 位置 | 职责与使用边界 |
|---|---|
| 操作电脑 `/home/tulay/桌面/car` | 本地开发源码、网页、测试和资料；已按2026-11-04实机快照同步，旧候选独立备份 |
| 小车 `/home/norco/car_controller` | 底盘控制、485 驱动、网页 HTTP/API、数据持久化、兼容网关代码及检修脚本 |
| 小车 `/home/norco/algorithm_ws` | 当前实际算法工作空间；双雷达、原始里程计节点、只读遥测、网关、Cartographer、AMCL、Nav2 及统一启动配置 |

**当前实际导航网关源码在 algorithm_ws/src/web/h7_web_gateway/h7_web_gateway/。** 本地已建立相同的algorithm_ws源码镜像；car_base同名文件保留实机兼容副本的原有分工，不应互相覆盖。同步基线和哈希见LOCAL_BASELINE.md。

### 2.1 本地 car 与小车 car_controller 的主体结构

```text
car/                                      小车侧对应 car_controller/
├── algorithm_ws/                        新同步的实际算法工作空间源码
├── robot_snapshots/                     源码压缩快照、manifest和校验结果
├── local_backups/                       同步前本地代码与未部署候选
├── LOCAL_BASELINE.md                    当前本地基线入口
├── car_base/
│   ├── model.py                          差速运动学、符号映射、编码器积分
│   ├── controller.py                     状态机、控制权、速度斜坡、停车与故障保护
│   ├── hardware.py                       ZLAC 硬件适配；另有 SimulatedHardware
│   ├── ipc.py                            本地 Unix Socket JSON RPC
│   ├── ros_bridge.py                     ROS 速度入口、轮式里程计/状态/关节发布
│   ├── web_server.py                     HTTP 服务、认证、手动许可、状态流与路由
│   ├── api_contract.py / api_client.py    OpenAPI、能力说明、Python 客户端
│   ├── point_goal.py / route_goal.py      编码器局部到点、路线与循环
│   ├── map_store.py                      地图版本、点位、任务、重名与并发编辑
│   ├── mapping_capture.py / ros_map_import.py
│   │                                     停止建图后的快照保存、ROS 地图导入
│   ├── navigation_data.py                读取 ROS 遥测快照，不直接运行 ROS
│   ├── h7_gateway_*.py                   网关相关镜像/兼容实现，注意与实机区分
│   ├── h7_ros_adapter.py                 ROS Action / Service 适配
│   ├── h7_motion_interlock.py            网页、网关、ROS 桥共用的速度授权
│   ├── h7_process_manager.py / h7_system_services.py
│   │                                     受管理进程与服务操作
│   ├── task_steps.py                     到点定时等待、人工继续步骤参数
│   └── network_status.py / wifi.py / transport.py / operator.py / cli.py
├── web/
│   ├── index.html / style.css            页面、品牌、浅色默认主题
│   ├── app.js                           登录、遥控、网络和页面交互
│   ├── telemetry.js / console.js         SSE/状态、地图画布、车体轨迹与电量
│   ├── navigation.js                    局部到点与任务交互
│   ├── h7_gateway_ui.js                  建图、定位、地图导航就绪与操作
│   ├── map_manager.js                   地图、共享点位与导航任务编辑
│   └── task_log.js                      导航记录、事件及停止原因弹窗
├── config/                              底盘几何、限速、网页运动/地图/网络配置
├── scripts/                             启动、点动、485 只读探测、预检与观察工具
├── deployment/                          systemd、网络与历史安装配置
├── models/h7_10/                        URDF、模型与导航描述
├── integration/encoder_imu_fusion/       保留的编码器/IMU 融合方案；当前未启用
├── tests/                               Python 单元/集成测试与 Node .cjs 前端检查
├── diagnostics/                         按日期保存的诊断、候选、哈希与验收结果
├── docs/ / examples/ / dist/            文档、SDK 示例、历史分发包
├── Joystick_Controller/                 外部参考项目，非当前主运行栈
├── Poseidon M8S 单电池版本/              外部产品资料与界面/功能参考
└── 电机/驱动器/主板手册、原始 CAD/URDF    硬件参考资料
```

### 2.2 小车当前 algorithm_ws 结构

```text
/home/norco/algorithm_ws/
├── src/
│   ├── chassis/h7_odometry/              raw_encoder_odom：/wheel/odom → /odom + TF
│   ├── drivers/livox_ros_driver2/         MID360 驱动
│   ├── perception/
│   │   ├── h7_lidar_fusion_cpp/           C++ 双雷达同步、变换、逐点补偿与滤波
│   │   ├── h7_lidar_checks/              雷达/TF/时间和输入预检
│   │   └── h7_scan_filter_cpp/           扫描过滤组件，存在源码，当前图未见启用
│   ├── mapping/cartographer_ros/         Cartographer ROS 接入及占据栅格输出
│   ├── slam_toolbox/                     保留/可选建图实现，当前 launch 选 Cartographer
│   ├── navigation2/                      Nav2、AMCL、规划/控制/平滑等源码
│   ├── web/h7_web_gateway/               实际运行的导航业务网关与 ROS 适配
│   ├── web/h7_telemetry/                 只读 ROS 地图/位姿/扫描快照桥
│   └── bringup/h7_platform_bringup/
│       ├── launch/                      mapping/localization/navigation 等 launch
│       ├── config/lidar/                MID360 网络配置
│       ├── config/fusion/fusion.yaml    双雷达补偿与滤波参数
│       ├── config/scan/scan.yaml        点云 → LaserScan
│       ├── config/mapping/              Cartographer Lua、保留的 slam.yaml、RViz
│       ├── config/localization/         AMCL 与 map_server
│       ├── config/navigation/           Nav2 控制器、规划器、代价地图等
│       ├── config/web/                  只读遥测输入映射
│       ├── config/transport/fastdds.xml  当前 DDS 传输配置
│       └── behavior_trees/              Nav2 行为树
├── scripts/platform/                    env.sh、gateway.sh、component.sh、启动预检
├── build/ / install/ / log/              colcon 构建、安装和构建日志
├── logs/platform/                       导航、定位、建图等运行日志
├── data/maps/                           指向 /home/norco/h7_mapping_ws/maps 的链接
├── tests/ / validation/ / artifacts/     算法侧测试和验收资料
├── bags/                                录制数据目录
└── sources.lock.json / algorithm.repos / baseline* / deployment/ / 文档
```

## 3. 技术栈

| 层 | 实际采用 |
|---|---|
| 前端 | 原生 HTML5、CSS、JavaScript，DOM、SVG、Canvas；无前端构建框架依赖 |
| 界面 | 灵心 tulay 品牌、浅色默认主题、深色切换、侧栏工作区、响应式卡片与地图画布 |
| HTTP 后端 | Python `ThreadingHTTPServer` / `BaseHTTPRequestHandler`，JSON 请求响应 |
| 实时状态 | SSE / EventSource；地图与扫描另做有界低频读取；手动指令独立 HTTP 心跳 |
| 数据存储 | SQLite、JSON 配置、PNG/PGM/YAML 地图文件 |
| 认证 | PBKDF2-HMAC-SHA256、随机会话 Cookie、CSRF、来源检查；当前非完整多角色 RBAC |
| 进程间通信 | Unix Domain Socket + 按行 JSON RPC；只读 JSON 快照；文件锁与原子替换 |
| ROS | ROS 2 Humble、rclpy、rclcpp、tf2、Lifecycle、Action、Service |
| C++ 雷达处理 | C++17、Eigen3、tf2、sensor_msgs，ament_cmake/colcon |
| 雷达驱动 | livox_ros_driver2；硬件 UDP 输入 |
| 建图/定位/导航 | Cartographer 2D / AMCL / Nav2 |
| 通信中间件 | Fast DDS：当前配置 SHM 16 MiB、UDP 接收缓冲 4 MiB、异步发布；不要套用旧转发器的 8 MiB 参数 |
| 部署与运维 | systemd、ROS launch、Bash、SSH、Avahi/mDNS；固定入口和外接路由器 LAN |
| 开发验证 | Python unittest、模拟硬件/临时 SQLite、Node .cjs、源码/哈希/服务/ROS 只读检查 |

## 4. 底盘与运动学

| 项目 | 当前设置 |
|---|---|
| 驱动适配 | ZLAC8015D V4 协议系列双轮控制器；轮毂电机资料保存在本地 |
| 主控到驱动器 | RS485 / Modbus RTU；`/dev/ttyVIZ1`；115200 baud；站号 1 |
| 编码器 | 每轮每圈 16384 计数 |
| 轮径 / 轮距 | 左右轮径 0.1653 m；轮距 0.434 m |
| 方向映射 | 左通道原始正值前进；右通道原始负值前进 |
| 主机控制循环 | 10 Hz |
| 底盘软件上限 | 0.30 m/s；0.80 rad/s；单轮 40 RPM；组合指令受各项共同限幅 |
| 基础轮加速 / 减速上限 | 20 / 30 RPM/s |
| 网页低 / 中 / 高档 | 0.03 / 0.13 / 0.25 m/s；0.12 / 0.40 / 0.70 rad/s |
| 网页编码器到点 | 单段最多 5 m；位置容差 0.02 m；仅局部编码器坐标 |
| 底盘指令超时 / 驱动器看门狗 | 300 ms / 500 ms；ROS 速度入口自身新鲜度为 200 ms |
| 几何标定状态 | mapping_confirmed=true；geometry_ground_calibrated=false，尚未完成落地精确标定 |

差速运动学：`vL = v - ωB/2`，`vR = v + ωB/2`，`RPM = 60v/(πD)`。编码器增量先做 32 位回绕与跳变检查，再经左右符号映射计算左右轮位移；车体位移 `ds=(dL+dR)/2`，航向增量 `dθ=(dR-dL)/B`，使用圆弧积分更新 X/Y/Yaw。设置小容差不等于获得同等级地面定位精度。

## 5. 三条运动控制链路

### 5.1 手动遥控

```mermaid
flowchart LR
  B[浏览器按钮/键盘/定时遥控] -->|HTTP JSON + 会话/许可/序号| W[web_server.py]
  W -->|本机 JSON RPC| C[底盘 controller.py]
  C --> H[hardware.py + Modbus RTU]
  H --> D[ZLAC 双轮驱动器]
  D --> M[左右轮]
  D -->|编码器/轮速/电压/故障| C
```

网页手动控制直接使用底盘 IPC。按住许可约 250 ms，通过独立指令续期；支持有序序号、短期许可恢复、松键/失焦释放、方向变化即时发送、手动退出转弯制动。明确停止、软件急停、故障和他源占用不允许自动抢占或恢复。

### 5.2 手动里的编码器到点

浏览器局部目标 → point_goal/route_goal → 编码器误差闭环与路径前视/角速度阻尼 → 同一底盘 IPC → RS485。可以按较小转角选择前进或倒车，支持单点/路线和局部监督。此模式不要求地图对齐，不读取地图障碍物；5 m 单段限制与地图 Nav2 任务是两套限制。

### 5.3 地图导航

```mermaid
flowchart TD
  UI[网页地图目标/保存任务] --> API[Web API + 会话/任务监督]
  API -->|gateway.sock JSON RPC| GW[h7_web_gateway]
  GW -->|NavigateToPose Action| BT[Nav2 BT Navigator]
  BT --> P[NavFn A* 全局路径]
  P --> R[RPP 路径跟踪]
  R -->|/cmd_vel_nav| S[Velocity Smoother 20 Hz]
  S -->|/cmd_vel| RB[norco_car_base_bridge]
  GW --> I[MotionInterlock 授权]
  I --> RB
  RB -->|本地 IPC| BC[底盘状态机与轮速斜坡]
  BC --> RTU[RS485 / ZLAC / 双轮]
```

三条链路共用同一个底盘串口进程和控制权体系，不同时独立打开电机串口。

## 6. 雷达与环境感知

硬件为左前、右后两台 Livox MID360，IP 为 192.168.1.116 / 192.168.1.197。主控雷达网口为 eth2 / 192.168.1.50。

```text
两台 MID360
→ livox_ros_driver2
→ /livox/lidar_192_168_1_116 和 /livox/lidar_192_168_1_197
→ dual_lidar_fusion（双流配对、TF 外参、基于 odom 的逐点运动补偿）
→ 自车过滤、量程过滤、体素下采样
├─ /points_merged：主融合点云
├─ /points_obstacles：按高度筛选的障碍候选点云，当前未订入 Nav2
└─ /h7_mapping/diagnostics：处理诊断

/points_merged → pointcloud_to_laserscan → /scan_merged
```

主要配置：20 Hz 输出目标、配对时间差 20 ms、100 ms 滚动积累、体素 3 cm、量程 0.5–20 m。逐点补偿利用 `odom` 动态 TF，不能把它描述为 IMU 与编码器状态估计融合。

`/scan_merged` 取高度 0.28–0.33 m 的水平切片，角分辨率 0.5°、360°范围；本次实测约 19.94 Hz。AMCL 与网页显示都订阅它。网页 `/api/v1/navigation/pointcloud` 虽保留 pointcloud 名称，当前显示源实际是该 LaserScan 的投影与降采样，不直接传输完整双雷达三维点云。

两台雷达的 IMU 话题均存在，但本次 ROS 图未见订阅者。

## 7. 里程计与 TF

### 7.1 当前里程计来源

```text
驱动器编码器 → controller.py 的差速积分
→ norco_car_base_bridge 发布 /wheel/odom
→ raw_encoder_odom 过滤不合法/重复/倒退时间戳
→ /odom + odom → base_footprint
```

实机底盘 ROS 桥读取 `/home/norco/encoder_imu_fusion/config/base_controller_encoder.json`，其中 `odom_topic=/wheel/odom`、`publish_tf=false`。旧主配置里的 `/odom` 与 publish_tf=true 不能代表该进程当前启动方式。

当前 `/odom` 唯一发布者为 raw_encoder_odom，约 10 Hz。编码器/IMU EKF 方案仍有配置和服务，但服务未启用；`/fusion/status` 本次只有订阅者、无发布者。激光匹配对地图位姿的修正在 `map → odom`，不回写原始编码器 `/odom`。

### 7.2 TF 树

```text
map
└── odom                                  定位时 AMCL；建图时 Cartographer，按模式互斥
    └── base_footprint                    raw_encoder_odom 动态发布
        └── base_link                     robot_state_publisher 固定 CAD 偏移
            ├── L-name-DLL                L-DLL 驱动轮关节，随编码器转动
            ├── R-name-DLL                R-DLL 驱动轮关节，随编码器转动
            ├── lidar_front_left_link → lidar_front_left_scan
            ├── lidar_rear_right_link → lidar_rear_right_scan
            └── 六个 ultrasonic_*_link → ultrasonic_*_range
```

map 是地图参考系；odom 是连续局部里程计参考系；车动时 odom→base_footprint 变化，map→odom 随定位修正变化。车体到传感器的外参应固定，但传感器在地图中的位姿会随车变化。驱动轮关节 TF 会旋转。

`base_footprint → base_link` 固定平移约 `[0.466894, 0.025, 0.05015] m`，因为原 CAD 原点不在差速轴中点的地面投影。网页车体图标使用 0.70×0.55 m；Nav2 footprint 为 0.72×0.55 m；CAD 轮廓还保留另一组值。这些尺寸的用途不同，仍建议统一实测车体、碰撞包络与图标说明。

## 8. 建图、保存与定位算法

### 8.1 Cartographer 2D 建图

当前 mapping.launch.py 实际启动 `cartographer_ros/cartographer_node` 和 occupancy_grid_node。输入为已补偿 `/points_merged` 与 `/odom`，不是直接对网页点图截图。

配置启用 2D trajectory builder、相关性扫描匹配、Ceres 扫描匹配、子图及后端位姿图优化；use_odometry=true、use_imu_data=false；5 cm 栅格；建图保留 0.28–0.33 m 高度、0.5–6 m 量程。输出 `/map` 及 map→odom。SLAM Toolbox 2.6.10 源码保留，但当前建图 launch 未选择它。

流程：准备输入 → 开始建图 → 手动移动采集 → 固定地图快照 → 停止建图 → 命名保存。保留完整快照使停止建图后仍可保存；地图版本与文件身份需要匹配后再定位导航。

### 8.2 AMCL 旧地图定位

加载已保存 YAML → map_server 发布 `/map` → AMCL 订阅 `/scan_merged`，通过 odom TF 获取运动关系 → 粒子滤波与 likelihood_field 传感器模型 → `/amcl_pose` 与 map→odom。

配置为 DifferentialMotionModel、500–2000 粒子、最多90条束、量程0.5–20 m。网页支持初始位姿、全局重定位、静止更新与实车位姿确认。首次加载该地图/定位实例需完成初始化与核对，同一定位实例内任务切换保留人工确认；数据失鲜仍会阻止执行。重新加载地图、重启定位或网关后，状态须按新实例恢复，不能只靠背景图判断导航就绪。

## 9. 当前 Nav2 算法与参数

| 功能 | 具体实现 |
|---|---|
| 行为协调 | BT Navigator；PipelineSequence；约1 Hz重新规划并跟踪 |
| 全局路径规划 | nav2_navfn_planner/NavfnPlanner，use_astar=true，allow_unknown=false |
| 固定朝向目标 | GridBased + goal_checker |
| 不指定朝向目标 | PositionOnlyGridBased + position_only_goal_checker；单独行为树，末端朝向宽容差 |
| 路径跟踪 | RegulatedPurePursuitController，前视距离0.4 m，曲率/代价/接近目标调速 |
| 速度平滑 | nav2_velocity_smoother，20 Hz，OPEN_LOOP |
| 进展判定 | PoseProgressChecker；平移5 cm或转角0.10 rad更新进展；20 s无进展限制 |
| 网关进展判定 | 目标距离进展与新鲜位姿净转角；单点总超时继续有效 |
| 任务调度 | 业务网关逐个调用 NavigateToPose；非直接使用 FollowWaypoints 调度全部业务步骤 |

运行参数只读查询确认：

| 参数 | 当前值 |
|---|---:|
| 控制器频率 | 配置10 Hz |
| 巡航线速度 | 0.15 m/s |
| 原地转向目标速度 | 0.25 rad/s |
| 平滑器最大线/角速度 | 0.15 m/s / 0.35 rad/s |
| RPP / 平滑器角加速度 | 0.60 rad/s² / 0.60 rad/s² |
| 平滑器线加速度 | 0.10 m/s² |
| 固定朝向/位置目标位置容差 | 最新复核两者均0.02 m（2 cm），配置与运行值一致；此前曾采到0.05 m |
| 固定朝向容差 | 配置0.03 rad |
| 无指定朝向容差 | 配置π rad |
| Action应答等待 default_server_timeout | 配置500 ms；独立于输入新鲜度和进展限制 |
| Nav2倒车 | 当前 allow_reversing=false；手动编码器到点的倒车能力不等于地图Nav2倒车 |

全局与局部代价地图当前都仅有 StaticLayer + InflationLayer，分辨率5 cm、膨胀半径0.55 m；局部地图为 odom 下4×4 m滚动窗口。RPP配置开启代价地图碰撞投影，但代价地图尚未接入实时雷达障碍层，因此当前能力是依据已有地图绕障，不能据此认定具备可靠的动态障碍避让。`/points_obstacles` 当前没有订阅者。

行为树当前主要是规划+跟踪，没有据此确认启用完整恢复行为、自动绕动态障碍、自动充电或交通管理。


最新容差复核：Nav2配置最近修改时间为2026-11-04 13:56:59；随后只读查询确认固定朝向与不指定朝向目标的xy_goal_tolerance均为0.02 m，手动编码器到点position_tolerance_m也为0.02 m。本段更新当前值，历史采样JSON保留原样。

## 10. ROS 节点、话题与 Action / Service

主要节点：livox_lidar_publisher、dual_lidar_fusion、pointcloud_to_laserscan、raw_encoder_odom、norco_car_base_bridge、robot_state_publisher、tulay_navigation_view、h7_web_gateway、map_server、amcl、planner_server、controller_server、bt_navigator、velocity_smoother、local_costmap、global_costmap，以及定位/导航 lifecycle_manager。建图节点在建图模式启动，本次定位导航快照中未运行。

| 话题 | 类型 | 发布 → 订阅/用途 |
|---|---|---|
| /livox/lidar_192_168_1_116、...197 | sensor_msgs/msg/PointCloud2 | Livox驱动 → 双雷达融合 |
| /livox/imu_192_168_1_116、...197 | sensor_msgs/msg/Imu | Livox驱动；本次无订阅者 |
| /points_merged | sensor_msgs/msg/PointCloud2 | 双雷达融合 → 点云转扫描；建图时另输入Cartographer |
| /points_obstacles | sensor_msgs/msg/PointCloud2 | 高度筛选候选；本次无订阅者 |
| /scan_merged | sensor_msgs/msg/LaserScan | 点云转扫描 → AMCL、网页遥测；约20 Hz |
| /wheel/odom | nav_msgs/msg/Odometry | 底盘ROS桥 → raw_encoder_odom |
| /odom | nav_msgs/msg/Odometry | raw_encoder_odom → 控制器、BT、网页遥测；约10 Hz |
| /map | nav_msgs/msg/OccupancyGrid | 定位时map_server → AMCL、两级代价地图、网页遥测 |
| /amcl_pose | geometry_msgs/msg/PoseWithCovarianceStamped | AMCL → 网关定位证据 |
| /initialpose | geometry_msgs/msg/PoseWithCovarianceStamped | 网关 → AMCL粗定位 |
| /plan | nav_msgs/msg/Path | planner_server发布全局路径 |
| /cmd_vel_nav | geometry_msgs/msg/Twist | controller_server → velocity_smoother |
| /cmd_vel | geometry_msgs/msg/Twist | velocity_smoother → norco_car_base_bridge |
| /base_controller/status | std_msgs/msg/String | 底盘ROS桥 → 网关；正文为JSON |
| /joint_states | sensor_msgs/msg/JointState | 底盘ROS桥 → robot_state_publisher |
| /tf、/tf_static | tf2_msgs/msg/TFMessage | 动态与静态坐标变换 |
| /h7_mapping/diagnostics | diagnostic_msgs/msg/DiagnosticArray | 双雷达融合 → 网页遥测 |
| /fusion/status | std_msgs/msg/String | 保留的编码器/IMU状态入口；当前无发布者 |
| /global_costmap/costmap、/local_costmap/costmap | nav_msgs/msg/OccupancyGrid | 代价地图发布；当前图未见网页订阅 |

已发现的导航 Action 包括 NavigateToPose、NavigateThroughPoses、ComputePathToPose、ComputePathThroughPoses、FollowPath；网页当前业务任务主要逐段使用 NavigateToPose，预览使用 ComputePathToPose。AMCL服务用于全局定位与静止更新；节点另有标准参数与生命周期服务。

完整实际节点、话题和TF边见 `diagnostics/2026-11-04/project_architecture_ros_graph.json`。这份清单包含常规参数、日志、Action反馈/状态与生命周期话题，不把这些全部算成独立业务功能。

## 11. 网页功能

| 分区 | 已有内容 |
|---|---|
| 登录与顶部状态 | 会话、在线/断线、模式、停止/软件急停、电量百分比、版本、主题 |
| 驾驶与任务 | 统一地图画布、真实栅格/扫描/里程计网格、车体图标、轨迹、缩放拖动/跟随、姿态显示工具 |
| 手动遥控 | 按住键盘/按钮、六种动作、定时点动、局部编码器到点、低中高档、自定义速度/加速度 |
| 建图与定位 | 输入准备、开始/停止/重新建图、停止后保存、打开/加载地图、初始位姿、重定位、静止更新与确认 |
| 地图与任务管理 | 地图保存/导入导出/版本/重命名/回收站、栅格编辑、点位库、当前车体点位、点位修改、任务编辑 |
| 导航任务 | 单点、多点、循环、指定或不指定朝向、规划预览、执行、取消、逐点等待、人工继续、监督与超时 |
| 记录与诊断 | 持久化执行记录、事件时间线、反馈、停止代码与原因、Nav2只读日志弹窗 |
| 网络 | 当前接口/地址/上联/热点/外接路由器记录、网页开放入口管理；不是任意远程TCP转发 |
| API接入 | API v1、OpenAPI、Python客户端与示例 |

显示原点/清空轨迹只改变显示，不改编码器、ROS /odom 或 TF。打开地图图片也不自动建立有效定位。电量百分比为 `clamp((V-40)/(58.4-40)×100)` 线性估算，母线电压来自驱动器；当前无独立BMS SOC/充电状态接入。

## 12. API、认证与数据一致性

REST风格JSON API，版本前缀`/api/v1`，保留部分旧`/api/*`兼容入口。写请求使用会话Cookie+CSRF；手动控制另需许可/令牌/递增序号，导航需地图ID/版本、request_id、控制代次与任务监督。SSE只读状态流不会替代运动心跳或给控制许可续期。

完整接口清单在本文附录，来自小车当前 `openapi_document()`。Python客户端为 `car_base/api_client.py`；接口说明 `docs/api_v1.md`，结构化定义由 `/api/v1/openapi.json` 提供。字段中少量历史描述仍保留，如 pointcloud 命名不能当成当前订阅三维点云的依据，实际输入以运行图和配置为准。

会话使用 HttpOnly、SameSite=Strict Cookie；密码保存为加盐PBKDF2摘要。当前为单车局域网应用，不将其描述为已具备完整多租户、角色权限、HTTPS证书或车队API体系。

点位名在同地图有效点位内唯一；NFKC/空白/大小写归一，SQLite BEGIN IMMEDIATE 覆盖检查与写入。自动命名由服务端分配，409反馈冲突。已有点位通过 edit_token/expected_edit_token 做乐观并发检查，避免另一客户端旧表单覆盖新修改。刷新后恢复本机任务草稿；跨设备共享依赖保存到服务端的点位和任务。

## 13. 持久化、地图与日志位置

| 路径 | 内容 |
|---|---|
| `/home/norco/car_controller/data/map_workspace/workspace.sqlite3` | maps、versions、waypoints、tasks、map_archives、task_step_options |
| `/home/norco/car_controller/data/h7_gateway/jobs.sqlite3` | jobs、job_events；任务计划快照、进度、终态、停止原因 |
| `/home/norco/h7_mapping_ws/maps/` | 地图YAML、PGM、PNG |
| `/home/norco/algorithm_ws/data/maps/` | 上述地图目录的链接，不是另一份独立地图 |
| `/home/norco/algorithm_ws/logs/platform/` | navigation.log等算法进程日志 |
| `/home/norco/car_controller/logs/base_controller.jsonl` | 底盘结构化状态/事件日志 |
| `/home/norco/car_controller/logs/source_backups/` | 历次发布原文件、部署记录与回滚依据 |
| `/run/norco-navigation-view/` | 只读地图/位姿/扫描JSON快照及地图图像资源 |
| `/run/h7-web-gateway/gateway.sock` | 网页到导航网关的本机RPC |
| `/run/h7-web-gateway/velocity_authority.json` | 导航速度授权、任务与控制代次 |
| `/tmp/norco_car_base.sock` | 所有上层共用的底盘控制RPC |

任务关键状态落盘；网关重启将未完成任务中止，不自动重放实车运动。地图/任务删除采用回收站/归档，保留原版本和文件。停止建图前保留快照，使停止之后仍能命名保存。

## 14. 网络与设备访问

| 网络 | 小车接口/地址 | 用途 |
|---|---|---|
| 车载路由器独立LAN | eth0 / 192.168.30.66；路由器192.168.30.1 | 操作电脑连外接路由器Wi-Fi访问小车，车线接LAN口 |
| 雷达网 | eth2 / 192.168.1.50 | 两台MID360：192.168.1.116、192.168.1.197 |
| 小车自身热点 | wlan0 / 192.168.66.1 | 近距离备用接入 |
| 公司Wi-Fi | p2p0 / 本次10.10.24.172 | 独立上联，DHCP地址可能变化 |

网页在三地址的8080端口实际监听。常用 `http://norco.local:8080/`，车载LAN数字入口 `http://192.168.30.66:8080/`，小车热点入口 `http://192.168.66.1:8080/`。SSH为 `ssh norco@norco.local` 或对应数字IP。本次操作电脑在192.168.30.149，已验证norco.local解析为192.168.30.66。

Avahi提供mDNS，本地名称解析仍依赖客户端支持及所在网络能传递mDNS。路由器记录为腾达AC10 V6的WISP组网，公司上联用于互联网；车载LAN访问不需要绕公司服务器。本文未重新登录路由器核验管理页；不记录任何密码或私钥。

## 15. systemd 与启动管理

| 服务 | 当前状态/职责 |
|---|---|
| car-base-controller.service | active；唯一底盘控制/485进程 |
| car-base-ros2.service | active；/cmd_vel、/wheel/odom、底盘状态与轮关节 |
| car-robot-description.service | active；模型与固定/轮子TF |
| car-web-controller.service | active；网页、HTTP API、SSE |
| h7-platform.service | active；当前实际业务网关，管理建图/定位/Nav2 |
| h7-platform-lidar.service | active；Livox驱动 |
| h7-platform-fusion.service | active；双雷达点云融合，含义不是EKF |
| h7-platform-scan.service | active；点云转扫描 |
| h7-platform-odometry.service | active；原始编码器/odom与TF |
| h7-platform-telemetry.service | active；只读网页地图/位姿/扫描快照 |
| avahi-daemon.service | active；norco.local |
| norco-car-hotspot.service | active/exited；热点配置已应用 |
| car-encoder-imu-fusion.service | inactive；保留旧EKF方案 |
| car-raw-encoder-odom.service | inactive；旧服务名，已由h7-platform-odometry承接 |
| car-navigation-view.service | inactive；旧服务名，已由h7-platform-telemetry承接 |
| h7-web-gateway.service | inactive；旧服务名，当前实际是h7-platform |

算法网关使用`env.sh`清理旧工作空间环境，加载Humble与algorithm_ws，再由component.sh统一启动。重启h7-platform会影响其管理的定位/Nav2，不能与只刷新网页等同。独立雷达/里程计服务不因每次网页刷新重启。

## 16. 保护与最近修复

- 底盘状态机有DISABLED、RUNNING、STOPPING、FAULT、ESTOP等状态；唯一运动owner、限速、斜坡、通信/反馈超时、故障与编码器跳变检查。
- 手动许可约250 ms；底盘命令300 ms；驱动器硬件看门狗500 ms；ROS速度命令入口200 ms。各层用途不同。
- MotionInterlock使用文件锁、原子写、epoch和任务ID，区分pending/nav/stopped；导航速度租约约600 ms，按监督刷新。
- 导航任务有网页监督、单点总时长、无进展与新鲜输入检查；取消/失效不自动续跑。
- 快照读取计时已改为读取完成后计算，避免新快照被旧的读取开始时间误判为未来；保留具体读取错误。
- Nav2与网关进展监督已计入有效转角，减少原地转向误判；角加速度已调整至0.60 rad/s²。
- 零停留点也确认上一段释放控制权后再进入下一点，要求三份不同时间戳的新鲜反馈确认DISABLED、owner=null、实际与目标轮速接近零；控制权丢失记录补齐BASE_OWNER_LOST等现场信息。
- 网页软件急停、软件碰撞检查与状态监督不能被描述为已具备硬件安全认证。

## 17. 已实现与尚未完成的边界

| 项目 | 当前边界 |
|---|---|
| 原始编码器里程计 | 已运行；轮径/轮距精确落地标定尚未完成 |
| IMU与编码器融合 | 旧方案保留、当前未启用；两台IMU话题有数据源但无订阅者 |
| 双雷达点云融合/逐点补偿 | 已运行；外参/时间/运动补偿仍需专门实测验收 |
| 地图建图/AMCL/Nav2 | 已接入且本次导航就绪；稳定性和实车成功率仍需持续验收 |
| 静态地图绕障 | 配置已启用；依赖地图、定位、footprint和代价地图正确 |
| 实时动态避障 | 未接入ObstacleLayer/VoxelLayer/实时障碍过滤链路；points_obstacles未消费 |
| 六路超声波 | TF预留，无有效Range话题；USB-485/E09通信调试未完成 |
| 超声波安装参数 | 用户实测同侧55 cm、前后77 cm；当前TF推导约38 cm、61 cm，不一致，待修正 |
| BMS/自动充电 | 电压显示与估算百分比已实现；真实SOC、充电桩通信/对接/互锁未接入 |
| 地图区域规则 | 栅格编辑已有；禁行/限速/单行语义区域及其Nav2过滤器未据此确认接入 |
| 多车调度 | 当前为单车；没有完整FMS、交通资源锁和多车避让 |
| 机械臂/灵巧手 | 外部项目与参考资料不等于本底盘已运行MoveIt2/双臂任务 |
| 认证与审计 | 有会话/CSRF/任务日志；完整角色权限、运维审计等仍可完善 |
| 工程同步 | 已按2026-11-04快照同步对应源码，2371文件SHA256核对通过；后续改动仍需按基线记录发布 |

建议后续顺序：固定参数与发布基线、落地几何/外参验收 → 补全实时障碍物链路 → 超声波/BMS等设备接入 → 定位与导航回归场景 → 权限/日志/运维完善。该建议不等于本次已执行上述变更。

## 附录 A：当前 OpenAPI 接口清单

以下由本次读取小车的openapi_document()生成；不把只读接口调用当作运动授权。

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/v1/login` | 登录并取得 Cookie 与 CSRF；不会使能底盘 |
| POST | `/api/v1/logout` | 注销并释放本会话控制权 |
| GET | `/api/v1/session` | 恢复会话、能力参数与时钟参考 |
| GET | `/api/v1/status` | 读取底盘、里程计、增量轨迹与本会话任务 |
| GET | `/api/v1/health` | 读取结构化健康和数据新鲜度 |
| GET | `/api/v1/capabilities` | 查询控制能力、导航边界与限制 |
| GET | `/api/v1/network` | 读取网络与已开放入口 |
| GET | `/api/v1/openapi.json` | 读取本接口定义 |
| GET | `/api/v1/events` | 只读状态流；不会延长控制或任务心跳 |
| GET | `/api/v1/navigation/status` | 读取真实地图、位姿、扫描和导航阻塞原因；只读 |
| GET | `/api/v1/navigation/pose` | 读取map坐标下的新鲜位姿，过期时返回null |
| GET | `/api/v1/maps/current` | 读取真实地图版本、原点、分辨率与尺寸 |
| GET | `/api/v1/maps/current/image` | 读取指定地图版本的PNG图像 |
| GET | `/api/v1/navigation/readiness` | 读取网关、地图身份和分项导航就绪状态 |
| GET | `/api/v1/jobs/{job_id}` | 读取持久化任务状态与结果 |
| GET | `/api/v1/navigation/goals/{job_id}` | 读取地图导航动作反馈及终态 |
| GET | `/api/v1/navigation/runs` | 分页读取持久化导航任务记录；只读 |
| GET | `/api/v1/navigation/runs/{job_id}` | 读取任务计划快照、到点/等待/放行事件及错误停止原因 |
| GET | `/api/v1/navigation/log` | 读取固定 Nav2 日志尾部，最多64KiB/200行；只读 |
| GET | `/api/v1/maps` | 地图列表 |
| POST | `/api/v1/maps` | 保存当前地图副本；不切换机器人定位 |
| GET | `/api/v1/maps/{map_id}` | 保存地图的元数据 |
| GET | `/api/v1/maps/importable` | 列出本机地图目录中可导入的 ROS YAML 地图 |
| GET | `/api/v1/maps/{map_id}/image` | 保存地图图像 |
| GET | `/api/v1/maps/{map_id}/export` | 导出PNG/YAML及工作区ZIP |
| GET | `/api/v1/maps/{map_id}/waypoints` | 地图点位列表 |
| GET | `/api/v1/maps/{map_id}/tasks` | 地图任务草稿列表 |
| GET | `/api/v1/mapping/status` | 现有SLAM建图服务状态；不会启动第二个SLAM |
| GET | `/api/v1/navigation/pointcloud` | 底盘坐标系降采样XYZ点云 |
| GET | `/api/v1/maps/archived` | 列出回收站地图，原图像和版本保留 |
| POST | `/api/v1/mapping/capture` | 固定当前真实地图为待命名快照；不停止建图或发送运动指令 |
| GET | `/api/v1/mapping/captures/latest` | 读取最近一份尚未命名保存的建图快照 |
| GET | `/api/v1/mapping/captures/{capture_id}/image` | 读取固定建图快照的PNG图像 |
| POST | `/api/v1/maps/import` | 导入 ROS 三态地图副本并保留原文件 |
| POST | `/api/v1/maps/{map_id}/archive` | 将地图移入回收站 |
| POST | `/api/v1/maps/{map_id}/restore` | 恢复地图，可另设无冲突名称 |
| POST | `/api/v1/tasks/{task_id}/archive` | 将任务移入回收站 |
| POST | `/api/v1/tasks/{task_id}/restore` | 恢复任务，可另设无冲突名称 |
| POST | `/api/v1/inputs/stop` | 停止受管理雷达输入，需先结束算法模式 |
| POST | `/api/v1/platform/idle` | 结束定位和导航，保留传感器输入 |
| POST | `/api/v1/inputs/start` | 准备公共传感器输入 |
| POST | `/api/v1/mapping/start` | 启动受管理建图 |
| POST | `/api/v1/mapping/stop` | 停止受管理建图 |
| POST | `/api/v1/localization/start` | 加载登记地图并启动定位 |
| POST | `/api/v1/localization/initial-pose` | 设置 map 坐标粗定位 |
| POST | `/api/v1/localization/global` | 请求全局重定位 |
| POST | `/api/v1/navigation/start` | 启动受管理的 Nav2 |
| POST | `/api/v1/navigation/preview` | 只规划 map 目标 |
| POST | `/api/v1/navigation/goals` | 提交 Nav2 地图目标 |
| POST | `/api/v1/navigation/tasks` | 执行已保存地图任务 |
| POST | `/api/v1/navigation/tasks/{job_id}/continue` | 仅任务所属网页会话可放行当前人工等待步骤；重复令牌幂等 |
| POST | `/api/v1/localization/nomotion-update` | 请求 AMCL 静止更新 |
| POST | `/api/v1/localization/confirm` | 人工核对实车位置并确认 |
| POST | `/api/v1/navigation/goals/{job_id}/heartbeat` | 刷新任务监督心跳 |
| POST | `/api/v1/navigation/goals/{job_id}/cancel` | 请求全局停车并撤销导航授权 |
| POST | `/api/v1/waypoints/{waypoint_id}/archive` | 可恢复地移除点位；引用该点的任务需复核 |
| POST | `/api/v1/maps/{map_id}/edits` | 保存栅格编辑为新版本；旧版保留 |
| POST | `/api/v1/maps/{map_id}/rename` | 地图重命名 |
| POST | `/api/v1/waypoints` | 创建或更新地图点位；不会运动 |
| POST | `/api/v1/tasks` | 创建或更新任务草稿；不会执行 |
| POST | `/api/v1/control/acquire` | 申请互斥控制许可 |
| POST | `/api/v1/control/command` | 发送一次六方向运动指令 |
| POST | `/api/v1/control/release` | 释放本会话许可并停车 |
| POST | `/api/v1/control/stop` | 请求全局停车 |
| POST | `/api/v1/control/estop` | 锁定软件急停 |
| POST | `/api/v1/control/reset` | 明确解除软件锁定；不自动运动 |
| POST | `/api/v1/control/point_start` | 启动已申请的选点或路线 |
| POST | `/api/v1/control/point_heartbeat` | 续期任务监督；序号必须递增 |

共 68 个方法/路径组合。另保留部分旧接口，例如网络开放地址的 `/api/network/access`；不建议据此绕过认证或直接开放任意远程命令。

## 附录 B：本次证据文件

- `diagnostics/2026-11-04/project_architecture_ros_graph.json`：节点、话题、发布/订阅、TF与短时频率。
- `diagnostics/2026-11-04/runtime_parameters.json`：第一次参数查询，controller_server初始发现超时。
- `diagnostics/2026-11-04/controller_runtime_parameters.json`：补充查询成功的控制器实际参数；应优先采用该结果。
- `diagnostics/2026-11-04/openapi_inventory.json`：小车实际生成的接口索引。

旧文档尤其 `docs/chassis_system_summary_20261021.md` 的“没有SLAM/Nav2、仅里程计网格”等描述已过时，保留作历史记录。本文件不回写或覆盖旧资料。


本地源码同步记录：2026-11-04T14:38:27.499553+08:00采集，见LOCAL_BASELINE.md与robot_snapshots/20261104T143809/。本次同步不含运行数据和ARM64构建产物；未部署的轨迹分页候选已移入独立备份。
