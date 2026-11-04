# Dual LiDAR TF, v3

Verified on 2026-10-20. 116 = front-left; 197 = rear-right (user confirmed).
Existing base_footprint -> CAD base_link: xyz=(0.466894146462788, 0.025, 0.05015), rpy=(0,0,0).
Front-left scan in base_footprint: xyz=(0.260,0.215,0.25265), yaw=0.
Rear-right scan in base_footprint: xyz=(-0.260,-0.215,0.25265), yaw=pi.
Mount plane height is 0.20765 m; scan origin adds 0.045 m as specified by v3.
These are model estimates, not calibrated physical sensor extrinsics.

The existing car-robot-description.service publishes all fixed LiDAR frames.
prepare_navigation_urdf.py reads lidar_v3_joints.json, retaining frames after model regeneration.
car-lidar-frames.service labels raw PointCloud2 by source topic; enabled at boot.
Input driver extrinsics must remain zero; the bridge refuses startup otherwise.
No point coordinates are changed; TF carries the mounting transform.

Raw /livox/lidar_192_168_1_116 -> /livox/points_116, frame lidar_front_left_scan.
Raw /livox/lidar_192_168_1_197 -> /livox/points_197, frame lidar_rear_right_scan.
Use the /livox/points_* topics for RViz and downstream TF processing.
Original raw topics retain livox_frame for compatibility.
This config covers PointCloud2; CustomMsg and IMU frames are not modified.

Driver startup, as before: /home/norco/ros2_ws/start_mid360s_dual.sh
RViz dual config now uses base_footprint and the corrected topics.
Only a timed headless driver was started for verification; no driving commands were issued.

Checks:
ros2 run tf2_ros tf2_echo base_footprint lidar_front_left_scan
ros2 run tf2_ros tf2_echo base_footprint lidar_rear_right_scan
systemctl status car-lidar-frames.service car-robot-description.service
Reports: /home/norco/car_controller/logs/lidar_tf_v3*verification.json
Backup: /home/norco/car_controller/logs/lidar_tf_v3_20261020_174235
