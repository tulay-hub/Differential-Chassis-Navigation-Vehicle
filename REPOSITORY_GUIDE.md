# H7 工程归档与 GitHub 展示

这是 H7 轮式双臂机器人的移动底盘和导航工程。根目录 [README.md](README.md) 是项目介绍和使用入口。

## GitHub 展示资料

- 私有备份仓库：`tulay-hub/h7-wheeled-dual-arm-robot`。
- 建议展示名称：**H7 轮式双臂机器人｜ROS 2 移动底盘与自主导航**。
- 建议 GitHub About 简介：**H7 轮式双臂机器人的 ROS 2 Humble 移动底盘：双轮差速、双雷达 SLAM、AMCL / Nav2 自主导航、Web 控制台与 Python SDK。Wheeled dual-arm robot mobile base.**
- 建议 Topics：`wheeled-dual-arm-robot`、`mobile-manipulator`、`ros2`、`ros2-humble`、`nav2`、`slam`、`cartographer`、`amcl`、`differential-drive`、`agv`、`lidar`、`robotics-sdk`。

私有仓库仅向授权成员提供访问。若需要公众搜索，先准备只包含可公开源码和许可资料的独立镜像，再决定发布范围。当前归档包含历史诊断、厂商资料和大体积 CAD，原资料的许可仍适用。

## 备份范围

- 新增和更新的 H7 自研源码、配置、前端、测试、说明及选定诊断资料。
- 已跟踪的历史原型、模型、第三方源码及许可、自研代码快照、旧备份与归档保留原有路径。
- 本机运行数据库、凭据、私有诊断、远程桌面连接资料和生成缓存不纳入本次新增备份。
- [UPLOAD_MANIFEST.json](UPLOAD_MANIFEST.json) 是 2026-11-04 首次完整归档的校验清单。后续增量版本以 Git 提交和文件 diff 为准。

## 2026-12-03 增量备份核对

- 快速启动：本机模拟网页首页和 Python 只读健康查询通过，底盘 IPC 模拟通过。
- Python 全量：187 项中 186 项通过，1 项在低速长转向的时限断言失败。
- 前端 Node 检查：4 组中 3 组通过，地图点击用例仍未通过；完整网页控制集成另在超距选点断言失败。
- 这是本地工程备份。备份时未重新读取小车，也未部署这些改动。

获取私有归档需要仓库权限和 Git LFS：

```bash
git lfs install
git clone --branch codex/h7-project-backup-20261203 https://github.com/tulay-hub/h7-wheeled-dual-arm-robot.git
cd h7-wheeled-dual-arm-robot
git lfs pull
```

相关说明：[当前整车、ROS 2 与 SDK](docs/h7_vehicle_ros_sdk_guide.md) · [历史架构核验](docs/project_architecture_20261104.md) · [本地/实机基线](LOCAL_BASELINE.md) · [历史实机快照](robot_snapshots/20261104T143809/README.md)。
