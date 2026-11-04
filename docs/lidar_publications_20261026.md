# 当前雷达及下游 ROS 发布清单

核对日期：2026-10-26。通过 norco.local 在主控板进行只读 ROS 图检查和8秒采样，IMU另做5秒轻量复测。未发送运动指令或改变现有服务。

## 话题清单

| 话题 | 消息类型 | 发布节点 | 坐标系 | 实测频率 |
|---|---|---|---|---|---|
| `/diagnostics` | `diagnostic_msgs/msg/DiagnosticArray` | `/fusion/encoder_imu_ekf` | -- | 发布端存在；未测得持续频率 |
| `/fusion/odom_candidate` | `nav_msgs/msg/Odometry` | `/fusion/encoder_imu_ekf` | odom | 30.09 Hz |
| `/fusion/status` | `std_msgs/msg/String` | `/encoder_imu_io` | -- | 2.0 Hz |
| `/fusion/wheel_measurement` | `nav_msgs/msg/Odometry` | `/encoder_imu_io` | odom | 10.03 Hz |
| `/h7_mapping/diagnostics` | `diagnostic_msgs/msg/DiagnosticArray` | `/dual_lidar_fusion` | -- | 发布端存在；未测得持续频率 |
| `/imu/lidar_116` | `sensor_msgs/msg/Imu` | `/encoder_imu_io` | base_footprint | 72.8 Hz |
| `/livox/imu_192_168_1_116` | `sensor_msgs/msg/Imu` | `/livox_lidar_publisher` | livox_frame | 200.03 Hz |
| `/livox/imu_192_168_1_197` | `sensor_msgs/msg/Imu` | `/livox_lidar_publisher` | livox_frame | 200.0 Hz |
| `/livox/lidar_192_168_1_116` | `sensor_msgs/msg/PointCloud2` | `/livox_lidar_publisher` | livox_frame | 10.0 Hz |
| `/livox/lidar_192_168_1_197` | `sensor_msgs/msg/PointCloud2` | `/livox_lidar_publisher` | livox_frame | 10.03 Hz |
| `/livox/points_116` | `sensor_msgs/msg/PointCloud2` | `/lidar_frame_bridge_v3` | lidar_front_left_scan | 10.03 Hz |
| `/livox/points_197` | `sensor_msgs/msg/PointCloud2` | `/lidar_frame_bridge_v3` | lidar_rear_right_scan | 10.03 Hz |
| `/map` | `nav_msgs/msg/OccupancyGrid` | `/slam_toolbox` | map | 0.5 Hz |
| `/map_metadata` | `nav_msgs/msg/MapMetaData` | `/slam_toolbox` | -- | 发布端存在；未测得持续频率 |
| `/odom` | `nav_msgs/msg/Odometry` | `/encoder_imu_io` | odom | 30.1 Hz |
| `/points_merged` | `sensor_msgs/msg/PointCloud2` | `/dual_lidar_fusion` | base_footprint | 10.05 Hz |
| `/points_obstacles` | `sensor_msgs/msg/PointCloud2` | `/dual_lidar_fusion` | base_footprint | 10.05 Hz |
| `/pose` | `geometry_msgs/msg/PoseWithCovarianceStamped` | `/slam_toolbox` | -- | 发布端存在；未测得持续频率 |
| `/scan_merged` | `sensor_msgs/msg/LaserScan` | `/pointcloud_to_laserscan` | base_footprint | 10.05 Hz |
| `/slam_toolbox/graph_visualization` | `visualization_msgs/msg/MarkerArray` | `/slam_toolbox` | -- | 发布端存在；未测得持续频率 |
| `/slam_toolbox/scan_visualization` | `sensor_msgs/msg/LaserScan` | `/slam_toolbox` | -- | 发布端存在；未测得持续频率 |
| `/slam_toolbox/update` | `visualization_msgs/msg/InteractiveMarkerUpdate` | `/slam_toolbox` | -- | 发布端存在；未测得持续频率 |
| `/tf` | `tf2_msgs/msg/TFMessage` | `/slam_toolbox, /encoder_imu_io, /fusion/encoder_imu_ekf` | -- | 发布端存在；未测得持续频率 |

## 当前链路

```text
左前 MID360 192.168.1.116 → 原始点云 + 原始IMU
右后 MID360 192.168.1.197 → 原始点云 + 原始IMU
原始点云 → 单雷达坐标标签转发 /livox/points_116、/livox/points_197
原始点云 → 双雷达处理 /points_merged、/points_obstacles
/points_merged → /scan_merged → slam_toolbox → /map
116原始IMU → /imu/lidar_116 → 编码器/IMU融合 → /odom
```

双雷达节点当前参数为逐点补偿模式、固定参考odom、输出base_footprint、发布目标10Hz、3cm体素、0.5–20m范围和车体过滤。/points_obstacles是高度0.03–1.8m的障碍候选点。

/scan_merged使用/points_merged，选取高度0.25–1.2m，360度共720条射线，量程0.5–20m。/map分辨率0.05m，更新间隔2s，本次为157×161格。

本次/points_merged约32890点/帧，/points_obstacles约14941点/帧；点数会随场景和过滤变化。点云和扫描时间戳年龄约0.10–0.20s，融合/odom约0.037s。

原始点云字段为x/y/z/intensity/tag/line/timestamp，融合点云增加sensor_id。/livox/points_*及/points_*和/scan_merged发布为BEST_EFFORT；订阅时匹配相应QoS。

map_metadata、诊断和SLAM可视化话题列出的发布端，不表示已经验证持续消息或算法效果。原始IMU与修正角速度不是完整的姿态定位。当前map已有实际消息，但本次未验收地图精度或自动导航。

## 验证记录

`diagnostics/2026-10-26/lidar_publications/report.json` 包含完整节点、话题、QoS、帧、数据年龄与消息数量；`imu_rates.json` 为轻量复测。

此次底盘前后状态：{"process_id": 4167, "state": "DISABLED", "owner": null, "physical_target_rpm": [0.0, 0.0]}；{"process_id": 4167, "state": "DISABLED", "owner": null, "physical_target_rpm": [0.0, 0.0]}。
