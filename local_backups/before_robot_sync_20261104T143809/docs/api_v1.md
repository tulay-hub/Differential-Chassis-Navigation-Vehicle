# 灵心 tulay API v1 接入

基础地址为当前已开放的小车地址，如 `http://192.168.66.1:8080`、`http://192.168.30.66:8080` 或上联网地址。仅访问已开放且网络可达的入口。接口定义见 `docs/openapi_v1.json`，登录后也可 GET `/api/v1/openapi.json`。

## 只读调用

在操作电脑项目根目录运行：

```bash
cd /home/tulay/桌面/car
python3 examples/read_chassis_api.py --url http://10.10.24.203:8080 --read health
python3 examples/read_chassis_api.py --url http://10.10.24.203:8080 --read capabilities
```

网页登录密码在提示时输入，不写入命令行。示例只读，不申请运动许可。开发程序可导入 `from car_base.api_client import CarClient`，随后 `login(username,password)`、`status()`、`health()`、`capabilities()`、`close()`。

## 会话与读接口

POST `/api/v1/login` JSON 为 `username`、`password`，响应设置 `car_session` Cookie 并返回 `csrf`、`metadata`、`server_time_ms`。读接口需要 Cookie；写接口同时需要 JSON 中的 `csrf`。会话最多4小时，重新登录或退出会释放该会话的控制。

| 路径 | 内容 |
|---|---|
| GET /api/v1/session | 当前会话、CSRF、限值、档位和动作参数 |
| GET /api/v1/status?since=N | status、trail、trail_reset、sequence、mine、point、metadata、server_time_ms |
| GET /api/v1/health | level、state、reason、checks、faults、control、navigation |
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

方向变化时网页立即发送最新动作，另保留1个有界的紧急方向更新槽，总在途请求不超过5个；旧序号不能覆盖新的回直行指令。普通按住手动控制退出转弯时，角速度制动使用现有每轮加减速上限，两轮先汇合到较低共同轮速再恢复直行速度；可能短暂降速。进入弯道仍遵守用户设置的转向加速度，定时、点选及导航不使用此手动制动策略。

支持 `manual_hold_recovery_supported` 时，普通按住控制的申请响应还包含 `recovery_epoch`。只有前台按钮或方向键仍按住，网页才会在收到 `code=manual_lease_expired` 时使用该代次申请全新的许可和令牌；旧命令不会重试。明确停车、急停、复位或网页服务重启都会使旧代次失效，必须松开后重新按下。松开、失焦、切换页面、故障或反馈失鲜均终止按住输入。定时动作与点选任务不会自动恢复。

恢复请求还携带 `recover_lease`，服务端在同一控制锁内替换同会话、同旧ID的按住许可；不必先单独 release，其他许可不会被抢占。旧许可的迟到命令和 release 对新许可无效。网页仅凭 STOPPING/DISABLED 显示快照不再取消按住动作，也不主动重建许可；由控制请求响应决定恢复。显示通道短暂失败而遥控确认仍新鲜时，保留当前按住动作，里程计显示仍独立检查新鲜度。

底盘反馈的 `manual_resume_allowed` 表示普通手动释放或非目标运动心跳超时的软停车可被新手动输入接续，仍使用加减速限制，不等待三次零速确认。明确停车、任务停止、故障和急停不会开放接续。完全无回复超过前端监督期限仍释放许可；250 ms 网页许可、300 ms 底盘心跳和硬件看门狗保持有效。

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

## 任务到点停留、人工继续和导航日志

保存任务 `POST /api/v1/tasks` 仍携带 `waypoint_ids`，可额外携带同长度、同顺序的 `steps`：

```json
{"waypoint_ids":["点位A的ID","点位B的ID"],"steps":[{"waypoint_id":"点位A的ID","wait_s":5,"require_continue":false},{"waypoint_id":"点位B的ID","wait_s":0,"require_continue":true}]}
```

每一步独立配置，停留范围0～3600秒，旧任务默认0秒且无需人工继续。两项同时启用时，先定时停留再等待人工放行；最终点同样遵守本步骤设置。到达成功后先关闭该段运动授权，配置等待时确认本车停止后开始计时。等待期间维持网页任务监督；取消、反馈/输入失效和监督超时会结束任务，不自动恢复运动。

| 接口 | 说明 |
|---|---|
| GET `/api/v1/navigation/runs?limit=20&cursor=...` | 分页读取导航执行记录，可附加 `map_id`；每页1～50条 |
| GET `/api/v1/navigation/runs/{job_id}` | 计划快照、结果/停止原因及最近200条任务事件 |
| GET `/api/v1/navigation/log` | 当前Nav2日志的固定文件尾部，最多64KiB/200行，敏感行脱敏 |
| POST `/api/v1/navigation/tasks/{job_id}/continue` | 携带CSRF及当前 `wait_token`，仅持有此任务的网页会话可放行 |

状态新增 `ARRIVED`、`SETTLING`、`WAITING_TIME`、`WAITING_OPERATOR`、`CONTINUING`。`WAITING_TIME` 返回 `wait_remaining_s`；`WAITING_OPERATOR` 返回当前步骤专属 `wait_token`。重试使用同一令牌时只确认该次放行，不会跳过下一次人工等待。

执行记录包含任务名、地图身份、计划快照、轮次、步骤、目标、开始/结束时间及原因。事件仅记录状态变化；每任务保留最近5000条、全局最近100000条，详情窗口最多返回最近200条，`events_truncated` 明确提示截取。旧记录可以查看原有终态与原因，不伪造历史步骤。网关重启将未结束记录标记中止，不自动重放运动。

网页“导航任务”中的“导航日志”打开只读弹窗，可选择历史记录、查看时间线、错误及停止原因、当前Nav2运行日志；当前日志片段不代表历史任务当时的完整原始日志。关闭窗口停止日志刷新，不取消Nav2任务。当前页面持有任务且进入人工等待时，显示“继续当前点”。

## 点位持久化与多客户端一致性

地图加点先调用 `POST /api/v1/waypoints` 保存成功，再加入本机任务草稿；失败不加入假点位。点位库在两幅地图共享，所有已保存点位均显示，可点击标记或列表选择并编辑。新增点位不等于保存导航任务。任务草稿按本机、同一访问网址、地图ID和版本保留，刷新只恢复编辑，不自动执行；跨设备共享请保存任务。

点位名称在同一地图的有效点位中唯一，按NFKC、空白合并和大小写折叠校验；数据库 `BEGIN IMMEDIATE` 覆盖检查和写入，多客户端同时提交仍生效。新建可携带 `auto_name:true`，由服务端分配未使用的“任务点 N”；重试须复用同一 `id`。手动重名返回409，不静默改名。历史重名数据保留ID和任务引用，界面附短ID，可逐一改名；不自动删除或合并。

读取/保存点位返回 `edit_token`。修改已有点位时传 `expected_edit_token`；旧值不匹配或旧页面缺少校验标识时拒绝覆盖，提示刷新；同ID且内容完全一致的重试幂等返回。已移除点位不能通过旧请求重新创建。无需给原waypoints表加列。

点位库每5秒低优先级只读同步，也可点“刷新点位”；同步不会自动覆盖正在编辑的表单。其他客户端改动后，该表单仍用原校验标识提交并收到409，刷新、重新选点后才能继续保存。

## 状态重连的历史轨迹分批传输

`GET /api/v1/status?since=N&trail_limit=128` 与 `GET /api/v1/events?since=N&trail_limit=128` 均可指定每包最多返回的历史轨迹点，范围1～256；省略参数保持旧客户端完整返回的行为。底盘状态始终读取当前缓存，不等待历史轨迹补齐。

`trail_more:true` 表示还有历史轨迹；`sequence` 只确认本批已经发出的最后一个点，客户端用该序号继续，不能直接跳到服务端最高序号。全部补齐后恢复普通增量推送。服务器仍保留原3000点轨迹，既不抽稀也不删除。旧游标越界仍用trail_reset通知清空显示，再按批次重建。数据新鲜度与运动心跳规则不变。
