# 下一阶段：导航就绪、网页真实地图与Nav2闭环

本轮检查时间：2026-10-26 15:02:35 CST。依据本地源码、主控板6秒导航采样及独立5秒轻量复核。只读检查，没有发送速度、清锁或重启服务。本文为实施计划，以下新增模块/API尚未实现。

## 当前判断

现有底盘状态机、串口独占、控制权租约、速度及加速度限制、指令超时和网页/API已有基础。应复用这些实现，保留点动检修工具。网页当前地图来源为底盘IPC编码器积分，单点/多点属于局部里程计跟踪，不是Nav2路径规划与避障。

实机只有`/opt/ros/humble`。在本次加载的Humble环境中未找到`nav2_bringup`和`nav2_collision_monitor`，运行图中没有planner_server/controller_server/bt_navigator。电机为RS-485 Modbus RTU，不是参考方案中的CAN。

## 本轮阻塞证据

- `/wheel/odom`约10.01Hz、采样末条时间戳年龄约0.099秒；两台雷达点云通过有效性检查。
- `/fusion/status`持续报告`healthy=false`、`restart_required=true`；独立复核时wheel_age约0.071秒、imu_age约0.009秒，原始IMU已恢复收到。
- 独立5秒复核未收到`/odom`及`/scan_merged`，动态TF仅观察到轮子关系及过期的`map→odom`，没有新鲜的`odom→base_footprint`。
- 日志明确记录`Odometry fault latched: input gap over 2s`及约4.379秒Raw 116 IMU callback gap。说明曾出现接收回调间断并锁存故障，不能据此直接认定雷达硬件坏、DDS配置坏或EKF算法错误。
- `/map`仍可收到缓存/周期发布的栅格，但地图存在不能证明定位与扫描正在更新；静态地图旧时间戳本身也不是故障判据。
- 轮径0.1653m、轮距0.434m、16384脉冲/圈；配置仍为`geometry_ground_calibrated=false`，需补落地标定证据。

完整证据：`diagnostics/2026-10-26/navigation_next_step/readonly_snapshot.json`和`independent_runtime.json`。节点存在不代表数据健康；当前检查不能代替定位精度、制动距离和障碍停车实车验收。

## 实施顺序

### A：恢复并验收导航数据链路

1. 记录现有融合、雷达与建图服务的启动参数、DDS环境、配置、TF发布归属，保护现有远程管理和底盘服务。
2. 对照IMU原始接收、转发、融合回调及系统负载时间线定位间断原因；复现与候选修复不通过修改看门狗阈值或自动清锁来掩盖问题。
3. 明确故障恢复流程：底盘停稳、旧任务与坐标失效、人工允许恢复；禁止恢复后自动继续旧目标。重启/部署应按项目确认规则执行。
4. 恢复并验收`/odom`、`odom→base_footprint`、`/scan_merged`、SLAM/定位和`map→odom`；每条动态TF的发布来源唯一。
5. 在现场具备条件时，补直线、旋转、重复返回及停车距离标定，记录证据，不只将配置标记改为true。

建议验收：连续观察30分钟无融合锁存；数据年龄与频率满足实测预算；模拟数据过期时导航拒绝新任务。该时长为后续验收建议，本轮没有执行。

### B：网页接入真实地图和导航就绪状态

新增独立ROS数据适配进程，负责订阅/缓存地图、扫描、TF和融合状态，通过本地IPC向现有Web后端提供快照。HTTP请求不阻塞等待ROS，浏览器不直连DDS或驱动器。

网页第一批交付：

- 导航就绪卡：雷达、扫描、融合、定位、TF数据新鲜度及拒绝导航原因。
- 真实二维`/map`栅格、`map`坐标下车体位置与方向、降采样`/scan_merged`叠加。
- 分层显示、缩放、拖动、当前坐标系与数据年龄；明确区分轮式里程计视图和地图导航视图。
- 地图按内容/版本更新，位姿低负载持续推送；无需向网页转发两路完整3D点云。
- 保留现有底盘矩形示意，不增加重型URDF网页显示。
- 刷新/断联/切换地图不启动运动；定位过期清楚标记且拒绝新导航。

建议新增接口（名称为设计候选，不是已存在的接口）：

| 接口 | 用途 |
|---|---|
| GET /api/v1/navigation/status | 融合、TF、扫描、定位、Nav2就绪状态与原因 |
| GET /api/v1/maps/current | 地图ID/版本、分辨率、宽高、原点和地图资源 |
| GET /api/v1/navigation/pose | frame_id、时间戳、数据年龄及地图位姿 |

验收：网页与RViz中的真实地图、同一时刻位姿及扫描方向一致；像素与地图坐标变换验证正确，考虑地图原点姿态与Canvas的Y轴翻转。显示过期状态不会沿用旧位置表示在线。

### C：统一运动保护后接入Humble Nav2

1. 障碍/传感器过期保护覆盖正常网页、CLI及ROS运动入口；仅在Nav2输出后加Collision Monitor不能保护直接走IPC的遥控。
2. 安装并配置匹配Humble版本的Nav2，保留现有底盘驱动和融合TF分工。先完成仅规划、禁止输出实车速度的验证，再低速受控运行。
3. 通过独立Action适配层接入NavigateToPose，记录目标ID、坐标系、地图版本、接受/执行/成功/取消/失败状态。取消任务必须校验下游运动停止，不能只取消网页动画。
4. 保留现有编码器点动/选点用于检修；地图坐标目标不发送给旧编码器目标接口。
5. 先单点、取消、故障/断联行为，再多点与循环。网页重连不自动恢复旧运动。
6. 建图完成后保存地图，切换至固定地图定位模式验证重启/重新定位；SLAM与AMCL不得同时竞争发布map→odom。

建议下一批动作接口：POST /api/v1/navigation/goals、POST /api/v1/navigation/cancel。继续使用已有/api/v1版本体系、认证、租约和错误处理约定。

验收：真实障碍绕行与停车、到点、取消、抢占、定位丢失、数据过期和重连行为分别验证；记录位置误差、最小间距与停车距离。网页“导航未就绪”需要显示实际阻塞原因。

## 后续产品功能顺序

地图保存/加载与地图版本化 → 命名点位持久化 → 多点任务与历史 → 报警/诊断导出 → 禁行/限速区真正接入代价地图 → 权限/审计。初期单车使用SQLite等轻量持久化即可，具体选择在数据模型明确后确定。

自动充电需真实BMS与充电对接硬件；当前网页百分比是电压估算，不能据此宣称具备自动充电闭环。多车FMS、双机械臂和可视化任务流程编排放在单车导航稳定后。

## 技术选型边界

- 复用当前轻量Web、REST/API v1和SSE；不能仅因为参考方案写了Vue/FastAPI/WebSocket/PostgreSQL就同步替换整个工程。
- 建立前端、Web业务、ROS适配和底盘驱动的清晰接口边界，先在现有仓库按职责分层；不要求立即拆成三个独立仓库。
- 大数据流传输与业务复杂度确有需要时，再决定是否迁移前端框架、引入WebSocket、数据库服务或独立FMS。

## 官方参考

- [Humble NavigateToPose](https://api.nav2.org/actions/humble/navigatetopose.html)：目标、反馈及结果的Action契约。
- [Nav2 TF要求](https://docs.nav2.org/rolling/configuration_and_development/first_time_robot_setup_guide/transformation/setup_transforms/)：map/odom/底盘/传感器的坐标关系；这里只引用坐标概念，具体参数以Humble实装版本为准。
- [Collision Monitor](https://docs.nav2.org/jazzy/configuration_and_development/configuration_guide/core_servers/collision_monitor/configuring_collision_monitor_node/)：速度输入/输出、传感器超时停止与保护区；版本参数不可直接照搬为Humble配置。
