# 网页扫描显示与地图保存

2026-10-27 已在用户确认后正式部署，详细验收见 `diagnostics/2026-10-27/scan_map_files/WORK_STATUS.md`。

## 激光显示来源

网页只读桥接通过 `config/navigation_view.json` 的 `scan_topic` 读取 `/scan_merged`（`sensor_msgs/msg/LaserScan`）。它把有效射线转为二维显示点，叠加到驾驶网格或真实地图；不再订阅 `/points_merged`、前后雷达的原始 PointCloud2，也没有这些话题的回退。

兼容现有网页客户端的 `/api/v1/navigation/pointcloud` 地址继续保留，但其返回的 `sources` 为 `["/scan_merged"]`，`kind` 为 `laser_scan_2d`，因此这里显示的是二维激光扫描而不是完整三维点云。地图、里程计、TF 和融合状态订阅仍用于对齐和状态检查。

## 地图文件

`config/web_maps.json` 将 `export_directory` 配置为 `/home/norco/h7_mapping_ws/maps/`。网页保存、编辑产生新版本时，在目录下写入：

```text
webmap_<完整地图ID>_r0001.yaml
webmap_<完整地图ID>_r0001.pgm
webmap_<完整地图ID>_r0001.png
```

YAML 使用同目录 PGM 的相对名称，并保留分辨率和原点。每个版本有独立文件，已有不同内容文件会触发冲突并阻止覆盖。网页地图名称仍按用户输入显示，地图重命名不改变版本文件名。

数据库继续保存在 `/home/norco/car_controller/data/map_workspace/workspace.sqlite3`，保存地图名称、版本、点位和任务；文件输出不迁移或重建数据库。`scripts/sync_web_maps.py` 可为已有数据库版本补齐文件，不创建新的地图、点位或任务 ID。

## 部署边界

已按 AGENTS.md 第 4 条取得用户确认，部署固定清单的 11 个文件并补齐已有网页地图文件。部署仅重启了网页与只读地图桥接，保留雷达、融合、SLAM 和底盘运行状态，未发送运动命令。

扫描显示可用与导航就绪分别验收。缺少新鲜地图位姿时，网页应提示等待定位对齐，不能将扫描显示正常当作定位、避障或 Nav2 已就绪。
