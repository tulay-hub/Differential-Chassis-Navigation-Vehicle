# 本地与实机版本差异核对

> 同步状态更新：已于 2026-11-04T14:42:39.973971+08:00 完成本地与实机源码对齐。下文12项差异是同步前的历史记录。当前基线见 `LOCAL_BASELINE.md`；原本地代码和未部署候选见 `/home/tulay/桌面/car/local_backups/before_robot_sync_20261104T143809`。

日期：2026-11-04。只读读取实机文件并按SHA256与本地比较，不覆盖源码、不重启服务、不部署。文件可能被其他窗口继续调整，本结果是读取时快照。

## 比较对象与范围

1. 本地 `/home/tulay/桌面/car`。
2. 小车 `/home/norco/car_controller`。
3. 小车实际网关包 `/home/norco/algorithm_ws/src/web/h7_web_gateway/h7_web_gateway`。

哈希统计范围为前两者的 car_base、web、config、scripts、deployment 中的 py/js/css/html/json/yaml/sh/service/xml；不包含完整模型、测试、文档、日志、数据库、构建目录或第三方依赖。实际算法网关包另做同名文件比较。

共同文件 82 个，其中 70 个相同，12 个不同。

## 12个不同文件

| 文件 | 差异 | 分类/影响 |
|---|---|---|
| `car_base/api_contract.py` | 本地多出轨迹分页参数 trail_limit 和对应API说明 | 本地未部署候选，应与前后端分页实现一起审查 |
| `car_base/h7_gateway_core.py` | 本地与car_controller兼容副本不同；实际algorithm_ws版本另有Cartographer互斥识别与转角进展 | 应以实际算法包为业务基线 |
| `car_base/h7_gateway_runtime.py` | 实际algorithm_ws含新的状态快照复用、定位采样窗口、受管组件、控制来源固定、停止现场、所有点交接等 | 直接覆盖可能回退最近修复 |
| `car_base/h7_ros_adapter.py` | 实际算法包使用ROS包安装资源路径，另有桥状态回调组隔离 | 需要保留包结构适配与并发修复 |
| `car_base/navigation_data.py` | 实机在本地初版修复基础上增加有界单文件读取、数据类型与计时校验、结构化snapshot_error和输入时序信息 | 实机更新，应回收为共享基础模块 |
| `car_base/ros_bridge.py` | 实机使用feedback_timestamp.py保留真实反馈采样时刻，过滤重复/倒退/异常时间戳 | 实机更新；本地缺少该依赖文件 |
| `car_base/web_server.py` | 本地支持trail_limit=1..256、trail_more和分批sequence确认；实机仍返回完整待补轨迹 | 本地未部署候选 |
| `config/web_network.json` | router_admin_ip和router_mode不同 | 现场配置不应随整包代码覆盖 |
| `scripts/prepare_navigation_urdf.py` | 实机生成导航URDF时额外读取雷达和超声波v3固定关节配置 | 本地旧脚本重新生成可能漏传感器TF |
| `web/app.js` | 本地状态读取请求带trail_limit=128，实机未带 | 与本地轨迹分页候选配套 |
| `web/index.html` | 本地静态资源缓存后缀为status-pages，实机为task-point-sync-body；telemetry缓存标识也不同 | 缓存版本不等于完整构建版本 |
| `web/telemetry.js` | 本地SSE和HTTP回退读取带trail_limit=128，实机未带 | 与本地轨迹分页候选配套 |

## 实际algorithm_ws网关与本地副本的重要差异

- h7_gateway_runtime.py：本地deque(maxlen=25)，实机按时间保留定位采样，减少多客户端高频查询挤掉稳定窗口；status支持复用同一次snapshot；公共输入使用h7-platform-odometry等服务；新增输入/模式停止与建图来源检查；固定任务的IPC控制来源；解析当前任务段Nav2日志；等待与执行保存更完整停止现场；所有任务点含零停留点均确认控制权释放和三份不同时间戳的新鲜零速反馈；进展监督计入转角。
- h7_gateway_core.py：实际包新增Cartographer节点集合参与互斥检查，并增加observe_rotation进展计算。
- h7_ros_adapter.py：实际包通过ament包索引读取不指定朝向行为树，避免离开源码目录后找不到资源；桥状态订阅使用独立互斥回调组。
- h7_process_manager.py：实际包对mapping停止只向ros2 launch发SIGINT，避免对子进程重复发送导致DDS退出被二次打断。
- h7_system_services.py：实际包按当前平台服务范围适配，不与旧服务清单等同。
- 两个包的import路径和__init__.py结构也有正常差异；文件字节不相同不一定代表功能缺陷，不能机械替换包文件。

以上实际网关文件与car_controller下同名兼容副本也不一致。因此需要区分本地副本、实机兼容副本、实际启动包三个位置。

## 实机额外文件

- car_base/feedback_timestamp.py：ROS反馈采样时间戳过滤，本地目录尚缺。
- scripts/start_vnc_desktop.sh、scripts/vnc_clipboard_bridge.py：实机桌面/VNC辅助，不属于底盘运动核心。

本地另保留旧部署文件 deployment/car-navigation-view.service、deployment/h7_nav_gateway/h7-web-gateway.service。实机对应职责已由h7-platform-telemetry和h7-platform承接，旧服务名不能作为当前启动状态判断依据。

## 没有差异的主要核心

本次确认 controller.py、hardware.py、model.py、ipc.py、map_store.py、config/base_controller.json，以及web/console.js、map_manager.js、task_log.js在本地与car_controller中一致。不能将“版本不统一”理解为所有代码都过时。

## 不存在简单同名对应的算法配置

当前雷达、Cartographer、AMCL、Nav2配置和启动文件以algorithm_ws/src/bringup/h7_platform_bringup为实际入口。该完整工作空间没有作为本地car下统一的正式源码目录；一些阶段候选位于diagnostics，不能自动当成已部署版本。例如本次实际Nav2位置容差5cm，之前候选有2cm。

同一main配置相同也不等于启动参数相同：实际ROS桥使用/home/norco/encoder_imu_fusion/config/base_controller_encoder.json，发布/wheel/odom并关闭该节点的odom TF；再由raw_encoder_odom统一发布/odom和TF。

## 建议的基线方式

以当前实机运行源码、配置、systemd和依赖版本建立带哈希的完整基线；将本地已有未部署候选单独保存或分支化，再把实机新修复回收到正式开发目录。现场网络配置、地图/数据库、日志和认证文件与代码分开管理。发布时记录构建ID/提交号、文件清单、参数及回滚点，不能只依赖界面v1.0.0。

此步骤不能直接用“全量上传本地”或“全量下载覆盖本地”替代：前者会回退实机修复，后者会丢失本地未部署候选。本文仅报告差异，未执行任何同步。

## 原始证据

`diagnostics/2026-11-04/version_baseline_diff/manifests.json` 保存本次哈希清单；同目录`.diff`文件保存已重点核对的文本差异。网络配置只列出不同键名，未导出凭据。


后续参数复核：2026-11-04，Nav2文件修改时间13:56:59之后查询到运行中的两种目标xy_goal_tolerance均为0.02 m（2 cm），文件也为0.02 m。上文5 cm仅指先前比较时的快照，不再代表当前值。手动编码器到点仍为0.02 m。
