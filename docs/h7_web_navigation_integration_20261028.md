# H7 网页建图、定位和导航接入

本说明对应的代码已于 **2026-10-28 部署到主控板**，包括建图、定位和 Nav2 网页网关；**实车地图导航运动尚未验收**。部署后已修复 Humble 单字节诊断等级兼容问题，只读桥通过 30 秒实流连续检查。

部署检查时，原有双雷达、扫描、原始编码器里程计、`test05.yaml` 地图与 AMCL 进程均保留。当前已收到 `/map`、`/odom` 和 `/scan_merged`，但尚无 `map → odom` TF；新网关保持 IDLE，没有自动接管外部窗口的定位，也没有启动 Nav2 或发送运动指令。实际状态请以网页就绪检查为准。

部署备份位于主控板 `/home/norco/car_controller/logs/source_backups/h7_web_navigation_20261028T144436/`；本机部署与修复记录位于 `diagnostics/2026-10-28/h7_nav_integration/`。

## 结构和边界

```text
网页地图和任务 → 已登录 HTTP/CSRF API → 本机 Unix socket → H7 ROS 网关
                                                      ├─ slam_toolbox 建图
                                                      ├─ map_server + AMCL 定位
                                                      ├─ ComputePathToPose 只规划
                                                      └─ NavigateToPose 导航
Nav2 /cmd_vel_nav → velocity_smoother → /cmd_vel → 底盘 ROS 桥 → 底盘控制器
```

- 显示扫描只订阅 `/scan_merged`；查询 `/points_merged` 发布者用于判断输入链路，不订阅或显示该点云。
- `/odom` 按配置检查原始编码器单一来源，不依赖已停用的编码器/IMU 融合状态。`map → base_footprint` 和扫描变换使用 ROS TF。
- 地图点击生成 `map` 坐标目标，发送到 Nav2；里程计视图的旧选点、多点则仍是独立的编码器点动。
- `/map` 加载必须对应网页登记地图 ID 和版本，并核对 map_server 的占据格内容、分辨率、原点和朝向；AMCL 与 SLAM 不能同时作为定位来源。
- 当前导航配置只有静态地图和膨胀层，**没有实时雷达、超声波障碍物避让**。轮径和轮距的落地标定状态仍为未完成，地图定位、导航精度和停车距离必须在现场完成验收。软件停车和软件急停不能替代硬件急停。
- Nav2 当前配置 `allow_reversing: false`。地图目标未填写固定朝向时，使用选点时车头方向作为到点朝向；它不是无朝向到点，也不自动选择倒车。原里程计点动的前进/倒车规则仍保留。

## 页面操作顺序

1. 场地及硬件安全条件确认后，点击“准备传感器输入”。系统只启动缺失的固定服务和受管进程；如果检测到其他里程计源或重复发布者会拒绝继续。其他窗口启动的节点不会被网页停止。
2. 点击“开始建图”，在安全条件下手动低速采集。点击“保存地图”保存网页地图快照，并生成 `/home/norco/h7_mapping_ws/maps/webmap_<地图ID>_r<版本>.yaml/.pgm/.png`。保存期间地图变化会提示重新保存。停止或重新建图只管理网页自己启动的 SLAM。
3. 点击“打开地图”。已有 `test01.yaml`～`test05.yaml` 等可在“主控板 ROS 地图”中选择“导入副本”；导入保留原 YAML/PGM，按原文件阈值转换三态栅格。当前只支持同目录内的 `trinary` YAML + 8 位 PGM，不支持任意路径、符号链接或 scale/raw 模式。
4. 打开网页地图后点击“加载地图并定位”，等待 map_server 和 AMCL active，且当前 `/map` 与选择的版本一致。导入、打开背景和加载定位是三种不同操作。
5. 点击“地图选初始位姿”，在地图中从实际位置拖向车头，核对 X、Y、角度后点击“设置粗定位”。也可选择“全局重定位”；它只触发搜索，不会自动发送零点姿态。静止时可有限频率点击“静止更新”。
6. 等待初始化、协方差、稳定性和扫描贴合检查；对照实车和地图核对位置、朝向、雷达贴合后点击“确认实车位姿”。对称场景可能出现错误收敛，扫描比例不替代人工观察。手动控制、意外位移、数据失效或一条导航任务完成后需再次确认。
7. 点击“启动导航”。开启地图选点后，点击地图只设置目标；可先点击“规划预览”，再明确点击“执行地图目标”。路径规划失败不会发送运动目标。目标必须位于该地图的自由区域。
8. “地图与任务管理”可保存有朝向的航点并组成任务，选择已保存任务后点击“执行选中地图任务”。地图版本变化后任务需复核；地图任务支持 1～20 次循环，依次提交 `NavigateToPose`，不是 `FollowWaypoints`。旧里程计路线的持续循环保持原有规则。

导航时网页按任务设置持续发送监督心跳；连接中断、页面隐藏或退出会请求取消，监督超时会撤销速度授权。每段还受“单点最长时间”（默认 600 s）和“无进展时间”（默认 120 s）约束。停车先关闭速度授权，再请求底盘停车和取消 Nav2。若 Nav2 取消无法确认，禁止新导航，需要停止并重新启动由网关管理的导航进程。所有软件保护都需现场验证。

## 接口

写请求沿用现有 Cookie 和 JSON `csrf`。长操作返回 `job_id`，通过 `GET /api/v1/jobs/{job_id}` 查询；重复 `request_id` 返回同一任务，网关重启后不自动重发旧任务。

- 输入和建图：`POST /api/v1/inputs/start`、`/api/v1/mapping/start`、`/api/v1/mapping/stop`。
- 地图：`GET /api/v1/maps/importable`、`POST /api/v1/maps/import`，以及原有地图保存和版本管理接口。
- 定位：`POST /api/v1/localization/start`、`/initial-pose`、`/global`、`/nomotion-update`、`/confirm`。
- 导航：`GET /api/v1/navigation/readiness`；`POST /api/v1/navigation/start`、`/preview`、`/goals`、`/tasks`；目标的 `/heartbeat` 和 `/cancel`。
- 状态分为 `GOAL_PENDING`、`EXECUTING`、`SUCCEEDED`、`CANCELED`、`ABORTED` 等；Nav2 Humble 的最终成败根据 action status，不从空结果体猜测。ROS goal UUID、地图身份及进度记录在任务结果中。

具体参数和响应见 `docs/openapi_v1.json` 或登录后的 `/api/v1/openapi.json`。不要自动重发运动请求；`request_id` 不可用于不同请求。

## 代码和验证

- 网页：`web/index.html`、`web/h7_gateway_ui.js`、`web/app.js`、`web/navigation.js`、`web/map_manager.js`。
- 接口及网关：`car_base/web_server.py`、`car_base/h7_gateway_runtime.py`、`car_base/h7_ros_adapter.py`、`car_base/h7_motion_interlock.py`。
- 只读桥与地图：`scripts/navigation_view_bridge.py`、`car_base/navigation_data.py`、`car_base/ros_map_import.py`。
- 候选服务：`deployment/h7_nav_gateway/h7-web-gateway.service`，运行目录 `/run/h7-web-gateway` 保留互锁状态，日志和任务数据库分别位于 `logs/h7_gateway` 和 `data/h7_gateway/jobs.sqlite3`。
- 回归与隔离测试材料：`diagnostics/2026-10-28/h7_nav_integration/`。其中 Humble 测试使用独立 ROS 域、模拟地图/底盘/导航服务，不发布 `/cmd_vel`；真实 `test05` 的副本经两个真实 map_server 加载后栅格一致。此类测试不等于实际建图、定位精度、避障或实车运动验收。
