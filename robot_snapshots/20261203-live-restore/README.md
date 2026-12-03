# H7 主控实机部署恢复包

采集日期：2026-12-03，来自现役 NORCO 主控。它独立于 GitHub 上的开发工作树。采集时底盘、ROS 桥、网页、雷达、融合、扫描、原始里程计和导航网关在运行。网关处于 IDLE，当时未加载定位地图、未执行导航任务。导出没有改变车辆配置。

| 文件 | 用途 |
| --- | --- |
| h7-deployed-runtime.tar.zst | 按原路径保存实际部署的软件、资料和配置。SQLite 数据在独立的 sqlite/ 目录 |
| verification.json | SHA-256、文件清单检查摘要、数据库计数、安装树外部链接 |
| host-reconfiguration.json | 采集时的网口与地址参数，未请求无线密码 |
| capture-vehicle.sh | 可重复的只读采集入口，归档输出到标准输出 |
| verify-runtime.py | 压缩包、关键入口、数据库完整性和凭据标记检查 |
| stage-restore.sh | 核对压缩包并解到新暂存目录，再检查数据库 |
| RESTORE.md | 新主控恢复顺序、服务和验收步骤 |

包内包括车端 car_controller、algorithm_ws 的源码、build、install、配置、标定与启动脚本、ROS Humble 安装、必要的辅助工作空间、地图文件、点位和任务数据库以及作业历史。保存算法树内的安装链接及其目标文件，是因为部分包使用 symlink install。真实导出地图位于 /home/norco/h7_mapping_ws/maps，algorithm_ws/data/maps 是指向它的链接。

此归档不是块设备镜像。未采集引导分区、整套操作系统、整机用户目录、SSH 私钥、Wi-Fi 密钥、网页登录凭据、历史大体积抓包及实验整目录。状态快照与网页会话等 /run 临时数据会由服务重建。若需要逐字节复刻原主控磁盘，应另行安排离线镜像，镜像里可能包含凭据，不应直接推到 GitHub。
