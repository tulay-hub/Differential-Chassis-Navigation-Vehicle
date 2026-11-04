# 灵心 tulay H7 导航底盘完整工程归档

本仓库为私有完整项目归档，包含当前源码、网页、ROS算法源码、配置、模型、参考资料、历史发布包、诊断及回滚备份。

- 当前项目结构和算法：[完整架构说明](docs/project_architecture_20261104.md)
- 本地/实机基线：[LOCAL_BASELINE.md](LOCAL_BASELINE.md)
- 最新实机源码压缩快照：[robot_snapshots/20261104T143809](robot_snapshots/20261104T143809)
- 底盘和网页：car_base、web、config、scripts
- 实际导航算法包：algorithm_ws/src/web/h7_web_gateway/h7_web_gateway
- 建图/定位/Nav2配置：algorithm_ws/src/bringup/h7_platform_bringup
- 同步前本地候选：local_backups/before_robot_sync_20261104T143809
- 第三方产品资料及参考项目保留原目录和已有许可文件。

大文件使用Git LFS。获取完整内容：

```bash
git lfs install
git clone https://github.com/tulay-hub/h7-agv-car.git
cd h7-agv-car
git lfs pull
```

UPLOAD_MANIFEST.json提供归档文件的SHA256和体积。private诊断目录、认证文件和运行缓存不上传；不包含SSH私钥或运行账户认证信息。

此仓库保存源码与已有资料，不表示已经在新电脑上构建ARM64环境或完成实车导航验收。原README保留实机文件原文，当前架构以以上文档为准。
