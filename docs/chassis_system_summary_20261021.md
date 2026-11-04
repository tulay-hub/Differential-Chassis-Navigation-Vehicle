# 灵心 tulay 小车：功能、ROS 接口、文件结构与原理

核对日期：2026-10-21。依据本地源码、主控板实际配置、systemd 服务及一次约 5 秒的 ROS 只读采样。本文不代表新增实车运动验收；本次未发送速度、使能或清故障命令。

## 1. 系统现状

目前是一套“双轮差速底盘控制器 + 网页遥控 + 轮式里程计选点/多点任务 + ROS 2 底盘接口”。网页地图为轮式里程计网格，不是环境占据栅格地图。网页路径跟踪由自定义算法执行，当前没有运行 Nav2、SLAM 或定位节点。

- 开发电脑项目：`/home/tulay/桌面/car`。
- 主控板运行目录：`/home/norco/car_controller`。
- ROS 2：`/opt/ros/humble/setup.bash`。
- 有线管理：`192.168.30.66`；热点网关：`192.168.66.1`。
- 网页：`http://192.168.30.66:8080/` 或 `http://192.168.66.1:8080/`。
- 主控板公司 Wi-Fi 当前为 `10.10.24.97`，为 DHCP 地址，可能改变；网页当前只监听有线和热点地址。
- SSH 用户为 `norco`；登录密钥、网页登录认证和 Wi-Fi 密码不写入本文。

采样时底盘 `DISABLED`、`enabled=false`、无运动控制来源，两轮目标和反馈均为 0 RPM。底盘反馈年龄约 84 ms，ROS 里程计采样消息年龄约 74 ms。

## 2. 已实现功能

| 类别 | 当前功能与边界 |
|---|---|
| 485 通信 | 主控板与 ZLAC8015D V4 双轮驱动器通过 Modbus RTU 通信；读取状态、速度、编码器、电流、电压、温度和故障码；发送速度与使能/停机命令 |
| 六种基础动作 | 前进、后退、原地左转、原地右转、差速左转、差速右转；另有停车和软件急停 |
| 统一车体接口 | 使用线速度 `v`（m/s）和角速度 `w`（rad/s），自动转换为左右轮 RPM 和驱动器正负方向 |
| 调速 | 低/中/高三档、自定义线速度与转向速度；网页可设置线/角加速度，受轮速及加减速限值约束 |
| 连续遥控 | 网页按住方向键/WASD或按钮控制；组合方向支持差速转弯；松开、失焦、断线请求停车 |
| 定时遥控 | 网页设置 0.2–10 秒后点击方向执行，到时请求停车；机械减速时间另计 |
| 终端操作 | 中文菜单、键盘驾驶、直接动作/速度/定距离/定角度命令、速度设置保存；终端靠按键重复，不能像网页那样直接识别松键 |
| 定距离与定角度 | 根据编码器里程计闭环执行；当前调试范围距离 ±1 m、角度 ±180° |
| 位置与轨迹 | 实时 X/Y/朝向、累计距离、两轮状态；地图拖动、缩放、跟随、显示轨迹与参考路线 |
| 显示重置 | 清空轨迹/距离、当前位置设显示原点、恢复 odom 显示；仅改变浏览器显示，不重置 ROS 里程计、TF 或编码器 |
| 单点移动 | 点击地图位置，按轮式里程计闭环到点；可指定到点后的朝向 |
| 多点任务 | 底部“任务”区域开启多点编辑，在上方地图依次点击；网格吸附、编号/连线、撤销末点、清空路线；明确点击“开始路线”后才运动 |
| 循环任务 | 最多 20 点；循环次数 1–20，0 表示持续循环；循环路线至少有两个不同位置的点；起始段、相邻段及需要循环时的闭合段均不超过 1 m |
| 任务监督 | 主控板本地运行跟踪循环，网页持续提供监督心跳；显示当前点、圈次、阶段和目标信息；取消/超时/控制权丢失后不会自动续跑 |
| 保护与互斥 | 一个串口拥有者、一个运动控制来源；指令过期、反馈过期、通信异常、故障、编码器跳变、目标无进展、运行超时、停车确认失败等有处理 |
| 无线使用 | 小车公司 Wi-Fi 上联与热点同时工作，热点客户端可 SSH/访问网页；操作脚本包含热点连接与目标可达检查逻辑 |
| ROS 接入 | 接收车体速度，发布轮式里程计、两轮关节、底盘状态、底盘动态 TF 和模型固定 TF |
| 检修工具 | 保留独立只读 485 探测与轮通道点动程序；日常控制使用常驻底盘进程，不能让检修程序与它同时争用串口 |

### 2.1 当前参数

| 参数 | 配置值 |
|---|---:|
| 串口 / 波特率 / RTU 地址 | `/dev/ttyVIZ1` / 115200 / 1 |
| 左右轮初始直径 | 0.1653 m |
| 轮距 | 0.434 m |
| 每圈编码器计数 | 16384 |
| 前进方向映射 | 左通道原始正值；右通道原始负值 |
| 控制循环 | 10 Hz |
| 软件上限 | 0.30 m/s、0.80 rad/s、单轮 40 RPM |
| 基础轮加速 / 减速上限 | 20 / 30 RPM/s |
| 低档线速 / 转速 | 0.02 m/s / 0.08 rad/s |
| 中档线速 / 转速 | 0.10 m/s / 0.30 rad/s |
| 高档线速 / 转速 | 0.20 m/s / 0.60 rad/s |
| 网页到点位置 / 朝向容差 | 0.02 m / 0.05 rad，约 2.9° |
| 终端距离 / 角度目标容差 | 0.005 m / 0.03 rad |

这些速度是请求上限，线速度、角速度和轮速限制会共同作用；高档并不保证所有组合都能同时达到标称值。`geometry_ground_calibrated=false`：轮径、轮距还未做落地精确标定，容差只是编码器计算域的完成条件，不是地面定位精度保证。

## 3. 控制链路

```mermaid
flowchart TD
  A[浏览器：遥控 / 选点 / 多点任务] -->|HTTP JSON| B[web_server.py：认证、控制租约、任务监督]
  C[操作电脑：菜单 / CLI] -->|SSH 转发| D[本机 JSON IPC]
  E[ROS 上层：/cmd_vel] --> F[ros_bridge.py：新鲜度与控制权检查]
  B --> D
  F --> D
  D --> G[controller.py：状态机、限速、斜坡、停车确认]
  G --> H[hardware.py：485 / Modbus RTU]
  H --> I[ZLAC8015D：左右轮速度给定与反馈]
  I -->|编码器、轮速和状态| G
  G --> J[model.py：差速里程计]
  J --> B
  J --> F
  F --> K[/odom、/joint_states、状态、TF]
```

网页没有先向 ROS 发布 `/cmd_vel`，它直接使用底盘 IPC。ROS 是另一个上层控制入口，两者最终经过同一个底盘状态机和串口进程。

本机 IPC 路径为 `/tmp/norco_car_base.sock`，使用按行分隔的 JSON 请求/响应。支持 `status`、`velocity`、`action`、`goal`、`heartbeat`、`goal_speed`、`stop`、`estop`、`reset`、`shutdown`。每条客户端连接拥有独立来源 ID；状态读取不自动使能，运动指令按条件使能。当前没有自定义的 ROS 底盘服务或 ROS 导航 Action Server。

## 4. ROS 发布与接收

### 4.1 当前节点

| 节点 | 职责 |
|---|---|
| `/norco_car_base_bridge` | 接收速度，经 IPC 控制底盘；把编码器里程计和底盘状态变为 ROS 消息 |
| `/robot_state_publisher` | 读取 URDF 与驱动轮关节位置，发布模型 TF 和 robot_description |
| `/lidar_frame_bridge_v3` | 接收按设备区分的原始点云，设置相应扫描坐标框架后转发 |

### 4.2 核心话题

方向以小车底盘系统为视角。

| 话题 | 类型 | 方向 / 发布节点 | 内容与当前观测 |
|---|---|---|---|
| `/cmd_vel` | `geometry_msgs/msg/Twist` | 接收：底盘桥接 | 使用 `linear.x` 和 `angular.z`，其余分量不参与差速控制；采样时无发布者，桥接订阅正常 |
| `/odom` | `nav_msgs/msg/Odometry` | 发布：底盘桥接 | 编码器积分的位置、姿态、线/角速度；`frame_id=odom`、`child_frame_id=base_footprint`；5 秒收到 51 条，约 10 Hz |
| `/joint_states` | `sensor_msgs/msg/JointState` | 发布：底盘桥接；模型节点接收 | `L-DLL`、`R-DLL` 两个驱动关节的累计位置，单位 rad；当前代码未填写 velocity/effort；约 10 Hz |
| `/base_controller/status` | `std_msgs/msg/String` | 发布：底盘桥接 | JSON 状态，含状态机、owner、使能、目标/反馈轮速、编码器、故障、电流、电压、温度、反馈年龄与里程计；约 10 Hz |
| `/tf` | `tf2_msgs/msg/TFMessage` | 发布：底盘桥接和模型节点 | 前者发 `odom → base_footprint`；后者发两个驱动轮的动态变换；两发布者负责不同 TF 边 |
| `/tf_static` | `tf2_msgs/msg/TFMessage` | 发布：模型节点 | 底盘固定变换及模型内传感器固定变换，采用静态消息语义，不要求连续刷新 |
| `/robot_description` | `std_msgs/msg/String` | 发布：模型节点 | URDF 模型描述，持久化模型消息，不是连续测量流 |

另有 ROS 标准 `/parameter_events`、`/rosout` 和各节点参数服务，不能将参数服务理解为新增的底盘运动服务。

`TwistStamped` 也是代码支持的可选模式，通过 `enable_stamped_cmd_vel` 切换；当前默认和实际话题类型为 `Twist`。Stamped 模式要求坐标框架为空或 `base_footprint`，并检查时间戳；Twist 模式依据接收时刻检查命令新鲜度。

### 4.3 雷达话题与当前限制

| 设备 | 接收原始话题 | 转发话题 | 输出 frame_id |
|---|---|---|---|
| 192.168.1.116 | `/livox/lidar_192_168_1_116` | `/livox/points_116` | `lidar_front_left_scan` |
| 192.168.1.197 | `/livox/lidar_192_168_1_197` | `/livox/points_197` | `lidar_rear_right_scan` |

本次 ROS 图中两个原始话题均无发布者，5 秒内四个点云话题全部为 0 条消息。桥接节点和输出发布端存在，但目前没有实际点云输入；本次未启动雷达驱动或改变传感器配置。

该桥接只更改 `header.frame_id` 并转发，未执行点坐标数值变换、拼接、滤波或避障。它要求 Livox 驱动外参为零，通过模型 TF 表达安装位姿，避免驱动与 TF 重复应用外参。TF 安装值已经配置并发布，但不能据此判断实物外参已验收。

### 4.4 当前实际 TF 骨架

```text
odom                                  [轮式里程计动态发布]
└── base_footprint                    [驱动轮轴中点投影到地面]
    └── base_link                     [原 CAD 模型原点，固定偏移]
        ├── L-name-DLL                [L-DLL，编码器驱动的动态轮 TF]
        ├── R-name-DLL                [R-DLL，编码器驱动的动态轮 TF]
        ├── lidar_front_left_link
        │   └── lidar_front_left_scan
        ├── lidar_rear_right_link
        │   └── lidar_rear_right_scan
        ├── ultrasonic_front_center_link → ultrasonic_front_center_range
        ├── ultrasonic_left_front_link   → ultrasonic_left_front_range
        ├── ultrasonic_left_rear_link    → ultrasonic_left_rear_range
        ├── ultrasonic_rear_center_link  → ultrasonic_rear_center_range
        ├── ultrasonic_right_front_link  → ultrasonic_right_front_range
        └── ultrasonic_right_rear_link   → ultrasonic_right_rear_range
```

`base_footprint → base_link` 固定位移约为 `(0.466894, 0.025, 0.05015)` m，旋转为单位四元数。原因是 CAD 的 base_link 不在差速轮轴地面中心，控制和导航使用 base_footprint，模型仍保留原 CAD 原点。

当前没有观测到 `map → odom`。六路超声波有模型框架，但当前话题列表中没有实际距离测量话题。机械臂、被动脚轮等活动关节没有由底盘桥接发布测量状态，不能把完整 CAD 模型视为所有关节都已有实时状态。

## 5. 软件与文件结构

下面以项目根目录表示，远端根目录替换为 `/home/norco/car_controller`。

```text
car/
├── car_base/                         控制器主体
│   ├── model.py                      几何、差速运动学、编码器里程计、基础动作
│   ├── controller.py                 运动状态机、控制权、斜坡、目标与停车保护
│   ├── hardware.py                   双轮驱动器硬件适配与反馈读取
│   ├── ipc.py                        Unix Socket JSON 服务与客户端
│   ├── transport.py                  SSH 转发、应答与连接超时处理
│   ├── cli.py                        命令行功能入口
│   ├── operator.py                   终端按键、速度档位、状态显示与偏好保存
│   ├── launcher.py                   操作端启动组织
│   ├── wifi.py                       操作端热点连接与网络检查
│   ├── web_server.py                 HTTP、会话认证、租约、状态与任务监督
│   ├── point_goal.py                 单段直线跟踪、到点朝向、轮向切换保护
│   ├── route_goal.py                 多点顺序、圈次、循环与单段目标调度
│   └── ros_bridge.py                 ROS 速度接收、里程计/关节/状态/TF 发布
├── config/
│   ├── base_controller.json          硬件、几何、上限、控制周期与 ROS 话题
│   ├── wheel_mapping.json            左右通道与方向标定证据
│   ├── web_motion.json               网页跟踪、容差、阻尼、超时等参数
│   ├── ros2_bridge.yaml              桥接可选 ROS 参数
│   └── lidar_frames_v3.json          雷达输入/输出/frame 映射 [主控板新增]
├── web/
│   ├── index.html                    页面结构：地图、遥控、参数、底部任务
│   ├── style.css                     桌面和移动端样式
│   └── app.js                        输入事件、状态轮询、地图与任务交互
├── scripts/
│   ├── car_base_controller.py        常驻底盘与 CLI 入口
│   ├── car_base_web.py               网页服务入口
│   ├── car_base_ros2.py              ROS 桥接入口
│   ├── start_operator.sh / .py       操作电脑一键启动
│   ├── ensure_base_service.py        底盘服务启动检查
│   ├── start_base_ros2.sh            加载 ROS 环境并启动桥接
│   ├── start_robot_description.sh    加载 ROS 环境并启动模型发布
│   ├── prepare_navigation_urdf.py    从 CAD 模型生成导航模型与参数
│   ├── observe_ros2_runtime.py       ROS 只读观测
│   ├── zlac_readonly_probe.py        原始 485 只读探测工具
│   ├── zlac_wheel_control.py         原有通道点动检修工具
│   └── lidar_frame_bridge.py         点云坐标标签转发 [主控板新增]
├── models/h7_10/
│   ├── urdf/、meshes/、config/       CAD 模型、网格与关节资料
│   └── navigation/                  导航 URDF、模型参数及新增安装配置
├── deployment/                      systemd 模板、ROS 安装、热点/NAT 脚本
├── tests/                           单元、输入、IPC、HTTP、ROS及实机验收工具
├── diagnostics/                     分日期的验收结果、状态快照与备份
└── docs/                            设计、对比和本说明
```

主控板另有 `logs/`、systemd 实际服务文件，以及在用户配置目录内的网页认证数据。串口控制软件是自己维护的 Python 上位机代码；这不等于已备份 ZLAC 驱动器内部固件或电机控制固件源码。

### 5.1 当前运行服务

| 服务 | 职责 | 本次状态 |
|---|---|---|
| `car-base-controller.service` | 串口独占、常驻底盘状态机 | active/running |
| `car-web-controller.service` | 8080 网页服务，两个地址共享控制权 | active/running |
| `car-base-ros2.service` | ROS 底盘桥接 | active/running |
| `car-robot-description.service` | URDF、轮子和传感器 TF | active/running |
| `car-lidar-frames.service` | 点云坐标标签转发 | active/running，当前没有输入点云 |
| `norco-car-hotspot.service` | 热点与共享上联初始化 | active/exited，oneshot 正常形态 |

### 5.2 本地与远端差异

本次对 `car_base/`、`scripts/`、`config/`、`deployment/`、`web/` 和 `models/h7_10/navigation/` 中远端存在的文件作 SHA-256 比较，排除 Python 缓存：40 个文件相同。此结果仅覆盖上述范围，不是所有资料和第三方程序的完整备份审计。

有差异的 3 个文件：

- `scripts/prepare_navigation_urdf.py`
- `models/h7_10/navigation/h7_10_navigation.urdf`
- `models/h7_10/navigation/robot_description.yaml`

仅远端存在的 6 个文件：

- `scripts/start_vnc_desktop.sh`
- `scripts/lidar_frame_bridge.py`
- `config/lidar_frames_v3.json`
- `models/h7_10/navigation/lidar_v3_joints.json`
- `models/h7_10/navigation/README_LIDAR_V3.md`
- `models/h7_10/navigation/ultrasonic_v3_joints.json`

因此本地常规模型目录暂不能直接视为当前实机模型的完整镜像。本次将上述模型/雷达相关的 8 个差异或新增文件保存到 `diagnostics/2026-10-21/system_summary/remote_source/`，未覆盖本地模型；未复制无关的 VNC 脚本。

## 6. 工作原理

### 6.1 差速运动学

约定车体 X 向前、Y 向左、Z 向上，角速度正值为左转。设轮距为 b，左右轮线速度为 vL、vR：

```text
vL = v - w × b / 2
vR = v + w × b / 2
RPM_L = vL × 60 / (π × D_L)
RPM_R = vR × 60 / (π × D_R)
```

例如 `v=0.10 m/s, w=0`，轮径 0.1653 m，两轮物理目标都约为 +11.55 RPM；根据安装方向，发给驱动器的原始通道符号为左正、右负。前进同速、后退同速反向、原地转弯两轮反向、差速转弯两轮同向但速度不同。模型层统一物理正方向，硬件层再转换驱动器符号。

### 6.2 编码器里程计

每周期读取左右有符号 32 位累计计数，处理回绕后计算增量。轮位移及车体增量为：

```text
dL = ΔcountL / 16384 × π × D_L
dR = ΔcountR / 16384 × π × D_R
ds = (dL + dR) / 2
dθ = (dR - dL) / b
```

代码用圆弧的中点方向和弦长更新 X/Y，而不是把转弯当成直线。速度来自 ds/dt 与 dθ/dt。还累计两轮角度、车体距离和展开航向，拒绝不合理计数跳变。

里程计来自编码器，不是从目标速度按时间推算。轮胎打滑、轮径偏差和轮距误差仍会累计到位置中；显示设原点只是对这些原始坐标做显示变换。

### 6.3 网页选点与多点任务

1. 浏览器把地图点击位置换算为显示坐标；开启吸附时先对齐当前可见网格，再换回原始 odom 坐标。指定朝向也考虑显示原点旋转。
2. 主控板建立起点到目标的固定参考直线；初始方向偏差较大时先原地转向。
3. 进入直行后，沿参考线选择前视点，使用 Pure Pursuit 曲率产生角速度，并加入实测角速度的滤波与阻尼，抑制左右摆动。
4. 当前前视距离为 0.20 m；直行转向上限为 0.20 rad/s，且最小转弯半径限制为 0.30 m；这些是跟踪阶段限制，不是修改手动遥控的整体角速度上限。
5. 接近目标时根据剩余距离与加速度降速；进入 2 cm 位置容差后，如指定朝向则慢速调整到约 2.9° 朝向容差。
6. 原地转向/直行阶段切换、轮子需要反向时，先确认两轮目标和反馈接近零，再加速，减少换向衔接引起的振荡。
7. 多点任务依次建立下一段 PointGoal；全部点完成算一轮。需要下一轮时从末点走向首点；有限循环最后一轮在末点结束。

单段目标按距离、转向和速度估算运行时间，上限 180 秒，并检查无进展。持续循环没有整条路线总计时上限，但仍受每段超时、监督心跳、反馈有效性和底盘保护限制。

该算法跟踪已知 odom 坐标点，不负责搜索绕障路径，也没有利用雷达进行定位修正。

### 6.4 状态机和停车保护

正常链路为 `DISABLED → RUNNING → STOPPING → DISABLED`；异常会进入 `FAULT`、`ESTOP` 或 `OFFLINE` 等锁定状态。停车不是仅给一次零速度：控制器减速、发送零速和失能，再读取反馈确认静止及状态，并在收到连续静止样本和失能读回后完成停车确认。

| 层级 | 时限或处理 |
|---|---|
| ROS 速度输入 | 最后有效命令超过 0.2 秒，桥接请求停车 |
| 网页手动控制租约 | 下一有效运动请求超过约 0.25 秒，释放控制 |
| 网页目标监督 | 超过 1 秒未收到新的有效监督序号，取消目标 |
| 底盘运动指令 | 0.3 秒无有效续期，进入停车 |
| 驱动器通信看门狗 | 配置并读回 500 ms，独立于浏览器和 ROS |
| ROS 里程计发布 | 底盘反馈超过 0.3 秒则暂停发布 odom 和 TF；消息时间戳扣除真实反馈年龄 |
| 停车确认 | 3 秒内未确认则报故障，不能继续当作已停稳 |

这些是超时触发条件，不能等同于机械停稳时间。故障不会自动清码；软件复位需新鲜、静止、无硬件故障的反馈，复位后等待新指令，不重放旧任务。软件急停不能替代物理急停。

## 7. 当前未完成或未验证的部分

- 雷达原始点云没有实际发布者；需要另行检查或启动驱动，完成真实数据验证。
- 六路超声波目前仅有模型安装 TF，未观测到距离数据话题或障碍物保护联动。
- 没有运行 SLAM、AMCL、Nav2、代价地图、障碍物规划或 `map → odom` 定位链。
- 未接入 IMU/雷达定位融合来校正轮式里程计；协方差是初始名义值。
- 轮径、轮距、安装外参和地面定位精度需实测标定；软件容差不能代替测量结果。
- 高速度与完整任务路线的实车验收应单独记录，本次只读采样不构成运动验收。
- 本地模型与主控板新增传感器配置存在版本差异，本次提供快照而未进行代码同步或重新生成模型。

建议后续按“同步并确认传感器模型版本 → 恢复真实雷达/超声波数据 → 外参与轮侧几何标定 → 建图/定位 → Nav2与避障 → 真实路线验收”推进。

## 8. 本次证据与常用只读检查

证据目录：`/home/tulay/桌面/car/diagnostics/2026-10-21/system_summary/`。

- `runtime.json`：话题发布/订阅端、5 秒消息计数、真实 TF 边、底盘状态及远端配置。
- `remote_manifest.json`：检查范围内的远端文件 SHA-256 与雷达话题映射。
- `source_comparison.json`：本地/远端相同、差异与远端新增文件分类。
- `remote_source/`：8 个模型/雷达相关远端文件快照。

以下命令在主控板 SSH 终端执行，只查看，不触发运动：

```bash
source /opt/ros/humble/setup.bash
ros2 node list
ros2 topic list -t
ros2 topic info /cmd_vel -v
ros2 topic info /livox/lidar_192_168_1_116 -v
ros2 topic echo /odom --once
ros2 topic echo /base_controller/status --once
ros2 run tf2_ros tf2_echo odom base_footprint
```

其中 `tf2_echo` 会持续显示，按 Ctrl+C 退出。查看服务：

```bash
systemctl --no-pager status car-base-controller.service car-web-controller.service car-base-ros2.service car-robot-description.service car-lidar-frames.service
```
