# 18:18:36–18:18:48 导航中止诊断

本次直接失败原因为18:18:48.073的FollowPath目标确认应答超时，随后NavigateToPose返回ABORTED。网关stop_context为空，没有状态桥或底盘保护触发证据；20秒进展失败日志出现在18:18:56，晚于本次中止。

当前Nav2加载的navigation.yaml中default_server_timeout为20毫秒，安装版bt_action_node.hpp确认server_timeout以std::chrono::milliseconds计。候选仅改该值为1000毫秒，控制频率、进展检查和底盘保护不变。候选未部署。

拟通过导航生命周期管理器RESET/STARTUP重载导航节点，使新参数写入BT黑板；AMCL/map_server属于另一定位管理器，拟保持当前定位会话。执行前仍需核对无活动任务及节点清单，备份并做失败回退，期间网页入口需短暂停止以阻止新任务。
