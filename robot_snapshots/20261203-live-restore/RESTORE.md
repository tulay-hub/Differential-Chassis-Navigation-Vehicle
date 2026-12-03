# 新车恢复和验收步骤

## 1. 准备兼容主控

同型号 ARM64 主控的恢复基线是 Ubuntu 22.04、ROS 2 Humble、与原车相容的驱动和用户空间。先安装适用于新板的系统和板载串口、网卡等驱动。用 inventory/board-model.txt、os-release、uname.txt 和 dpkg-packages.tsv 对照。包内 ARM64 安装产物应保留原绝对路径。若换主控架构、系统版本、ROS 发行版或安装前缀，使用源码重新构建，避免直接复用旧二进制和旧 CMake 缓存。

首次恢复不要把归档直接解到运行中的原车根目录。在本地空目录验证再提取：

```bash
python3 verify-runtime.py h7-deployed-runtime.tar.zst --output verification-recheck.json
bash stage-restore.sh
bash stage-restore.sh --extract-to "$PWD/h7-staged"
```

使用 verification.json 的 SHA-256 对照验证结果。清点等版本系统依赖，不要批量安装清单里的全部包。优先安装新系统可用的 ROS/厂商依赖，核对缺失的动态库、消息包、相机驱动和雷达 SDK。软件包版本清单是订正依据，不替代 APT 仓库或厂商镜像。

## 2. 分层恢复文件

1. 目标机创建或确认部署用户 norco。将车端工程、算法工程、编码器/IMU 配置、辅助工作空间和真实地图目录恢复到归档里的原路径。保留符号链接，再用 `find /home/norco/algorithm_ws/install -xtype l` 检查悬空链接。核对文件属主与目标部署用户，避免依赖原机 UID 数字。
2. 在目标机相关服务停止时，将两个一致性数据库分别恢复到 `/home/norco/car_controller/data/map_workspace/workspace.sqlite3` 和 `/home/norco/car_controller/data/h7_gateway/jobs.sqlite3`。同步对应 data 下的地图捕获文件和 `/home/norco/h7_mapping_ws/maps` 中的导出资产。确保数据库和目录由 norco 所有。历史任务记录仅用于查看，不会恢复运行中的运动任务。
3. 从暂存目录选择相关 systemd 单元、drop-in、libexec、udev 和 sysctl 文件，先比较新机上的同名配置。用 `systemctl daemon-reload` 加载后，再按 inventory/unit-files.txt 恢复需要的服务。不要复制系统 SSH 身份、系统账户口令、旧网卡 MAC 或分区挂载配置。inventory 里的 fstab、nftables 规则和接口数据用于对照。
4. 底盘的 car-base-controller 是现机动态创建的单元，inventory 中的定义是观察记录。新机使用工程自带的启动和停车校验脚本创建，不要把瞬态快照复制成开机单元。车端若使用 sudo 调起组件，只授权必要命令，不沿用原主控的宽权限 sudo 规则。
5. 对照 host-reconfiguration.json 重建车载 LAN、雷达网段、公司上联和名称发布。使用目标机实际的接口名、MAC、IP 和必要的凭据。开通网页服务前按车端脚本 `scripts/setup_car_web_auth.py` 生成新的网页认证，SSH 和无线密码也由目标机独立配置。不要在 Git 或运行日志中保存密码。
6. 重新确认 RS485 设备符号链接、方向和编码器参数，核验双雷达地址及相机、超声波识别。原车的标定可以作为安装参考；安装位置变化后应重测外参和车体投影。

## 3. 只读验收，再启用真实运动

先验收工作空间和数据：

```bash
source /opt/ros/humble/setup.bash
source /home/norco/algorithm_ws/install/local_setup.bash
ros2 pkg prefix h7_web_gateway
ros2 pkg prefix h7_platform_bringup
find /home/norco/algorithm_ws/install -xtype l
ros2 node list
ros2 topic list -t
ros2 topic info /odom --verbose
ros2 topic info /scan_merged --verbose
ros2 topic hz /scan_merged
```

运行时应核对唯一的里程计和速度来源、车体 TF、传感器数据新鲜度、网页和数据库。检查新车的硬件急停和超时停车，再做独立的低速底盘验收。保存地图可直接加载，换车或搬动设备后重新设置初始位姿并确认定位。Nav2 就绪后先做短路径验证，再执行原任务。恢复包未在另一块 ARM64 主控上做过完整重装与实车验收。
