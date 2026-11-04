# 本地源码基线

本地代码已按小车源码快照同步，采集时间：2026-11-04T14:38:27.499553+08:00。
同步完成时间：2026-11-04T14:42:39.973971+08:00。

- 源码快照及哈希清单：`/home/tulay/桌面/car/robot_snapshots/20261104T143809`。
- 同步前本地完整备份与未部署候选：`/home/tulay/桌面/car/local_backups/before_robot_sync_20261104T143809`。
- 本地根目录的car_base/web/config/scripts/deployment/tests/models/examples、共享文档与根README对应小车 `/home/norco/car_controller`。
- 本地algorithm_ws对应小车 `/home/norco/algorithm_ws` 的完整源码、启动/配置/测试与依赖锁定记录，不含build/install二进制。
- 当前实际导航业务修改应在 `algorithm_ws/src/web/h7_web_gateway/h7_web_gateway/` 进行。car_base同名兼容副本与实际算法包保持实机原有分工，不互相覆盖。
- 实机额外运行配置和systemd定义保存在快照的runtime_configuration中，仅供核对，未安装到操作电脑系统。

同步后2371个文件逐项SHA256校验通过。未复制运行数据库、地图数据、日志、SSH私钥、网页认证文件或NetworkManager连接凭据；未更改小车服务或发送运动指令。

本地原先的轨迹分页候选（trail_limit/trail_more/status-pages）及其测试保留在备份内，尚未随此次同步部署。原有外部参考项目、独有审计文档、历史diagnostics和dist保留。

源码中的主控板绝对路径和启动配置按实机原样保存；本地源码镜像不代表已在操作电脑完成ARM64软件构建或ROS实机启动。

验证结果：152个Python文件语法解析、17个JSON/YAML配置解析、42项模拟底盘/倒车到点/速度限制测试均通过。

可重复只读校验命令（在任意目录执行）：

```bash
/usr/bin/python3 /home/tulay/桌面/car/robot_snapshots/20261104T143809/verify_local.py
```
