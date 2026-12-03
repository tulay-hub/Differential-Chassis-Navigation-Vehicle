# H7 轮式双臂机器人｜ROS 2 移动底盘、SLAM 与 Nav2 自主导航

**H7 Wheeled Dual-Arm Robot — ROS 2 Mobile Base, SLAM, Nav2 & Web SDK**

H7 面向轮式双臂机器人的移动操作场景。当前工程解决的是移动端：双轮差速底盘的控制、室内建图与定位、导航到工位，以及操作员通过网页和 SDK 管理任务。整机 URDF 和模型网格中保留了左右臂结构，供后续把机械臂接入同一套机器人坐标和任务流程。

一个典型的目标场景是从待机区导航到工作站，停稳并确认位置后，把操作权限交给机械臂，完成作业再去下一站。**本仓库已经有实车底盘、地图导航和任务接入代码；双臂轨迹执行、底盘与双臂互锁以及端到端取放仍需单独集成和验收。**

## 已实现什么

| 模块 | 实现方式 |
| --- | --- |
| 差速底盘 | 车体速度换算左右轮 RPM，经 RS485 下发。轮速斜坡、控制权、超时停车和故障锁定由车端管理 |
| 双雷达与建图 | Livox 点云融合为 `/points_merged`，转换成 `/scan_merged`。Cartographer 使用二维扫描生成室内栅格地图 |
| 定位和导航 | AMCL 把 `odom` 对齐到 `map`。Nav2 用 NavFn 的 A* 模式规划，用 Regulated Pure Pursuit 跟踪 |
| 速度与障碍物保护 | 已有实机配置把雷达和深度相机感知用于导航。速度经平滑、Collision Monitor 和最后一级速度保护再下发 |
| 网页操作台 | 手动遥控、建图定位、地图旋转和叠加、点位、多点循环任务、任务日志、设备诊断及 API 接入 |
| SDK | Python `CarClient` 封装 HTTP JSON 登录、状态读取和手动控制许可。地图任务通过 API v1 交给导航网关 |
| 双臂结构 | 整机 CAD／URDF、网格和关节定义。MoveIt 2 与真实机械臂驱动属于后续集成 |

## 系统如何实现

```mermaid
flowchart LR
    UI["网页 / Python SDK"] -->|手动控制| IPC["本机 Unix Socket"]
    UI -->|地图任务| GW["H7 导航网关"]
    GW -->|NavigateToPose| NAV["Nav2：A* 规划、RPP 跟踪"]
    L["双 Livox 雷达"] --> F["融合点云 /points_merged"]
    F --> S["二维扫描 /scan_merged"]
    S --> SL["Cartographer / AMCL"]
    SL -->|地图和 map → odom| NAV
    F --> P["实时障碍物感知"]
    CAM["深度相机"] --> P
    P --> SAFE["速度平滑、碰撞监控和速度保护"]
    NAV --> SAFE
    SAFE -->|/cmd_vel| ROS["ROS 2 底盘桥"]
    ROS --> IPC
    IPC --> BASE["底盘控制器"]
    BASE <-->|RS485| MOTOR["双轮驱动器和编码器"]
    BASE -->|编码器反馈| ROS
    ROS -->|/wheel/odom| ODOM["原始轮式里程计 /odom"]
    ODOM --> SL
    US["六路超声波 / E09"] -->|独立串口| DIAG["网页诊断 / API"]
```

- **底盘如何走。** 给定线速度 `v` 和角速度 `ω`，左右轮目标线速度是 `v − ωL/2` 和 `v + ωL/2`，其中 `L` 是轮距。控制器换算成 RPM、限制加减速，再按驱动器通道的正反方向发送。
- **小车如何知道自己在哪。** 编码器积分给出连续的 `odom → base_footprint`，AMCL 用雷达和地图修正 `map → odom`。轮胎打滑时，编码器估算可能偏离实车位置。地图中的任务点与定位轨迹用 `map` 坐标，显示旋转不改变目标坐标。
- **任务如何执行。** 网页保存地图、点位和有序任务。网关按地图 ID、版本和控制状态提交 Nav2 Action，记录当前点、轮次和停止原因，到点后可停留或等待人工继续。占据栅格的画笔编辑可以产生新版本。同坐标基准的任务可沿用，缺失点位或目标不可通行仍会被拦截。
- **保护在哪一层。** 手动遥控直接进入底盘控制服务，有本机控制权和超时停车。自主导航额外经过 ROS 速度保护链。六路超声波当前通过车端快照供网页和 API 诊断，不能当作手动遥控已经具备防撞的依据。软件急停也不能替代硬件急停。

## 快速体验：只用模拟底盘

这一流程只依赖 Python 3，在仓库根目录启动即可。不会打开真实串口，也不需要安装 ROS 2。

```bash
python3 -B tests/run_web_simulation.py --port 18780
```

浏览器打开 [127.0.0.1:18780](http://127.0.0.1:18780/)，使用终端打印的模拟账号与密码。可查看控制台、遥控和编码器反馈。模拟器适合演示底盘与网页协议，完整建图、定位和避障需要 ROS 2 和传感器环境。

另开终端，可以用同样的模拟地址试 SDK：

```bash
python3 examples/read_chassis_api.py --url http://127.0.0.1:18780 --read health
python3 -B tests/integration_base_ipc.py
```

## 实车从连接到跑任务

1. **连车载 LAN。** 按车端网络配置连接车载路由器。历史实机入口为 `http://norco.local:8080/` 或车载网段内的 `http://192.168.30.66:8080/`。先只读检查底盘反馈、速度限值、雷达扫描和 TF。
2. **建图或加载地图。** 从网页启动建图，使用遥控采集覆盖区，停车、停止建图、保存地图。已有地图需明确「加载地图并定位」，只打开背景图不会启动定位。
3. **确认定位。** 给小车一个初始位姿，核对地图里的位置、车头方向和扫描贴合。11 月 25 日已部署的启动流程在确认后自动启动 Nav2。定位与导航的底层就绪检查仍以车端实际状态为准。
4. **设置与执行任务。** 地图上添加或选取已保存点位，设置朝向、顺序、停留和循环次数。先检查路径和周围空间，再明确点击执行。在任务日志中查看到点、等待、取消或停止原因。
5. **准备接入双臂。** 以当前任务的「到点、停稳、人工继续」状态为接口基础。另行校准相机和机械臂外参、接入左右臂驱动和关节状态，再在 MoveIt 2 完成碰撞场景与轨迹验证。联动前还要明确底盘停稳交接和双臂收拢后才能移动的条件。

实车安装、ROS 2 话题、TF 和 SDK 调用流程见 [整车原理与 SDK 说明](docs/h7_vehicle_ros_sdk_guide.md)，导航网关与传感器构建见 [算法工作空间](algorithm_ws/README.md)。

## 目录和复现入口

| 路径 | 读什么 |
| --- | --- |
| [car_base/](car_base/) | 差速运动学、驱动状态机、RS485、ROS 2 桥、网页服务、地图数据库和 API 客户端 |
| [web/](web/) | 驾驶地图、遥控、任务和诊断界面，SSE 与断线恢复 |
| [algorithm_ws/](algorithm_ws/) | 双雷达融合、传感器 TF、Cartographer、AMCL、Nav2 配置、网关和启动脚本 |
| [config/](config/) / [deployment/](deployment/) | 底盘参数、服务与车载网络的部署配置 |
| [models/h7_10/](models/h7_10/) | H7 整机模型、左右臂关节、网格及导航模型 |
| [examples/](examples/) / [tests/](tests/) | Python API 示例、模拟底盘与回归测试 |
| [docs/](docs/) / [diagnostics/](diagnostics/) | 技术说明与分阶段诊断记录 |
| [robot_snapshots/](robot_snapshots/) / [local_backups/](local_backups/) | 历史实机快照和本地回滚备份 |

开发者可以从 [OpenAPI 合约](docs/openapi_v1.json) 看请求字段，从 [只读 Python 示例](examples/read_chassis_api.py) 看会话用法。车端状态、任务日志、传感器数据都用于诊断。地图就绪、控制许可、命令超时和实际停稳反馈有各自的判断依据。

[仓库归档与发布说明](REPOSITORY_GUIDE.md)列出备份范围、Git LFS 和历史基线。历史实机记录用于说明当时的部署状态，当前本地修改与实机运行版本需分别核对。

**搜索关键词**：轮式双臂机器人、轮式移动操作、双轮差速、ROS 2 Humble、AGV、自主导航、双雷达融合、Cartographer、AMCL、Nav2、移动机器人、Wheeled Dual-Arm Robot、Mobile Manipulator、Robotics SDK。
