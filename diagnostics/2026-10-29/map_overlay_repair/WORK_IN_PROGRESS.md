# 本轮已部署并完成只读验收（2026-10-30）

用户明确确认“确认部署并恢复原始里程计自启”。已安装最终包05da302240fdafddf1901e07d461e3181f215efe7b72ea2c8dcd4e8e805e05e5，19个项目文件+1个导航YAML，原始编码器服务已运行且enabled，开机启动链接已建立。不要重复执行旧基线部署。

备份：/home/norco/car_controller/logs/source_backups/map_overlay_tasks_20261030T103517。部署日志deployment_apply.log；安装结果deployment_result.json；综合验收final_acceptance.json；GUI模拟截图driving_preview_final.jpg。

原有5张地图、5个版本、2个任务、3个点位与导出文件均保留，逐表校验一致；回收站表map_archives已显式初始化且为空。底盘/ROS桥/雷达原始驱动等保留原PID，仅重启网页、只读地图桥和网关；新启动原始编码器，不启用IMU融合。不发送实车运动指令。

实流：/odom唯一发布者raw_encoder_odom；20/20里程计与TF样本新鲜，底盘停稳。网页三个数字入口200，norco.local和10.10.24.126从操作电脑直连可取得与候选哈希一致的新页面；未登录API返回401。四个相关服务active且NRestarts=0。重启后自启尚未实际重启主控板验收。

重要剩余边界：当前/scan_merged发布者0，融合扫描/Cartographer/AMCL/Nav2没有运行。不能宣称带点云实流延迟或实车导航验收完成；正式导航就绪仍为false。当前页面可能等待扫描或地图定位，部署本轮没有启动/重启这些链路。后续恢复扫描需先核对其他窗口和发布源，避免重复节点。

网络：本机旧队列12并发P95约1051ms→5.8ms是隔离测试。板端本地HTTP约2–3ms；操作电脑公司WiFi直连HTTP仍偶发波动，12次ping均值13ms、未见丢包；这些不代表运动控制或带点云性能。最初命令行探测误经环境代理返回502，已保留旧日志并绕过代理直连复测。未修改网络配置。

已通过257项Python、89项前端、JS语法及API一致性检查；独立ROS域真实Humble/Nav2模拟墙体测试通过；GUI模拟删除恢复/当前点/无朝向/扫描开关通过。本轮临时浏览器和模拟进程已关闭。
