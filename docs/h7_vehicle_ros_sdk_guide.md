# H7 导航小车整车原理、ROS 2 链路与 SDK 使用说明

整理日期：2026-11-30。依据本地 H7 源码、配置和 2026-11-24 至 25 的实机验收记录。本次操作电脑在公司网络，未能重新连接小车主控。文中的雷达地址、话题频率、车载网页入口和已部署导航链路以此前实测为准。运行状态、设备地址和配置以实机重新查询为准。

## 1. 整车怎么工作

H7 是一台双轮差速移动底盘。主控板运行 Ubuntu 与 ROS 2 Humble，连接双通道驱动器、两路驱动轮编码器、双 Livox 雷达、Orbbec 深度相机和六路超声波。整机软件主要分两层：

| 位置 | 职责 |
|---|---|
| 小车 `/home/norco/car_controller` | 485 驱动、轮速控制、停车与控制权、网页及 HTTP API、地图点位和任务存储 |
| 小车 `/home/norco/algorithm_ws` | ROS 2 传感器、原始里程计、TF、建图、定位、Nav2、感知速度保护和导航网关 |
| 操作电脑 `/home/tulay/桌面/car` | 开发、验收和 SDK 示例。包含算法镜像，局部文件可能与正在运行的车端工作空间不同 |

### 差速驱动

车头方向为车体 X 正向，左侧为 Y 正向，逆时针为正偏航。给定车体线速度 `v`、角速度 `ω` 和有效轮距 `L`，左右轮的目标线速度为：

```text
左轮 v_left  = v - ωL/2
右轮 v_right = v + ωL/2
轮速 RPM     = 60 × 轮线速度 / (π × 有效轮径)
```

前进与后退分别用正、负线速度。原地旋转时线速度为零，两轮方向相反。差速转弯时同时给线速度与角速度。驱动器的左右通道正方向不同，`car_base/model.py` 会把物理轮速换成通道指令，由 `car_base/hardware.py` 经 `/dev/ttyVIZ1` 的 RS485 链路发给驱动器。同一个底盘服务持有电机串口，网页、SDK、ROS 桥通过本机 Unix Socket 共用它。

工程配置的初始轮径是 **165.3 mm**，轮距 **434 mm**，每轮 **16384 计数/圈**。编码器把两轮位移 `d_l`、`d_r` 换算为车体前进增量 `(d_l + d_r) / 2` 和偏航增量 `(d_r - d_l) / L`。这假设轮胎按标定轮径滚动。实际打滑、脚轮回摆或左右有效轮径不同，都会让估算偏离地面真实位置。该几何配置尚未标记完成落地标定。手动直行给定 `ω = 0`，当前手动控制没有独立的车身航向闭环。

## 2. ROS 2 主要链路

```mermaid
flowchart LR
    E["双轮编码器和驱动器"] <-->|RS485| B["底盘控制器"]
    W["网页 / HTTP SDK"] -->|手动请求| B
    B --> RB["ROS 2 底盘桥"]
    RB -->|/wheel/odom| O["raw_encoder_odom"]
    O -->|/odom 和 TF| A["Cartographer / AMCL / Nav2"]
    L["双 Livox 雷达"] --> F["点云融合"]
    F -->|/points_merged| S["二维扫描转换"]
    S -->|/scan_merged| A
    F --> P["近场感知"]
    C["深度相机"] --> P
    W -->|地图导航任务| G["导航网关"]
    G -->|NavigateToPose| A
    A -->|/cmd_vel_nav| V["平滑 → Collision Monitor → 最终速度保护"]
    P --> V
    V -->|/cmd_vel| RB
    RB -->|本机 Socket| B
    U["六路超声波 → E09 → USB 转 485"] --> D["诊断快照 / HTTP API"]
```

### 数据与坐标系

| 话题或接口 | 类型／来源 | 用途 |
|---|---|---|
| `/livox/lidar_192_168_1_116`、`/livox/lidar_192_168_1_165` | 上次实机的 Livox 点云，`sensor_msgs/msg/PointCloud2` | 双雷达的原始数据。镜像中仍有旧 `.197` 名称，接入以车端话题为准 |
| `/points_merged`、`/scan_merged` | 融合点云、`sensor_msgs/msg/LaserScan` | 将双雷达数据转换为建图、定位可用的二维扫描。11-24 短时采样约 10 Hz |
| `/camera/color/image_raw`、`/camera/depth/image_raw`、`/camera/depth/points` | Orbbec 相机的图像及深度点云 | 感知节点生成相机障碍物数据，进入导航保护链 |
| `/wheel/odom`、`/odom` | `nav_msgs/msg/Odometry` | 底盘桥输出前者，`raw_encoder_odom` 提供后者与 `odom → base_footprint`。11-24 实测 `/odom` 约 10 Hz |
| `/map`、`/cartographer/map` | `nav_msgs/msg/OccupancyGrid` | 已加载的定位地图或实时建图栅格，随运行模式变化 |
| `/tf`、`/tf_static` | 动态与静态坐标变换 | 动态位姿随车动，雷达到车体的安装外参固定 |
| `/base_controller/status`、`/joint_states` | 底盘状态、关节状态 | 观察控制来源、故障、轮速及模型轮关节 |
| `/navigation/safety_status` | 速度保护状态 | 查询减速、停车、输入超期等原因。随保护节点启动 |

```text
map ──定位（AMCL）──> odom ──原始编码器里程计──> base_footprint
                                                   └──> base_link ──> 雷达、相机、车轮
```

`odom` 给底盘短时连续的位置，误差会随行驶累计。`map → odom` 把这个局部坐标对齐到已有地图。定位修正会改变小车在地图上的估计位置，已记录的地图轨迹应保留各自采样时的位置。网页旋转地图或设显示原点只影响画布。定位有效、扫描新鲜、里程计和安全节点就绪是任务执行条件。参见 [ROS REP-105](https://raw.githubusercontent.com/ros-infrastructure/rep/master/rep-0105.rst)。

### 建图、定位、规划和执行

1. **建图**：Cartographer 用二维雷达扫描匹配环境，输出栅格地图。保存的地图带 ID、版本、分辨率和原点。
2. **定位**：打开并加载一版地图后，AMCL 用雷达扫描和轮式里程计估计小车在地图中的位姿。首次要设初始位姿并核对实车位置和朝向。11-25 部署的网页流程在确认后自动启动 Nav2。仅打开一张背景图属于查看操作。
3. **规划和跟踪**：实机配置使用 NavFn 全局规划与 Regulated Pure Pursuit 跟踪。地图任务把点位坐标按序转换成 `NavigateToPose` Action。任务层处理循环、到点停留、人工继续和取消。图上配置到点容差属于软件判定条件，实车重复精度应另行测量。
4. **速度保护**：Nav2 的速度先平滑，再经过 Collision Monitor 和最终速度保护，最后由 `/cmd_vel` 到 ROS 底盘桥。11-24 实机安装配置的末级输入为 `/cmd_vel_collision_checked`，输出为 `/cmd_vel`。保护节点使用雷达与相机感知，并根据新鲜度、车身和制动轨迹决定放行、限速或停车。
5. **手动路径**：网页和 HTTP SDK 的手动指令走本机 Socket，直接进入底盘控制器。这条路径不经过上述 Nav2 速度保护，应按网页提示操作。底盘自身仍执行控制权、速度限制、失联超时与停车保护。软件停止不能替代硬件急停。

六路超声波由 A22 探头经 E09 汇集盒、USB 转 RS485、Modbus 读取。前中、后中、左前、左后、右前、右后对应 E09 端口 **2、7、4、5、1、8**。网页和 API 读取共同的快照 `/run/car-ultrasonic/status.json`。它目前用于诊断，距离显示是基于原始读数的估算。单个探头只能提供扇区内的距离信息。无回波、通信错误和过期都应按状态判断。

## 3. SDK 使用原理

### 两种接入方式

| 使用者 | 入口 | 传输方式 |
|---|---|---|
| 上位机、调度、第三方程序 | `car_base.api_client.CarClient` 或 API v1 | 车载 LAN 上的 HTTP JSON。状态也可由网页 SSE 持续接收 |
| ROS 算法与传感器开发 | ROS 2 SDK，如 `rclpy`，订阅现有话题 | ROS 2 DDS，需要兼容的消息、QoS 和 ROS 域 |
| 雷达驱动维护 | Livox SDK2 / `livox_ros_driver2` | SDK 处理雷达通信，ROS 驱动把数据变为话题。业务程序通常直接订阅，避免另开硬件连接 |

上次实测的车载入口是 [norco.local:8080](http://norco.local:8080/) 或 [192.168.30.66:8080](http://192.168.30.66:8080/)。操作电脑连车载路由器 Wi-Fi。公司 Wi-Fi 上联负责互联网。上次确认网页仅通过车载 LAN 开放。

### Python 只读示例

在操作电脑的工程根目录运行，网页登录密码在提示时输入：

```bash
cd /home/tulay/桌面/car
python3 examples/read_chassis_api.py --url http://norco.local:8080 --read diagnostics
python3 examples/read_chassis_api.py --url http://norco.local:8080 --read ultrasonic
```

直接在 Python 里使用：

```python
from getpass import getpass
from car_base.api_client import CarClient

client = CarClient("http://norco.local:8080")
try:
    metadata = client.login("norco", getpass("网页登录密码: "))
    print(metadata["limits"])
    print(client.health())
    print(client.ultrasonic())
    print(client.request("/api/v1/navigation/readiness"))
finally:
    client.close()
```

`login()` 保存会话 Cookie 和 CSRF 字段，后续读写沿用同一会话。`request(path)` 发送 GET，`request(path, body)` 发送 JSON POST。OpenAPI 可从登录后的 `/api/v1/openapi.json` 或网页 API 接入页下载。地图任务使用通用的 `request()` 方法。此 SDK 的状态读取使用 HTTP 查询，SSE 由网页客户端处理。

### 手动控制和导航任务的区别

- **手动控制**：`acquire()` 取得当前会话的控制许可，`command()` 给出动作和速度，`release()` 结束使用。`jog()` 是短时点动封装。旧 SDK 逐次更新 token，失去响应时不重发旧命令。网页有另外的有序手动指令协议。已核对的网页手动许可为 **250 ms**，底盘命令超时 **300 ms**，驱动器看门狗配置 **500 ms**。这些各自保护不同链路。
- **地图任务**：先读取 `GET /api/v1/navigation/readiness`。在地图、定位和 Nav2 都就绪时，明确提交 `POST /api/v1/navigation/tasks`，包括 `task_id`、`map_id`、`map_revision`、当次 `control_epoch`、唯一 `request_id` 和当前版本需要的监督参数。单点是 `POST /api/v1/navigation/goals`，使用同一地图身份和以米、弧度表达的目标位姿。朝向可按支持的接口传 `null`。
- **监督与结束**：提交成功得到 `job_id` 后，用 `GET /api/v1/jobs/{job_id}` 读运行进度。按车端实际协议，由提交任务的同一会话使用 `POST /api/v1/navigation/goals/{job_id}/heartbeat` 发送监督消息。取消用对应的 `cancel` 接口。到点等待人工继续用任务的 `continue` 接口和该步骤的 `wait_token`。状态查询和 SSE 接收不会刷新控制许可，也不会代替任务监督。无论从网页还是 SDK 发起，同一时刻应只有一个控制来源。

### ROS 2 算法同事怎么接

在小车主控或有正确 ROS 网络配置的开发机上，先从只读检查开始：

```bash
source /opt/ros/humble/setup.bash
ros2 node list
ros2 topic list -t
ros2 topic info /odom --verbose
ros2 topic info /scan_merged --verbose
ros2 topic hz /scan_merged
ros2 topic echo /base_controller/status --once
ros2 run tf2_ros tf2_echo map odom
```

查询已运行的传感器数据时，订阅的类型与 QoS 要匹配发布者。例如二维扫描常使用传感器 QoS，地图可能需要 transient local。选择 `map`、`odom` 或 `base_footprint` 时要与算法目标一致。ROS 算法验证优先订阅与记录数据，导航任务通过业务入口交给网关。自行向 `/cmd_vel` 送速度可能与现有导航速度源冲突，也可能绕过上游保护。

## 4. 出问题时查哪一层

| 现象 | 先查什么 |
|---|---|
| 网页打不开 | 电脑是否连接车载 Wi-Fi。先试数字地址，再区分 `norco.local` 名称解析和网页服务 |
| 轮速与路线不一致 | 区分目标 RPM、反馈 RPM、轮式里程计位置和雷达定位位置。滑移不能仅靠编码器测出 |
| 网页状态间隔变长 | 对照 HTTP 往返、SSE 重连、底盘反馈年龄。状态间隔是距可用状态最后一次更新的时间 |
| 导航就绪但任务中止 | 查看任务日志、`navigation/readiness` 和速度保护状态。定位 TF 过期、保护反复拦截、没有进展是不同停止原因 |
| 其他客户端点位不同 | 先核对地图 ID 与版本。已保存点位从车端读取，未保存草稿属于当前客户端 |

工程入口：[底盘模型](../car_base/model.py)、[控制器](../car_base/controller.py)、[ROS 底盘桥](../car_base/ros_bridge.py)、[HTTP 服务](../car_base/web_server.py)、[Python SDK](../car_base/api_client.py)、[OpenAPI 文件](openapi_v1.json)、[算法工作空间说明](project_architecture_20261104.md)。雷达驱动参考 [Livox ROS Driver 2](https://github.com/Livox-SDK/livox_ros_driver2)。
