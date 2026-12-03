# 灵心 tulay API v1 接入

基础地址为当前已开放的小车地址，如 `http://192.168.66.1:8080`、`http://192.168.30.66:8080` 或上联网地址。仅访问已开放且网络可达的入口。接口定义见 `docs/openapi_v1.json`，登录后也可 GET `/api/v1/openapi.json`。

## 只读调用

登录网页并打开「API 接入」。按路径、方法或用途搜索接口，点击每行右侧的「使用示例」查看 Python 调用、请求 JSON 和响应格式。打开示例只读取接口说明。PNG、ZIP 和 SSE 接口分别展示文件保存或流式读取方法。使用有状态接口时，从自己的会话取得地图 ID、版本、许可或等待令牌。

在操作电脑项目根目录运行：

```bash
cd /home/tulay/桌面/car
python3 examples/read_chassis_api.py --url http://norco.local:8080 --read diagnostics
python3 examples/read_chassis_api.py --url http://norco.local:8080 --read navigation_log
```

网页登录密码在提示时输入，不写入命令行。示例只读，不申请运动许可。开发程序可导入 `from car_base.api_client import CarClient`，随后 `login(username,password)`、`status()`、`health()`、`capabilities()`、`close()`。

## 会话与读接口

POST `/api/v1/login` JSON 为 `username`、`password`，响应设置 `car_session` Cookie 并返回 `csrf`、`metadata`、`server_time_ms`。读接口需要 Cookie；写接口同时需要 JSON 中的 `csrf`。会话最多4小时，重新登录或退出会释放该会话的控制。

| 路径 | 内容 |
|---|---|
| GET /api/v1/session | 当前会话、CSRF、限值、档位和动作参数 |
| GET /api/v1/status?since=N | status、trail、trail_reset、sequence、mine、point、metadata、server_time_ms |
| GET /api/v1/health | level、state、reason、checks、faults、control、navigation |
| GET /api/v1/diagnostics/status | 读取 `speed_protection.state`、安全门原因、输出速度及数据年龄 |
| GET /api/v1/ultrasonic | 六路 `sensors` 的状态、数据年龄和估算距离，见 `unit_confirmed` |
| GET /api/v1/navigation/runs?limit=20 | 按新到旧列出任务，使用 `next_cursor` 查询下一页 |
| GET /api/v1/navigation/runs/{job_id} | 单次导航的状态、停止原因及已保存的步骤事件 |
| GET /api/v1/navigation/log | 导航进程最近的运行日志，可跨任务。指定任务的停止原因应查该任务详情 |
| GET /api/v1/capabilities | 版本、遥控能力、限制、当前导航边界 |
| GET /api/v1/network | 接口地址和实际监听入口 |
| GET /api/v1/events?since=N | SSE，事件名称 status；JSON含状态、轨迹及 sent_at_ms，不反复发送metadata |

轨迹点为 `[序号,x米,y米,yaw弧度]`，`trail_reset=true` 时应重建显示轨迹。反馈和网页缓存年龄均以秒表示。`point` 是本会话任务结果，不是全局其他用户任务详情。SSE每会话最多1路、全服务最多4路，满时返回429；可使用普通状态查询。SSE数据不延长控制许可或任务监督。

## 运动调用规则

1. 先读健康与限值，确认状态和场地条件。
2. POST `/api/v1/control/acquire`；普通遥控可发 `{csrf}`，定时点动附加 `duration_s`（0.2–10）。返回 `waiting=true` 表示尚未获得许可，须等待停稳后再申请。
3. 成功返回 `lease` 和一次性 `token`。POST `/api/v1/control/command` 的字段为 `csrf,lease,token,action,linear_mps,angular_radps,linear_accel_mps2,angular_accel_radps2`。
4. action 为 forward/backward/spin_left/spin_right/arc_left/arc_right。建议约70ms发送一次，每次必须使用响应中的新token。许可250ms过期；速度仍受底盘限值和斜坡约束。
5. 响应丢失/超时后禁止重发旧运动请求。停止发送并释放许可，确认底盘停稳后由调用方明确开始新的任务。
6. POST `/api/v1/control/release` 携带当前 lease，释放本会话；POST `/api/v1/control/stop` 请求全局停车；estop锁定软件急停，reset明确复位且不自动运动。

SDK `CarClient.jog(action,seconds,**profile)` 用于明确请求的短时运动，自动申请、按时发送、最后释放；不是导航控制器。`command()` 响应丢失时会消费本地令牌，第二次调用不会重发旧令牌。

网页另可在申请手动或定时许可时发送 `manual_sequence:true`。服务端确认后，该租约使用固定 `token` 和从 0 开始递增的 `sequence`；较旧或重复的序号返回 `accepted:false`，不执行、不延长许可。网页每 80 ms 最多保持 4 个在途请求，断开输入后主动 release；服务端手动许可仍为 250 ms，底盘命令超时仍为 300 ms。该协议不适用于选点或多点任务；旧 SDK 继续使用原有单次令牌协议。

## 网页地图导航任务

驾驶页和地图管理页共用一个任务编辑器，地图点击只添加草稿点，不申请控制权或开始运动。保存点位与任务后，明确执行时调用 `POST /api/v1/navigation/tasks`；单点任务也使用这条接口。`GET /api/v1/capabilities` 的 `navigation.web_goal_mode` 为 `nav2_map_frame`，坐标为 `map`。导航就绪状态以 `/api/v1/navigation/readiness` 为准，`/health` 只检查底盘反馈和控制服务健康，不能代替定位及 Nav2 检查。

`POST /api/v1/tasks` 保存 `waypoint_ids`（1–20 个点）、地图 ID、版本及 `loops`。点位 `yaw_rad=null` 表示不指定末端角；固定角度仍按弧度提交。`loops=1..20` 表示有限圈数，`loops=0` 为持续循环。执行接口提交 `task_id`、地图身份、`control_epoch`、`request_id` 和监督/逐点超时；通过 `/api/v1/jobs/{job_id}` 读取 `point_index`、`point_count`、`lap`、`loops`。任务依次使用 `NavigateToPose`，不是 `FollowWaypoints`。每点完成后关闭速度授权，下一目标接受后再授权；取消、断线、心跳过期或逐点超时会停止循环，不自动恢复。

操作顺序与当前候选改动见 `docs/map_overlay_tasks_20261029.md`。地图任务需要真实定位和 Nav2 就绪，打开背景图本身不会启动定位。位置任务使用 `PositionOnlyGridBased` 和 `position_only_goal_checker`，固定朝向使用原规划器与检查器。两者均可按已加载静态地图绕障；当前导航配置没有实时障碍物层，且不支持自动选择倒车。

## 地图显示与低延迟读取

GET `/api/v1/navigation/status?scan_points=0` 只省略扫描点数组，保留 `scan.age_s`、`scan.point_count` 和所有就绪检查；不传参数仍返回原完整格式。扫描坐标单独从 `/api/v1/navigation/pointcloud` 获取，来源仅为 `/scan_merged`。驾驶页状态约 5 Hz，运动期间约 3.3 Hz，扫描约 2 Hz；同页两类显示请求互斥，画布合帧且最多 20 FPS。原底盘 SSE、手动心跳、250 ms 租约及 300 ms 底盘超时不变。

地图来源按 `/map`、`/cartographer/map` 顺序选取已收到数据的唯一发布者。`map.source_reference` 标识话题、发布端和坐标系；同源地图内容更新保持该标识，发布端更换会改变标识。此信息用于显示关联，不替代 Nav2 对已加载地图版本的核验。旧地图的“仅对齐显示”仅保存在本页，不写 `/initialpose`、TF、ROS 里程计或数据库，也不会使导航就绪。显示层可将上次对齐淡化保留 1.5 秒，控制转换仍要求新鲜位姿。

## 可恢复删除与名称唯一

地图名称按车辆范围唯一，任务名称按地图范围唯一；比较时执行 Unicode NFKC、空格合并和大小写归一。既有重名不会自动改名。冲突返回 HTTP 409，恢复时可以提供新名称。

| 路径 | JSON / 作用 |
|---|---|
| POST /api/v1/maps/{map_id}/archive | `csrf,expected_revision`；将地图移入回收站 |
| GET /api/v1/maps/archived | 查询回收站地图 |
| POST /api/v1/maps/{map_id}/restore | `csrf,name?`；恢复地图 |
| POST /api/v1/tasks/{task_id}/archive | `csrf,map_id`；将任务移入回收站 |
| GET /api/v1/maps/{map_id}/tasks?archived=1 | 查询该地图的回收站任务 |
| POST /api/v1/tasks/{task_id}/restore | `csrf,map_id,name?`；恢复任务 |

地图删除仅记录独立 `map_archives` 表，保留地图版本、图片、点位、任务和导出文件；任务删除使用已有 `archived` 字段。原 `maps` 六列未改动。正在定位使用的地图、运动或模式切换期间拒绝删除；网关状态无法即时确认时也拒绝操作。API 不提供永久清空回收站。

## 保留的编码器点动接口

检修调用方申请许可时传入 `target:{x_m,y_m,yaw_rad?}`，或 `route:[...]` 与 `loops`，二者不能混用，也不能与定时动作混用。单点、路线相邻段及循环闭合段上限由 `max_point_distance_m` 给出，当前配置为 5 米；底盘其他距离命令的独立限制不变。0圈表示持续循环。返回 goal_token 后，POST point_start 需含 lease、goal_token、递增sequence及速度/加速度四项；之后 point_heartbeat 需 lease、goal_token、递增sequence。监督间隔建议约200ms，允许超时由 supervision_timeout_s（0.5–30秒）决定。

这些坐标是底盘编码器局部坐标 `wheel_odometry_local`，不是融合后的 ROS `/odom` 或 SLAM `map`；当前没有障碍规划。任务状态通过 status.point 获得。Nav2 地图导航使用独立资源、地图 ID 和版本，并通过 `/api/v1/navigation/readiness` 检查网关是否在线；不能把现有点动接口当作地图导航。新接口和使用顺序参见 `docs/h7_web_navigation_integration_20261028.md`。

## 错误与兼容性

400 参数/状态不满足，401未登录，403 CSRF或来源拒绝，429推送连接已满，503服务/通信不可用。错误正文保留 `{error:说明}`。旧 `/api/*` 接口继续兼容。所有v1控制请求仍使用同一套互斥与停车机制；没有增加第二个串口拥有者。
