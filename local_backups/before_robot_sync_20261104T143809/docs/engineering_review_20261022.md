# 导航底盘工程评审与第一阶段完善

**部署更新：2026-10-26 已经用户确认安装第一阶段升级，仅重启网页服务。当前上联网入口为 `http://10.10.24.203:8080/`，原 `.168` 是历史 DHCP 地址。部署备份：`/home/norco/car_controller/logs/source_backups/engineering_20261026T103549/`。详细结果见 `diagnostics/2026-10-26/engineering_deploy/`。**

评审日期：2026-10-22。范围：当前 car 工程源码、主控板服务与 6 秒 ROS 只读采样。第一阶段代码已在本地实现和仿真验证，2026-10-26 已正式部署。没有进行新增实车运动测试。

## 当前工程判断

工程已经具备可用的双轮差速底盘控制基础：独占串口、车体速度转换、轮向标定、状态机、加减速限制、反馈/指令超时、停车确认、故障锁定，以及网页、终端、ROS 多来源互斥。应该继续复用这些保护和检修工具。

当前网页的选点/多点功能是编码器局部坐标中的路径跟踪；自主导航还缺地图定位、全局路径规划、局部避障和最终速度保护链路。不能用界面上画出的路线或仅有点云话题来证明导航已经完成。

### 本次实机观测

| 项目 | 实测结果 | 判断 |
|---|---|---|
| `/wheel/odom` | 约 9.99 Hz，末条年龄约 121 ms | 编码器里程计有效 |
| `/odom` | 约 30.06 Hz，末条年龄约 17 ms | 融合里程计有效 |
| Livox 116 IMU | 约 193.88 Hz | 有惯性数据 |
| 两路 `/livox/points_*` | 本探针观察到约 5.97 / 6.92 Hz | 点云有效；此数值是当前订阅端采样，不等同驱动器发送率 |
| `/points_merged`、`/points_obstacles` | 本探针约 3.5 Hz | 已存在另一套双雷达处理节点，后续需评估处理延迟与 CPU |
| `odom → base_footprint` | 有新鲜 TF，底盘父节点唯一 | 当前帧链可用；逐 TF 发布来源还需配置核验 |
| `/scan` | 未观察到有效 LaserScan | 2D 建图输入尚未就绪 |
| `map → odom` | 未观察到 | 未建立地图定位 |
| Nav2 / Collision Monitor | 未观察到运行节点；所用 Humble 环境未发现对应包 | 尚未接入路径规划与障碍停车 |
| `slam_toolbox`、`robot_localization`、`pointcloud_to_laserscan` | 已安装 | 安装不代表已启动/验收 |
| 轮径、轮距 | `geometry_ground_calibrated=false` | 仍需落地标定 |
| 底盘状态 | 采样前后 PID 4096、DISABLED、无 owner、轮速目标为零 | 只读检查未启动运动 |

实测原始结果：`diagnostics/2026-10-22/engineering_review/navigation_live.json`。点云频率受观察端 QoS/缓冲和当时 CPU 负载影响；单次采样不能作为新掉频故障的定论。使用现有大缓冲 DDS 配置复测，两路点云均约 10.01 Hz、IMU 约 200 Hz，说明观察端配置确实影响测频；两次记录分别保留，未据此修改实机雷达。采样附近的进程快照中 RViz 占用约 389% CPU，应在非调试运行中退出或减少显示负载，并单独做关闭显示前后的对比，再确定瓶颈。

## 本次评审期间发现的实时阻塞项

后续检查发现融合服务在 18:09:55 报告 `Odometry fault latched: input gap over 2s`，其中 wheel_age约0.031s、imu_age约2.021s。随后仅订阅 `/odom` 和 `/tf` 的独立检查没有收到融合输出；因此上表的30Hz是此前采样时刻结果，不能代表当前融合一直正常。原始IMU随后仍能收到约200Hz，故障是一次输入间断后保持锁定，需要排查接收链路并按明确流程恢复，不能自动清锁或仅以节点active判断定位可用。

独立订阅 `/fusion/status` 确认 `healthy=false`、`restart_required=true`；状态报告和融合源码均已核对。

此问题优先于开始Nav2实车导航。网页/API本轮继续读取底盘编码器状态，不会通过重连恢复融合或运动；融合服务未被本轮重新启动或修改。

## 首先要解决的结构问题

### 1. 网页目标坐标与 ROS 融合坐标分开管理

实机的 `car-base-ros2.service` 已通过 drop-in 使用 `/home/norco/encoder_imu_fusion/config/base_controller_encoder.json`：桥接发布 `/wheel/odom`，`publish_tf=false`。融合层再发布 `/odom` 和底盘 TF；EKF 自身配置 `publish_tf=false`，由融合 I/O 层负责最终输出。

网页目前直接读取底盘 IPC 的编码器积分。即使都使用“odom”这个名称，两条轨迹也可能逐渐不同。因此 API 明确使用 `wheel_odometry_local` / `base_controller_encoder_ipc` 描述当前网页目标来源。以后网页地图导航目标必须统一交给 ROS 的 `NavigateToPose` / `NavigateThroughPoses`，不能直接将融合坐标填入现有编码器目标。

### 2. 障碍保护必须覆盖所有控制来源

网页和 CLI 直接走底盘 IPC，当前不经过 ROS `/cmd_vel`。单独在 Nav2 后面加一个 Collision Monitor，不能自动保护网页遥控。建议在最终车体速度入口建立统一的安全许可/速度限制：导航、网页、CLI 的输出都经过它；传感器过期、保护区域内有障碍时应减速或停车。物理急停、驱动器看门狗和软件停车仍分别保留。

### 3. 给融合、建图与显示建立可追踪配置

实机已有独立 `encoder_imu_fusion` 项目和双雷达融合节点，旧 car 文档未完整记录。应记录每个服务的配置文件、输入输出话题、TF 所有者、版本和启动顺序；不要用旧的 car 默认 ROS 参数覆盖当前融合配置。将 RViz 作为调试显示，生产运行不依赖它。

## 本轮已经实现的改进

### 网页连接

- 新增 `web/telemetry.js`：优先使用 10 Hz SSE 状态推送，失败自动转为 HTTP；失败查询退避，后台页面降低读取频率。
- 按服务端时间与请求往返时间估算推送年龄，拒绝延迟缓冲的旧状态；断开后不重放动作，不恢复旧租约。
- 定期只读健康探测更新连接延迟。显示 SSE/HTTP、最近 HTTP 往返、状态间隔、推送重连次数。
- 每个会话最多一条推送、全服务最多四条；其余客户端可以继续状态查询，为控制请求保留处理空间。
- 仿真 30 个样本：SSE 约 9.98 Hz，JSON/事件有效负载比重复完整快照少约 57%，状态请求数从 30 次变成一条流。该结果不代表 Wi-Fi 射频强度或现场时延已改善。

### API

- `/api/v1/login`、`session`、`logout`，沿用原有会话认证与 CSRF。
- `/api/v1/status`、`health`、`capabilities`、`network`、`events`、`openapi.json`。
- `/api/v1/control/{acquire,command,release,stop,estop,reset,point_start,point_heartbeat}` 复用原有控制逻辑。
- `car_base/api_client.py` 提供标准库 Python 客户端；`examples/read_chassis_api.py` 为只读示例，不会使能底盘。
- 动作响应丢失后，本地立即丢弃一次性令牌；不会通过重试旧请求恢复运动。
- API 当前基于局域网会话。独立服务账号、细分权限、令牌吊销与审计属于后续接口治理；没有宣称这些功能已经实现。

### UI 布局

页面分为“驾驶与任务 / 设备诊断 / 网络设置 / API 接入”。固定顶部保留停车与急停。驾驶页保留地图、参数、遥控、轮速、停止原因/故障码和任务；停止原因/故障码仍在任务上方。设备页突出状态、反馈年龄、控制权、母线电压和导航就绪条件；网络页保留任意路由器的地址设置；API 页提供入口、调用流程、接口表和文档下载。

切到非驾驶分区会结束手动遥控，方向键不启动驾驶；已经明确启动的选点任务仍按原有监督规则执行。电池百分比、充电和超声波没有真实来源，界面不生成虚假数据。

### 工程诊断

新增 `scripts/navigation_preflight.py`，只订阅 ROS，不发送速度或使能。报告包括数据年龄/频率、TF 连通性、扫描、定位、Nav2、包与节点清单。Humble 的当前回调无法逐消息取得发布者身份，报告将 TF 独占性标为待核验，不伪造通过。

## 建议实施顺序与验收条件

| 优先级 | 工作 | 验收条件 |
|---|---|---|
| P0 | 轮径/轮距落地标定、直线/旋转重复试验、制动距离测量 | 记录实测误差、正反向、不同速度结果；更新标定证据而非只放宽容差 |
| P0 | 固定传感器外参、时间戳与 TF 发布分工 | 平面和墙体对齐；各边单一发布者；重启后来源不变 |
| P0 | 最终速度保护覆盖网页、CLI、ROS | 有障碍/传感器失联时三个入口都停车；保护不能被继续心跳覆盖 |
| P1 | 用双雷达处理结果生成 `/scan`，启动 slam_toolbox 建图 | 地图闭环、墙线稳定、静止不漂移；验证近地/高处障碍是否遗漏 |
| P1 | 地图保存与加载、定位恢复、Nav2 | `map→odom→base_footprint` 成立；规划器/控制器生命周期有效；低速真实障碍绕行通过 |
| P1 | 网页对接 ROS 导航 Action | 地图点、朝向、取消、失败原因、定位质量与任务 ID 一致；断线行为明确 |
| P2 | POI、路线持久化、任务历史、禁行区/限速区 | 绑定地图版本，重启不执行旧动作，地图变更后拒绝旧坐标任务 |
| P2 | 诊断导出、接口权限/审计、版本打包与回滚 | 日志脱敏；只读账号不能运动；可恢复到已验收版本 |
| P3 | 超声波补盲、BMS、电量/充电状态、自动回充 | 先接通真实协议与检测，再实现相应策略 |

建议初期 Nav2 控制频率与当前底盘 10 Hz 能力匹配，保持低速验收；不要仅提高上限或控制频率来掩盖串口、定位或跟踪问题。

## 目标架构

```mermaid
flowchart LR
  L[双 MID360 点云] --> F[外参变换/过滤/扫描]
  E[编码器] --> O[轮式里程计]
  I[IMU] --> EKF[融合里程计与 odom TF]
  O --> EKF
  F --> S[SLAM / 地图定位]
  EKF --> S
  S --> N[Nav2 路径规划与跟踪]
  W[网页/API 地图任务] --> A[导航 Action 适配与任务管理]
  A --> N
  N --> G[统一速度仲裁与障碍保护]
  M[网页/CLI 手动遥控] --> G
  F --> G
  G --> B[现有底盘状态机与看门狗]
  B --> D[485 双轮驱动器]
  B --> T[状态 API / SSE / 诊断]
```

## 官方参考及采用方式

- [Slamware REST API](https://docs-en.slamtec.com/)：参考能力查询、健康、定位、动作生命周期的资源组织；本项目没有照搬其硬件能力或私有协议。
- [Foxglove Layouts](https://docs.foxglove.dev/docs/visualization/layouts)：参考按任务组织面板和标签分区；当前仍是本地轻量网页，没有引入云依赖。
- [Nav2 State Estimation](https://ros-navigation.github.io/mkdocs.nav2.org/rolling/getting_started/navigation_concepts/state_estimation/)：参考 map/odom/底盘坐标链及定位、里程计职责。
- [Nav2 Collision Monitor](https://ros-navigation.github.io/mkdocs.nav2.org/rolling/configuration_and_development/configuration_guide/core_servers/collision_monitor/configuring_collision_monitor_node/)：参考独立的障碍停车/减速层；采用时必须覆盖本工程绕过 ROS 的手动入口。

Nav2 引用为官方当前文档；实机为 Humble，具体参数和节点接口应以所安装 Humble 版本验证，不直接复制新版参数。

## 验证与部署状态

本地：153 项 Python 单元测试、22 项遥控输入、8 项里程计显示、7 项网络界面和7项推送状态机检查，以及26个 HTTP 控制场景和多入口测试通过。SSE 仿真验收证明只读推送不续期运动，丢失命令后能停车；本机浏览器完成分区和推送展示检查。

实机：完成只读 ROS 和服务采样，未改变底盘、融合、雷达或导航服务。2026-10-26 用户明确确认后，已安装网页/API 改进并仅重启网页服务；融合与 Nav2 的现场状态没有在本次部署中重新验收。
