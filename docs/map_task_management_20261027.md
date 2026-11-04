# 地图与任务工作区（2026-10-27）

## 本轮状态

地图、地图位姿和就绪行闪烁的前端修复已经上线。地图保留最后有效图片，更新通过离屏画布一次提交；旧图片错误回调不会覆盖新图。就绪行原位更新，过期定位保留最后数字并明确标记过期，实际控制数据仍失效。详见 diagnostics/2026-10-26/map_task_management/flicker/deployment_final.json。

下列地图管理扩展已于2026-10-27经用户确认正式部署并完成API验收，仅重启 car-web-controller.service 和 car-navigation-view.service。另一窗口正在调整雷达/建图，融合、雷达、SLAM保持当前状态，不清锁、不重启，不发送运动指令。

## 页面使用

1. 驾驶与任务默认显示真实地图。实时建图进入当前已运行的 SLAM 视图，复用现有 /map，不启动第二个 SLAM，也不调用暂停切换服务。SLAM未运行时明确提示未检测到服务。
2. 保存地图：输入名称，保存当前栅格副本到持久工作区。打开地图：选择副本离线查看；这不会切换机器人当前定位地图。返回实时地图恢复实时显示。
3. 显示方式可切换三维点云，拖动旋转、滚轮缩放。只渲染降采样XYZ和底盘矩形轮廓，不加载URDF。
4. 左侧地图与任务管理自动打开最近地图。工具可查看/平移、选取任务点、画障碍、擦除障碍、标为未知。每次最多100笔，画笔半径0.01～1米；保存生成新版本，旧版保留。
5. 选取任务点后点击地图，或填写X/Y和可选朝向。点位可命名、分类、修改、移除。加入任务后调整顺序、循环次数并保存草稿。
6. 地图版本变化或引用点位被移除时，任务显示需复核。任务当前仅保存草稿，不执行map坐标导航；编辑障碍不会立即作用到Nav2代价地图。
7. 原里程计选点和循环路线保留在“驾驶地图 → 编码器里程计 · 检修”，避免与map坐标混用。运动参数始终展开，姿态/轨迹工具仍在原选点上方。

## 数据与接口

默认数据目录 car_controller/data/map_workspace，SQLite workspace.sqlite3。地图、不可变栅格版本、点位、任务均持久保存，部署不覆盖该目录。导出ZIP包含map.png、map.yaml、workspace.json。

所有接口沿用现有登录认证，写操作须同源及CSRF。GET /api/v1/maps、/maps/{id}、/maps/{id}/image?revision=、/maps/{id}/export、/maps/{id}/waypoints、/maps/{id}/tasks。POST /api/v1/maps保存；/maps/{id}/edits版本化编辑；/maps/{id}/rename；/api/v1/waypoints；/waypoints/{id}/archive；/api/v1/tasks。并发编辑返回409，地图编辑请求上限32KiB，其他控制接口仍8KiB。

GET /api/v1/navigation/pointcloud 返回底盘坐标XYZ，最多2000点。只读ROS订阅优先 /points_merged，必要时回退 /livox/points_116 与 /livox/points_197，通过对应时刻TF变换到base_footprint。桥接最多约5Hz更新缓存，网页约2Hz拉取；这是网页降采样显示频率，不改变原始雷达发布频率。缓存超过1秒不作为新鲜点云输出；网页最多保留5秒灰色历史点，然后清除。地图位姿/扫描仍执行0.5秒过期限制。

GET /api/v1/mapping/status只检查SLAM服务存在性和数据状态，不是完整SLAM生命周期管理。当前未接入Nav2 Action执行、切图重定位、SLAM启动/停止或新禁行区约束；这些需要与另一窗口协调后另行实现验证。

## 验证与部署

171项Python单测、62项前端回归、17项模拟HTTP管理场景通过。浏览器实际验证了保存地图、地图取点、任务草稿、栅格新版本与任务复核。1280与390像素宽度无横向溢出。manager_desktop.png、manager_mobile.png为模拟底盘加离线采集地图的预览，不是实车导航验收。

独立小车候选记录在 candidate.json / candidate_acceptance.json。prepare_candidate.py只在logs独立目录创建候选、启动唯一名称的只读订阅者及127.0.0.1临时HTTP服务，结束后退出；不替换生产程序。

明确确认后才执行：python3 -B diagnostics/2026-10-26/map_task_management/deploy_reviewed.py --apply。脚本校验本地、候选和生产源哈希，要求底盘未使能且停稳，备份12个文件，原子替换并重启两个只读/网页服务，检查入口、认证、缓存和底盘进程；失败恢复原文件。安装不修改网络、地图数据目录、驱动器、融合外部项目或SLAM参数。


2026-10-27 补充验收：小车上午刚重启，融合inactive、SLAM与合并云节点未运行，两路原始雷达话题发布者为0。严格实流候选因无点云而中止，未修改生产。显式使用 --allow-offline-fixture 后，独立候选完成最终HTTP保存/导出与新鲜点云缺失响应检查，offline_map_fixture_used=true、cloud_stream_verified=false。昨天成功的30秒实流记录另存 candidate_real_stream_20261026.json（53次有效采样，末帧1917点、197ms），及对应源码清单 candidate_real_manifest_20261026.json。两次验收不能混为当前实流稳定证明。融合恢复与上游实流验收仍按用户要求保留现场状态。


正式部署回执：/home/norco/car_controller/logs/source_backups/map_workspace_20261027T102239。三个入口静态文件校验通过，未登录管理API返回401；登录后地图目录、点云不可用状态、建图状态和OpenAPI通过，12次只读桥接采样在线。底盘PID4069保持DISABLED、无owner、零目标轮速；保护服务PID不变。融合/SLAM/雷达上游保留状态，未发送运动指令。实际浏览器截图通道持续超时，本轮线上UI未获得截图，布局图仍为部署前模拟预览。

随后用户要求驾驶页合并里程计与点云/地图为单一视图，保留网格和点击运动、统一建图工具栏。此项为下一版本地改动，尚未部署。
