# 编码器 + Livox 116 IMU 融合

独立部署目录：`/home/norco/encoder_imu_fusion`。复用 car_controller 的编码器反馈；不重新打开电机串口，不发布速度指令。

## 数据流

`car-base-ros2` → `/wheel/odom` → `/fusion/wheel_measurement`（仅融合前向速度 vx）

`/livox/imu_192_168_1_116` → 原传感器坐标零偏扣除 → 使用116安装TF旋转 → `/imu/lidar_116`（仅融合绕车体Z轴角速度）

两路数据 → robot_localization EKF → `/fusion/odom_candidate` → 输入时效检查 → `/odom` 和唯一的 `odom → base_footprint` TF。

EKF 的 publish_tf=false，最终TF由 fusion_io 单一发布。轮式原始姿态、编码器角速度、横向速度零约束、IMU单位四元数和加速度均不参加融合。万向轮引起的实际横向滑移仍不可观，不能声称本工程消除了位置漂移。

## 关键处理

- 实测原IMU约200Hz，frame_id为通用livox_frame，协方差全零。
- 用topic明确锁定116，使用lidar_front_left_scan的旋转，而非盲目使用原frame_id。
- 原驱动加速度为g；本工程不使用加速度，也不使用未经估计的绝对姿态。
- 静止采样30秒得到陀螺仪零偏；启动时不会自动重新校零，避免把真实转动当偏置。
- 发布纠正IMU时明确标记姿态和加速度不可用，角速度保留rad/s。
- IMU约100Hz，融合输出目标30Hz；轮速方差是可调名义值，不是精度承诺。
- 一路输入变旧时暂停最终odom/TF；输入丢失超过2秒会锁定故障，需车辆静止后重启。EKF内部预测输出不直接作为健康里程计发布。
- 启动必须静止，并以当前轮式位置和航向初始化。重启仍可能丢失上次累计修正，运行SLAM时不要随意重启。

## 管理

```bash
sudo systemctl start car-encoder-imu-fusion
sudo systemctl status car-encoder-imu-fusion --no-pager
journalctl -u car-encoder-imu-fusion -n 40 --no-pager
source /opt/ros/humble/setup.bash
ros2 topic echo /fusion/status --once
```

启动前先启动现有雷达驱动、底盘ROS桥和机器人描述。该融合服务默认不设置开机启动，防止未启动雷达时接管里程计。

## 重新校零

先停车，停止融合服务；保持雷达温度稳定及车体静止，执行：

```bash
source /opt/ros/humble/setup.bash
python3 /home/norco/encoder_imu_fusion/scripts/calibrate_bias.py --wheel-topic /wheel/odom --seconds 30
sudo systemctl start car-encoder-imu-fusion
```

## 验证

```bash
source /opt/ros/humble/setup.bash
python3 /home/norco/encoder_imu_fusion/scripts/verify.py --topic /odom --seconds 30 --output /home/norco/encoder_imu_fusion/logs/check.json
ros2 run tf2_ros tf2_echo odom base_footprint
```

静止验证不能替代转向验证。用遥控分别左转、右转和直行，比较wheel和fused的转角、实际车头方向。不要通过手动发布cmd_vel做无人值守验证。

## 回退

`sudo /bin/bash /home/norco/encoder_imu_fusion/rollback.sh`

该脚本停止融合，移除本工程创建的底盘ROS桥drop-in，并重启底盘ROS桥，恢复其原配置的/odom与TF。不会重启电机控制守护进程。
