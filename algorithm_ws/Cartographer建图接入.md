# Cartographer 建图与原业务接口

2026-11-03：统一工程的默认建图实现改为开发板上已有的 Cartographer 2D。网页、地图存储、定位和导航沿用原业务接口。

## 源码与参数

- C++ ROS 接口源码：`src/mapping/cartographer_ros`，版本 `2.0.9002`，提交 `43cd92bc8c4bf1a90f50eddbbbd724a899ceebe1`。
- C++ 核心库：复用已验证的 Humble `ros-humble-cartographer 2.0.9004-1jammy.20260306.212509`，安装前缀 `/opt/ros/humble`。运行时不加载旧 Cartographer 工作空间。
- 参数：`src/bringup/h7_platform_bringup/config/mapping/cartographer_2d.lua`。
- 启动：`src/bringup/h7_platform_bringup/launch/mapping.launch.py`。
- 构建：先停止相关算法模式，再运行 `bash /home/norco/algorithm_ws/scripts/platform/build_mapping.sh`。

采用原实车实现的 0.28～0.33 m 高度范围、0.5～6 m 建图距离和 0.05 m 栅格分辨率。输入已由 C++ 融合完成运动补偿的 `/points_merged`，不额外累积多帧、不重复按旧时间补偿。原 `/scan_merged` 的高度、量程和发布逻辑保持原值，继续用于可视化、AMCL 和导航。

## 不变的业务接口

| 功能 | 原接口 |
|---|---|
| 准备输入 | `POST /api/v1/inputs/start` |
| 开始建图 | `POST /api/v1/mapping/start` |
| 重新建图 | 同一接口，`reset: true` |
| 停止建图 | `POST /api/v1/mapping/stop` |
| 保存地图 | `POST /api/v1/maps`，原版本及请求 ID 规则 |
| 查询任务 | `GET /api/v1/jobs/{job_id}` |
| 加载地图、定位、重定位、确认 | 原 `/api/v1/localization/*` |
| 启动导航、目标、监督、取消 | 原 `/api/v1/navigation/*` |
| 地图及元数据 | `/map`、`/map_metadata`，原消息类型、transient-local 发布 |
| 输入、融合和二维扫描 | 两台雷达话题、`/points_merged`、`/scan_merged`、`/odom` |
| TF | `map→odom→base_footprint` 及原传感器外参 |

Cartographer C++ 栅格节点仅增加同幅地图 `info` 到原 `/map_metadata` 的发布，匹配、子图和优化算法保持原版本。

内部子图和状态服务放在 `/cartographer/`。按用户确认的兼容范围，不模拟 SLAM Toolbox 的全部原生位姿图服务；`.posegraph` 与 Cartographer `.pbstream` 格式不互换。原网页保存的是通用栅格图，不依赖上述原生格式。

## 操作

1. 停车，在原网页执行“准备输入”“开始建图”；任务确认新 `/map` 已发布后报告成功。
2. 操作者低速采图，在原网页查看实时地图与扫描。
3. 停车，使用原“保存地图”。仍生成地图库中的地图 ID、版本、PNG、PGM 和 YAML。
4. 保存成功后“停止建图”。停止不隐式保存。
5. 打开保存图，按原流程设置 AMCL 初始位姿或全局重定位，核对实车后确认并启动导航。

本机命令仍为：

```bash
cd /home/norco/algorithm_ws
bash scripts/platform/ctl.sh inputs
bash scripts/platform/ctl.sh mapping-start
# 在网页保存地图
bash scripts/platform/ctl.sh mapping-stop
bash scripts/platform/ctl.sh maps
```

重复开始复用当前受管理实例；重新建图先退出旧实例，再从空轨迹开始，保留历史地图。切换 AMCL 前退出 Cartographer 和栅格节点，避免重复 `map→odom`。其他终端启动的算法仍会触发冲突检查。

停止建图时，由 ROS 启动器向子节点转发中断，并等待旧节点从 ROS 图中退出，再报告任务成功，避免重复中断和紧接着切换 AMCL 的误报。

新建地图最初几秒可能尚未累积足够的自由区域证据。保存后若初始位姿提示处于未知区域，应继续采集足够观测、检查地图自由区域后重新保存；原地图阈值和定位检查保持不变。

旧 SLAM Toolbox 源码保留作历史比较和回退，不再作为默认入口。新业务链路全部从 `/home/norco/algorithm_ws` 启动，不使用 `/home/norco/cartographer_ws` 的旧脚本。

## 验证

构建、接口和验收记录在 `validation/cartographer_migration_20261103/`，迁移备份路径在其中的 `backup_path.txt`。

隔离验证只使用本机 ROS 域 91：合成双雷达经过真实 C++ 融合、投影和 Cartographer，检查地图、元数据、唯一 TF；通过原保存代码生成地图，再让原 AMCL 加载。不会向实车发速度。

静止实车检查覆盖开始、重复开始、重新建图、保存、停止及保存图加载 AMCL。移动建图精度、闭环效果和实际导航到点仍需路测；算法替换不会自动消除外参、动态物体或多高度表面造成的轮廓误差。
