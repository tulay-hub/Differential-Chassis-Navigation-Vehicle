# Nav2 Action确认等待设为500毫秒

已按用户明确要求修改小车实际启动配置，原实机值为200毫秒，现为500毫秒。仅修改bt_navigator.ros__parameters.default_server_timeout；源码与install路径指向同一实际文件，YAML结构比较与文件哈希检查通过，其余参数保留。

实际配置：`/home/norco/algorithm_ws/src/bringup/h7_platform_bringup/config/navigation/navigation.yaml`

备份：`/home/norco/car_controller/logs/source_backups/nav2_ack_500ms_20261104T095551`

应用时小车停稳、无控制占用、无活动任务；当前Nav2及AMCL没有运行，网关状态ERROR且无已加载地图。因此已持久化到实际启动配置，下一次启动Nav2将使用500ms；没有运行节点可重载，也未声称已读取运行中的ROS参数值。需要恢复地图定位并启动Nav2后，才能进一步读取运行参数核验。

没有重启底盘、雷达或网络服务，没有发送运动指令。未修改进展检查、底盘保护、位置/朝向容差或网页功能。
