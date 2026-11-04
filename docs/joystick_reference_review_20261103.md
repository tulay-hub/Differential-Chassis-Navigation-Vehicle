# Joystick_Controller 参考工程对照与导航底盘改进建议

审查日期：2026-11-03。对象：当前 `Joystick_Controller` 源码、随代码附带的三份使用说明，以及本轮从小车读取的 Nav2 启动文件与配置。

**证据边界：本轮完成静态源码审查和实机配置只读检查，没有运行对方控制程序，没有发送运动请求，没有修改或部署控制程序。用户提供的飞书正文未能读取：直链读取失败、浏览器超时、公开检索未获得正文，因此以下结论不代表已逐条审查该飞书说明书。**

飞书链接：<https://slamtec.feishu.cn/docx/MNAGdT0N4okN4dxGujBcjsd6nLf>。后续需要文档导出文件或可读取正文才能补齐说明书对照。

**总体判断**

这套工程是对 Slamtec/Poseidon 底盘开放 API 的桌面客户端，包含手柄、电脑遥控、点位巡逻、虚拟墙和虚拟轨道。它通过厂商 API 调用底层导航能力；源码中的界面、模型和 HTTP 调用不能单独为我们的 H7 底盘提供相同算法。

我们已有后台服务、网页多入口、SSE、开放 API、控制权与序号保护、地图与任务数据库、地图版本、回收站及定位会话确认。后续应扩展这些基础设施。

| 参考能力 | 已核实的源码依据 | 我们现有基础 | 推荐补充 |
|---|---|---|---|
| 手柄输入 | `joystick_core.py`、`joystick_controller_demo.py` | 键盘、屏幕按钮、低中高档、手动许可与超时保护 | 接入手柄输入、使能键、死区迟滞和曲线，复用现有控制接口 |
| 最新指令发送 | `UiMotionController._pending` 覆盖旧待发指令，后台线程发送 | 有序并发心跳、序号过滤、换向优先槽、许可接续 | 补齐端到端耗时与停止屏障验证，维持有界队列与最新意图 |
| 到点等待／人工继续 | `PatrolState.WAITING_NEXT`、`continue_next()` | 已有任务点顺序、循环、执行反馈 | 每点等待时间、人工继续、业务任务暂停与恢复游标 |
| 虚拟墙 | 独立线段、真实 ID、编辑冲突检查、写后回读 | 已有地图栅格编辑和版本 | 独立语义图层，转换为 Nav2 实际生效的约束 |
| 虚拟轨道 | Station、Track、方向、曲线、连通性校验 | 当前为顺序点位任务 | 后期增加站点图与路线约束；普通多点任务不等于严格沿轨 |
| 写入对账 | 创建前后查询，超时后重新读取确认 ID | 地图保存与导航任务已有 request_id 幂等 | 超时显示“结果待确认”，回读同一请求结果，不盲目重建 |
| 脱敏接口日志 | `format_curl_request()` 对敏感请求头隐藏 | 已有运行日志、诊断、OpenAPI | request_id/job_id/sequence 关联，失败请求脱敏导出 |
| 数据版本 | 墙编辑前检查是否被外部修改 | 地图编辑已有 expected_revision；点位／任务校验地图版本 | 点位、任务各自增加版本，避免同一地图版本内多端覆盖 |

**第一优先级：实时障碍物进入导航与统一保护链路**

本轮读取的实际启动入口为 `/home/norco/algorithm_ws/install/h7_platform_bringup/share/h7_platform_bringup/launch/navigation.launch.py`，默认参数指向其 `config/navigation/navigation.yaml`，配置解析到源码目录。

发现：全局与局部代价地图均只配置 `static_layer`、`inflation_layer`；控制器配置为 Regulated Pure Pursuit，启用了 `use_collision_detection`，但没有实时扫描障碍物层。启动文件启动控制器、规划器、BT、速度平滑器和生命周期管理器，没有 Collision Monitor。检查时 Nav2 未运行，所以这是部署配置检查，不能替代动态障碍实车验收。

源码快照：[navigation.yaml](/home/tulay/桌面/car/diagnostics/2026-11-03/joystick_review/navigation.yaml:72)、[navigation.launch.py](/home/tulay/桌面/car/diagnostics/2026-11-03/joystick_review/navigation.launch.py:10)。

建议先完成：`/scan_merged` 的时间戳、TF、车体自过滤与观测范围验证；将实时观测接入局部代价地图，需要动态重规划时也接入全局代价地图；完成障碍物标记、清除、传感器过期和足迹碰撞验证。现有控制器碰撞检查依赖代价地图，网页显示扫描不等于代价地图已获得新障碍物。

随后补近距离减速／停止保护。网页手动和编码器到点通过底盘接口运动，不能假定只过滤 Nav2 的 `/cmd_vel` 就覆盖了这些入口。应让所有运动来源经过一致的保护门控，保持既有控制仲裁与停车时限。Nav2 Humble 的 Collision Monitor 支持扫描、点云及 Range 输入，但不提供硬实时安全认证：[官方说明](https://api.nav2.org/nav2-humble/html/md_nav2_collision_monitor_README.html)。

验收应覆盖前进、后退、转弯、移动障碍、移除障碍及扫描过期，并分别验证手动、里程计直达、Nav2 三条路径。先用录制数据与仿真，再按明确的实车试验范围验证。

**第二优先级：独立语义地图**

新增虚拟墙、禁行区和限速区；定位原图继续表示真实环境，约束另存为语义资源和过滤 mask。将虚拟墙直接画入 AMCL 原图可能引入并不存在的定位特征。

Humble 已有 [KeepoutFilter](https://api.nav2.org/nav2-humble/html/classnav2__costmap__2d_1_1KeepoutFilter.html) 与 [SpeedFilter](https://api.nav2.org/nav2-humble/html/classnav2__costmap__2d_1_1SpeedFilter.html)。网页编辑后需生成过滤资源、加载至实际导航配置、回读确认生效；“图上画出区域”不能直接标成“导航已生效”。

资源身份建议使用 `robot_id + map_id + map_revision + constraint_revision`。约束独立版本可以避免每次修改业务边界都重启 AMCL；约束在导航过程中的更新仍需明确的受控应用策略。对方按 IP/端口隔离本地配置的做法不适合作为我们机器人的唯一身份，因为同一小车有热点、有线、公司网多个入口，DHCP 地址也可能变化。

UI 在现有地图管理中增加“点位／虚拟墙与区域／轨道”子页，地图可分层显示；明确显示草稿、已保存、已应用及当前生效版本，保持驾驶页简洁。

**第三优先级：可用的业务任务状态机**

建议第一版采用线性任务步骤编辑器，支持导航、等待若干秒、等待人工继续、完成后停留或返回指定待机点。随后增加任务暂停、剩余步骤恢复、每点速度比例、失败策略及执行历史，不必一开始引入复杂流程画布。

任务运行至少记录 `run_id`、地图版本、当前步骤、轮次、当前导航 action、状态、原因与时间。继续使用当前 SQLite 与 JobRegistry，增加步骤记录和查询接口。暂停应先撤销当前运动并确认终态，恢复时申请新的控制授权，从明确的剩余步骤继续；网络恢复或进程重启不自动重放旧运动。

对方的 `WAITING_NEXT` 很适合取放物料和人工确认场景，可参考 [demo_mode.py](/home/tulay/桌面/car/Joystick_Controller/demo_mode.py:128) 与 [人工继续实现](/home/tulay/桌面/car/Joystick_Controller/demo_mode.py:716)。

**第四优先级：手柄适配与明确接管**

左摇杆前后映射线速度，左右或右摇杆映射角速度，保持 `vy=0`；使用长按使能键、扳机档位、轴校准和迟滞死区。参考 [迟滞死区](/home/tulay/桌面/car/Joystick_Controller/joystick_core.py:484)。

初期可用操作电脑上的 Linux 手柄适配进程，登录现有 API，使用当前许可与序号协议；后端继续负责速度限幅和加减速。网页显示输入设备、使能、控制来源和拒绝原因。浏览器 Gamepad API 有安全上下文限制，不能保证当前局域网 HTTP 页面直接使用；可先检测支持，后续选择 HTTPS 或本地适配：[Mozilla 说明](https://hacks.mozilla.org/2020/07/securing-gamepad-api/)、[受安全上下文限制的功能](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Secure_Contexts/features_restricted_to_secure_contexts)。

导航运行时提供明确的“取消导航并切换手动”流程：请求取消、等待终态、确认控制权释放，再由新的使能输入运动。继续保留当前底盘故障、急停及超时检查；不直接复用对方 800ms 指令时效或其高速档参数。

**第五优先级：接口诊断与多端协作**

保留已有 `/api/v1/health`、`/api/v1/capabilities`、SSE 和 OpenAPI。补充地图约束版本、各导航能力是否真正可用、任务执行记录、请求结果对账及错误码，不再建设第二套并行接口。

地图像素编辑已有版本校验；点位与任务的 UPSERT 当前主要校验地图版本，在同一地图版本下两个客户端仍可能先后覆盖同一对象。增加资源自身的 `revision/expected_revision`，返回冲突而不是静默覆盖。源码：[save_waypoint](/home/tulay/桌面/car/car_base/map_store.py:246)、[save_task](/home/tulay/桌面/car/car_base/map_store.py:278)。

控制诊断建议记录本段接收／执行耗时、序号与 job_id，展示 RTT、反馈年龄、排队数量和丢弃旧指令数量。不同电脑的单调时钟不能直接相减计算单程延迟。高频摇杆和点云日志采样，敏感 Cookie、CSRF、令牌与口令脱敏。

**虚拟轨道后续再做**

可借鉴 [拓扑校验](/home/tulay/桌面/car/Joystick_Controller/virtual_track.py:238)：站点、边、允许方向、首尾连通和缺失资源检查。需要区分“按顺序访问几个点”和“严格沿指定路线行驶”；Navfn 不会自动识别新增的 Track JSON，必须配套路径生成与跟随策略。

本车为差速底盘，对方全向底盘的横移、曲线中任意保持 Yaw 不直接适用。曲线还需校验可跟踪性、轮速和角速度限制、机器人足迹与障碍物；贝塞尔绘图本身不能证明实车能安全跟随。

**参考程序也有不宜照搬的细节**

- [UiMotionController.stop](/home/tulay/桌面/car/Joystick_Controller/joystick_controller_ui.py:111) 清空待发槽后直接发送零速，而工作线程可能已有未完成的 HTTP 速度请求；源码未展示我们现有的序号／代际屏障。需要验证乱序和停止后旧指令到达的情形，不能仅以“队列已清空”推断停稳。这是静态并发风险判断，未做该客户端实测。
- 接管逻辑在发送取消后允许后续手动命令，我们仍需保留本系统的导航终态与底盘控制权检查。
- 本地 JSON 和 IP 分组可参考其轻量实现，但地图、任务与共享语义资源应继续保存在小车服务端数据库。
- `ShortRangeMoveAction`、回充动作等是厂商能力，不会随 UI 复制过来。到站重复精度需要测量和传感器支持；2cm 到点容差不等于2cm真实定位精度。

**建议开发顺序**

1. 实时障碍物层与所有运动来源的保护门控。
2. 虚拟墙／禁行区与保存、应用、生效回读。
3. 到点等待、人工继续、任务历史与受控恢复。
4. 手柄输入适配和明确接管。
5. 站点拓扑、严格轨道及后续精对位。

当前地图保存、首次定位确认、点位与任务数据库、现有遥控和网络入口继续保留。本报告不构成部署或实车运动授权。
