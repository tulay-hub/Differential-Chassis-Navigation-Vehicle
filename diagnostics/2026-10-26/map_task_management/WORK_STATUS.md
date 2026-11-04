# 当前任务状态（2026-10-26）

工作区 /home/tulay/桌面/car，非Git仓库。每次工具前中文说明，关键操作后先报结果。禁止子代理（用户未授权）。生产部署需明确确认；普通本地编辑/测试可直接做。

## 已完成并上线
- 真实ROS地图、地图位姿、二维扫描、导航就绪缓存与Web/API。
- 修改 car_base/navigation_data.py、web_server.py、api_contract.py；新增 scripts/navigation_view_bridge.py、start_navigation_view.sh、config/navigation_view.json、deployment/car-navigation-view.service、web/navigation.js；UI新增地图与定位分区。
- 融合候选来自 integration/encoder_imu_fusion/scripts/fusion_io.py 与 fusion_watchdog.py，部署到 /home/norco/encoder_imu_fusion/scripts。三个回调组+MultiThreadedExecutor3，订阅depth1，保持新鲜度与2秒锁存，不自动清锁。
- 用户明确确认部署后已安装。备份 /var/backups/norco-navigation/20261026T161020。首次因可选无线入口异步监听等待不足失败，已自动回滚并修正脚本后成功。
- 运行服务 car-navigation-view.service 读取ROS写 /run/norco-navigation-view；car-web-controller、融合已按确认重启，其余保护PID未变。
- 后续UI已部署：运动参数不折叠；clearTrail/setOrigin/restoreOdom和zoomIn/zoomOut/centerMap/fitMap统一在选点上方。备份 /home/norco/car_controller/logs/source_backups/navigation_layout_20261026T162545。
- 默认light、旧数字字体、顶部电量40-58.4V估算、诊断距上次驱动反馈均保留。

## 当前硬件状态与用户约束
- 部署后180秒 /odom29.97Hz /scan9.80Hz，无融合锁存；scan曾一次3.71s间断。
- 后来再次发现融合锁存，日志16:21:31 IMU age2.417s，16:21:32 raw gap3.565s，16:23:20 gap2.270s，16:28:51 gap2.191s。轮数据正常，最大发布阻塞仅0.036s。
- 用户明确确认有另一个窗口在调整雷达/建图，随后选择“还在调整，先保留当前状态”。必须保持当前融合/雷达/SLAM状态，不再重启或清锁；不覆盖另一个窗口配置。不能声称融合已最终稳定修复。
- 新用户要求：驾驶与任务的地图要支持建图、保存地图、打开地图、实时点云；左侧要地图与任务管理，编辑地图和任务点。继续在本地和隔离候选实现，新增后端/ROS桥接部署需新的具体确认。当前还未实现这些新功能。

## 下一步设计
- 把真实地图/点云工作区移进驾驶与任务；原编码器地图保留为检修视图，其功能按钮仍在选点上方。左侧navigation分区改成地图与任务管理。
- MapStore用SQLite版本化地图/栅格编辑/命名点位/任务草稿；保存当前NavCache PNG及YAML导出，打开保存地图查看编辑不伪称ROS定位已切换。任务绑定地图ID/版本，不向旧point_goal发map坐标。
- 真正PointCloud2降采样视图，区别现有LaserScan。优先merged，必要时两路corrected云变换base_footprint；有map TF才能叠加地图，否则独立底盘坐标点云。桥接新增订阅要隔离候选测试，不立即修改生产。
- 建图入口复用现有SLAM；不创建第二个map→odom发布者。已读实机服务接口，Pause.srv无请求参数、response bool status，是toggle，不可伪装幂等start。暂不调用Pause/Serialize/Deserialize任何实机写服务。
- 已浏览官方slam_toolbox仓库README及Humble暂停问题issue745，说明async Humble暂停可能不可用，需要以实际源版本验证，不复制Jazzy。接口记录 slam_interfaces.json。

## 工具/进程
- SSH: ssh -S none -i /home/tulay/.ssh/id_ed25519_car_norco -o HostKeyAlias=192.168.66.1 -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=8 norco@norco.local 。当前10.10.24.203；热点66.1，有线30.66。sudo -n可用。不要改网络。
- 生产 /home/norco/car_controller；外部 /home/norco/encoder_imu_fusion 和 /home/norco/h7_mapping_ws。Humble在/opt/ros/humble。电机RS485 Modbus，不是CAN。
- 本地仿真预览仍在运行：exec session93174，python3 -B diagnostics/2026-10-26/navigation_link/run_preview.py，127.0.0.1:18781。模拟底盘+真实地图离线采样，不能当实车截图。密码simulation-only。结束时只关闭自己的这个进程。
- CUA浏览器2 IAB；当前最后本地layoutPreview tab23可能在新用户消息后失效，遇stale用同browser新tab，不重新选browser。可用fontViewport浏览器viewport句柄，最后已reset；navigationFs文件句柄可能仍存。原真实网页norco.local自动UI访问此前超时，HTTP/SSH可达。
- 所有浏览器操作用CUA，不用Playwright CLI/CDP。截图实际viewport首次resize容易捕获过渡，应分开设置与截图并reset。当前截图 diagnostics/2026-10-26/navigation_link/map_preview.png（手机，离线地图）、layout_refinement/preview.png（桌面常展开/工具栏）。
- Node工具 /home/tulay/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node（node不在PATH）。Python3系统可跑本地测试。
- 凭据不能写文件或echo。已存在Web密码只通过getpass+write_stdin临时使用，成功验收资料 live_api.json 无凭据。

## 验证/资料
- 163 Python单测、53前端（26input8odom7network7telemetry5navigation）、8地图HTTP集成通过；细化data_ready/过期处理后相关10Python+5JS复测通过；布局后26+8复测通过。
- tests/test_navigation_view.py（10）、tests/test_web_navigation.cjs（5）、tests/integration_navigation_view.py（8）。
- navigation_link/candidate.json 当前候选 /home/norco/car_controller/logs/navigation_candidate_20261026T155627，candidate_acceptance.json实流60秒通过。候选console后追加模式标签已同步，源hash与正式匹配；后来布局index/css已变，最终hash在layout_refinement/deployment.json，不能重跑旧整体installer。
- navigation_link/deployment.json成功回执；postdeploy_runtime.json180s；recurrent_fault.json再次锁存；scan_gap_check.json当前故障缓存；runtime_before.json、before/fusion/*、before/runtime/*备份。
- 当前navigation API仅GET /api/v1/navigation/status, /pose, /api/v1/maps/current, /current/image，均登录认证，地图缓存与图片版本，位置过期null，navigation_ready/execution_enabled始终false。health.navigation.live。
- WebApp constructor已增加navigation_cache；tests/web_test_support.py模拟启动--navigation-cache隔离真实cache。Handler JSON POST体限8192，CSRF校验后路由；新管理写接口必须沿用认证CSRF且不能触发底盘运动。

## Memory
本轮读过MEMORY.md:48-54、64-64（保持管理网络），final如使用这些记忆应附一个citation，rollout id01a158a3-e564-7593-aae8-12ff4f044f8f。不要修改记忆目录，用户未要求。


## 2026-10-27 最新工作（优先于旧阶段说明）
地图管理扩展已实现：MapStore SQLite版本/点位/任务草稿、管理API/OpenAPI、驾驶页真实地图/保存/打开/XYZ点云、左侧地图与任务管理。12个源文件全部与 candidate.json 对应；新功能尚未正式部署。部署入口 deploy_reviewed.py --apply 已准备，必须用户明确确认后才能执行，仅重启 car-web-controller 和 car-navigation-view，禁止旧 navigation_link/install_candidate.py。备份不碰 data/map_workspace。
171 Python单测、62前端回归、17模拟HTTP通过；最终API契约相关复测见当前执行结果。浏览器模拟预览完成地图保存/自动打开/取点/任务/画笔版本/任务复核，1280和390宽度无溢出，截图 manager_desktop.png / manager_mobile.png。预览进程 exec53221，127.0.0.1:18781，标签workspacePreview24；使用模拟底盘和离线地图，不能当实车导航。
10-27主控板刚启动，fusion inactive，ROS仅basebridge/navigation/robotstate/lidar_frame；原始雷达话题发布者0，/points_merged未发布、无SLAM/map。保持现场状态，不启动任何上游。独立候选 --allow-offline-fixture 完成最终HTTP写/导出和点云不可用状态；candidate_acceptance.json清楚标记离线测试。10-26的实流成功记录另存candidate_real_stream_20261026.json和manifest；不能报告今天已恢复实时地图/融合。
闪烁热修复此前已上线；新功能待确认部署。菜单实时建图复用已有SLAM，不启动节点；打开保存地图仅离线查看，不切定位；任务仅草稿不执行Nav2。资料见 docs/map_task_management_20261027.md。

最终候选源hash12/12一致，当前SSH核实地址10.10.24.178（norco.local解析），原.203失效。部署脚本可 --host 指定已验证IP，仍pin原主机密钥；无 --apply 拒绝操作。网页/只读桥接正式部署仍待确认，所有上游仍保持。

用户已明确确认并正式部署地图管理12文件，deployment.json成功，备份/home/norco/car_controller/logs/source_backups/map_workspace_20261027T102239；登录后API验收live_api.json成功。保护PID未变，fusion仍inactive，不启动上游。当前新任务：单一驾驶画布，保留里程计网格/点击移动，将XYZ点云和SLAM地图叠加背景、建图工具合并。尚未实现/部署新合并版。
另一台Ubuntu同Tenda_E3D560能打开10.10.24.178:8080但norco.local不能，已定位名称解析类别；本机avahi+libnssmdns+mdns4_minimal正常，其他客户端具体配置待检查，不更改机器人网络。

统一驾驶版已本地实现：仅一个#map画布，原网格/轨迹/控制加点云及建图背景，工具栏合并。6前端文件，68前端检查与浏览器1280/390验收通过。正式部署待本轮新确认，脚本 diagnostics/2026-10-27/unified_drive/deploy_reviewed.py --apply（静态替换，不重启服务），candidate.json已有6文件HTTP/源hash校验。预览exec60729、http://127.0.0.1:18782，模拟底盘+明确标识的旧采样回放；CUA unifiedPreview tab26，截图desktop/mobile.png。保存地图不能控制、返回实时恢复；控制申请或运行中不能切离线。另一台Ubuntu域名步骤见docs/ubuntu_mdns_client.md，尚未在其上执行。

统一驾驶版已获用户明确确认并正式部署成功。备份/home/norco/car_controller/logs/source_backups/unified_drive_20261027T115055，三个入口6文件HTTP200+hash，全部服务PID保持、无重启、无运动命令。底盘PID4061 DISABLED，无owner，目标轮速0。来源代码6文件已冻结与线上一致；本地预览60729/18782为模拟回放，可保留审阅。登录只读验收正在写unified_drive/live_api.json，勿声称上游已恢复，融合仍保持。

最终实机只读复验通过：{"authenticated_api_verified": true, "mapping_running": true, "cloud_available": true, "map_samples": 12, "pose_samples": 0, "data_ready_samples": 0, "samples": 12, "cloud_age_s": 0.5373320840003544, "base": {"state": "DISABLED", "owner": null, "physical_target_rpm": [0.0, -0.0], "process_id": 4061}}。上游此时已有真实地图/新鲜云、建图状态运行，本轮未启停上游（不要继续沿用此前无数据的旧结论）。统一版已正式部署完成，6文件hash一致，前端68检查/浏览器单画布/桌面手机通过；原控制算法与无避障边界保留。新模拟预览60729准备结束，截图保留。
