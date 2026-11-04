# ROS 2 运行验证（2026-10-20）

主控板：192.168.66.1，系统 ROS 环境：/opt/ros/humble/setup.bash。

已启动并设置开机启动：car-base-ros2.service、car-robot-description.service。ROS_DOMAIN_ID=0、ROS_LOCALHOST_ONLY=0，与现有 Livox 节点一致。现有底盘、网页、Livox 与 RViz 进程保留。

只读订阅验证持续约 8 秒：/odom、/joint_states、/base_controller/status 各收到 80 条消息；odom → base_footprint、base_footprint → base_link、base_link → L-name-DLL、base_link → R-name-DLL 均收到。双雷达点云、双 IMU 均持续收到。

验证前后底盘 PID 305591、DISABLED、enabled=false、owner=null、两轮目标为零。没有发布 /cmd_vel 或其他运动命令，没有重置现有里程计。两 ROS 服务 NRestarts=0。

用户确认先运行底盘与轮子 TF，雷达外参后补。两台雷达当前消息 frame_id 均为 livox_frame，后续接入需分别确定传感器坐标系和安装外参。机械臂、升降、被动脚轮缺少真实关节状态，未虚构零位发布它们的活动 TF。当前没有启动建图、定位或导航算法，也没有虚构 map → odom。

启动脚本默认 ROS 环境改为 /opt/ros/humble，仍可通过 CAR_ROS_SETUP 显式选择旧隔离环境。底盘现有 systemd 服务为 transient，因此 ROS 桥接不使用硬 Requires 依赖，等待本地 IPC 就绪并按现有代码重连。

完整数据：runtime_observation.json；服务与日志：service_status.txt。
