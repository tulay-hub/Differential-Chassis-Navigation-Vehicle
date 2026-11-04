# Joystick_Controller 项目详细分析

分析日期：2026-11-03。分析对象为 `/home/tulay/桌面/car/Joystick_Controller` 当前展开目录。8个主要源码文件合计7,846行，与 `Joystick_Controller.zip` 中对应源码逐一比对完全一致。目录中另有10个预编译EXE，未运行，也未确认每个EXE对应哪次源码版本。

本轮按用户“先仔细分析”的要求完成源码、配置、打包、测试和模拟边界检查；没有修改参考程序源码，没有启动GUI主循环、真实手柄或底盘通信，没有修改或部署小车控制程序。此前要求的“到点等待＋人工继续＋任务记录”仍保留为待实现工作。本报告不声称已读取此前飞书链接正文。

**1. 工程定位与模块**

这是以Windows交付为主的机器人调试／演示客户端，底层通过Slamtec REST API请求机器人执行动作。源码同时提供Linux joystick、pygame和Windows XInput输入后端；源码可导入和单元测试通过不等于所有硬件后端均完成实测。

| 文件 | 行数 | 主要职责 |
|---|---:|---|
| `joystick_core.py` | 561 | 输入状态、按钮状态机、死区与曲线、档位、速度限幅和平滑、指令对象 |
| `joystick_controller_demo.py` | 896 | 三类输入设备、配置读取、控制传输、导航占用查询、命令行运行循环 |
| `joystick_controller_ui.py` | 2691 | Tkinter主界面、手柄／电脑遥控、演示任务、异步请求、日志与状态汇总；主窗口类有110个方法 |
| `demo_mode.py` | 1160 | 机器人HTTP API客户端、POI与动作对象、巡逻状态机、继续下一点、动作结果判断 |
| `virtual_track.py` | 634 | Station/Track模型、几何和拓扑校验、轨道CRUD、端点复用及本地路线存储 |
| `virtual_track_ui.py` | 901 | 虚拟轨道界面，调用轨道领域服务，共用机器人连接与POI |
| `virtual_wall.py` | 315 | 虚拟墙几何、冲突检查、写后回读、本地别名与POI关联 |
| `virtual_wall_ui.py` | 688 | 虚拟墙编辑、搜索、不同输入方式、脏状态与共享保存地图入口 |

`configs/`保存输入映射与速度配置，`docs/`保存使用说明，`tests/`含4个测试模块，`.spec`用于PyInstaller打包。`build_*`、`dist_*`是不同阶段的构建和交付产物，不能据目录名认定其中某个EXE就是当前源码的最新发行版。

```mermaid
flowchart TD
    Input[Linux joystick / pygame / XInput] --> State[JoystickState]
    State --> Logic[ControlLogic：使能、锁定、连接状态]
    State --> Planner[VelocityPlanner：映射、档位、限幅、平滑]
    Logic --> Planner
    Planner --> Sender[UiMotionController：最新待发槽与工作线程]
    Sender --> Http[HttpMotionController]
    Http --> Robot[机器人 REST API 与底层运动系统]
    UI[Tkinter 主界面] --> Patrol[PatrolController]
    Patrol --> Client[RobotDemoApiClient]
    UI --> Resources[VirtualWallService / VirtualTrackService]
    Resources --> Client
    Client --> Robot
    Resources --> Local[本地 JSON：别名、POI关联、轨道路线]
```

地图定位、路径规划、精对位与回充的底层算法在机器人系统中，参考客户端主要构造请求和协调操作；把这些Python界面移植到H7不会同时获得厂商算法。

**2. 手柄控制流程**

输入后端统一输出 `JoystickEvent`。状态对象按轴、按钮、方向帽保存最新值，成功轮询调用 `mark_alive()`，避免“保持摇杆不动、没有新事件”被误认为掉线。XInput断开会抛出异常；Linux后端读取 `/dev/input/js*`；pygame后端直接轮询状态，减少嵌入Tkinter时对SDL事件分发的依赖。

`ControlLogic`处理长按／切换使能、软件锁定、解除和输入活性。软件锁定是客户端逻辑，不代表硬件安全急停。

`VelocityPlanner`依次完成轴反向、迟滞死区、曲线、档位、平移向量限制和速度变化限制。默认进入死区0.10、退出0.06，曲线指数1.6。释放使能时直接产生零目标；摇杆回中与释放使能的行为不同。默认50ms发送间隔、800ms动作时效都属于参考配置，不能直接替换H7现有时限。

映射产物是 `vx/vy/omega`，支持全向横移；我们的差速底盘应保持 `vy=0`，线速度与角速度仍由本车底盘服务转换为轮速并限幅。平移椭圆限幅没有包含车轮运动学和转向叠加后的每轮约束，不能替代底盘侧限制。

源码：[核心状态机](/home/tulay/桌面/car/Joystick_Controller/joystick_core.py:229)、[速度规划](/home/tulay/桌面/car/Joystick_Controller/joystick_core.py:289)、[输入后端](/home/tulay/桌面/car/Joystick_Controller/joystick_controller_demo.py:107)。

**3. 发送线程与导航接管**

`UiMotionController`使用单个 `_pending` 槽，新速度覆盖尚未发送的旧速度，避免无界队列。工作线程取出当前指令后，在锁外执行HTTP。普通发送已从GUI线程移出，日志还做了节流，这是值得借鉴的设计。

但 `send_velocity()` 返回True只表示已进入本地待发槽，不表示机器人已经执行。停止路径清空待发槽并直接发送零速，不会撤销工作线程已经取出的请求；`close()`也没有等待在途HTTP结束。没有看到本车现有的序号、代际与控制许可屏障。

`HttpMotionController`查询当前Action，约0.5秒缓存一次结果；发现导航Action时按配置或接管键请求取消。客户端的占用查询缓存和HTTP取消请求不能替代服务端的控制权与终态判定。对H7的借鉴方向是保留最新意图，但继续由现有服务器仲裁速度请求。

源码：[发送器](/home/tulay/桌面/car/Joystick_Controller/joystick_controller_ui.py:85)、[停止路径](/home/tulay/桌面/car/Joystick_Controller/joystick_controller_ui.py:111)、[Action占用判断](/home/tulay/桌面/car/Joystick_Controller/joystick_controller_demo.py:436)。

**4. 巡逻任务与到点等待**

`PatrolPlan`包含点位列表、轮次、结束动作、速度比例、精对位开关和全局 `wait_after_arrival`。一个点的基本流程是：下发MoveToAction、读取action_id、轮询结果、可选ShortRangeMoveAction、记录ARRIVED、可选等待人工继续，之后处理下一点。

它的“到点等待”有四个明确边界：

- 是整条任务的统一开关，没有每点不同的等待规则。
- 等待方式是人工继续，没有可配置的逐点停留秒数；每点固定 `sleep(0.4)` 不是定时等待功能。
- 只有后面还存在目标点时才等待，最终点不会按该开关等待。
- `threading.Event`、状态快照和巡逻计划都在客户端内存；没有持久化的运行实例、事件表或供其他客户端查询的执行历史。

“继续”通过 `continue_next()` 检查当前状态并设置事件；停止也设置同一事件以唤醒等待，等待线程醒来后再检查停止标志，这是良好的协作停止设计。但移植到多客户端Web后必须增加运行ID、步骤身份和幂等放行，不能直接把一个内存事件暴露为公共继续接口。

循环无限选项在UI里转成10000轮，并非无上限循环。结束动作STAY实际停在最后任务点，没有导航回出发位置；“停留在原点”文案容易误导。GO_HOME请求的是厂商回充Action，不能解释为通用的“回到自定义待机点”。

动作状态查询支持3秒缺失宽限和15秒暂时查询错误重试，这些比一遇到HTTP异常就立即判任务失败更实用。但在动作持续报告Working时，没有看到独立的单点总时长和无进展看门狗。我们已有的监督与进展保护应保留。

源码：[计划对象](/home/tulay/桌面/car/Joystick_Controller/demo_mode.py:194)、[等待人工继续](/home/tulay/桌面/car/Joystick_Controller/demo_mode.py:716)、[动作结果处理](/home/tulay/桌面/car/Joystick_Controller/demo_mode.py:745)。

**5. 虚拟墙与轨道**

虚拟墙实现相对完整：新建前后读列表，使用机器人生成的真实ID；响应超时后回读对账；修改和删除前比较基线，防止覆盖外部修改；删除后确认资源消失。POI只作为输入坐标和本地关联来源，移动POI不会暗中移动已建立的墙。界面还区分运行时修改和地图已保存，这是应该借鉴的资源生命周期设计。

轨道将Station、Track、正反向profile和本地串联路线分开。拓扑校验检查方向许可、重复引用、站点身份和相邻端点连通。编辑共享端点时会避免直接移动其他轨道引用的Station，清理孤立Station时也会检查当前引用。

仍需注意：端点创建可能复用1cm内的既有Station，复用主要按位置，既有yaw不一定等于新POI的yaw；轨道更新没有虚拟墙同等级的原基线冲突比较。贝塞尔控制点的存在性有检查，但坐标有限性漏检。严格轨道的yaw和控制模式依赖厂商底层支持，不能仅凭UI复制到差速底盘。

本地JSON采用临时文件加 `os.replace()`，有原子替换优点；别名与路线按 `IP:port|floor` 分组。对我们这种同一小车存在多个网络入口的场景，应继续使用服务器数据库和稳定机器人／地图ID。这里保存的轨道路线配置，不等于完整的巡逻任务定义和执行历史。

源码：[虚拟墙CRUD](/home/tulay/桌面/car/Joystick_Controller/virtual_wall.py:141)、[轨道CRUD](/home/tulay/桌面/car/Joystick_Controller/virtual_track.py:270)、[端点复用](/home/tulay/桌面/car/Joystick_Controller/virtual_track.py:363)、[本地存储](/home/tulay/桌面/car/Joystick_Controller/virtual_track.py:440)。

**6. 隔离模拟复现的六项行为**

以下均在禁止真实网络、硬件设备和外部子进程的环境中完成，没有操作任何机器人。

| 项目 | 实际观察 | 借鉴时的处理 |
|---|---|---|
| 在途速度越过停止 | 模拟阻塞的旧速度已进入工作线程，stop先完成，随后旧速度才完成，顺序为stop→old_velocity | 停止需要失效旧许可／代际或服务端序号屏障；不能只清空待发槽 |
| 失败动作被接受 | 返回Done/Failed，距目标0.25m、朝向误差π，`wait_action_done()`仍返回True | 我们不得以30cm距离兜底替代正式成功和目标要求 |
| GUI输入异常 | `device.poll()`抛断开异常后running变False，此分支调用stop的次数为0 | 异常处理也应请求停车、清理控制；真实停止时延仍依赖底层，未实测 |
| 换向斜坡不连续 | 0.5→-0.5目标、dt=0.02s、减速度2m/s²，输出直接到-0.02，变化0.52，超过该步0.04的连续变化量 | 保留本车轮速与加减速限制，不以此客户端平滑器替代 |
| 非有限速度 | NaN速度上限可传递到指令并被序列化为含NaN的JSON | 配置入口增加有限性和范围校验 |
| 非有限曲线控制点 | cp1.x为NaN的贝塞尔草稿通过validate | 控制点也应执行与端点相同的有限性检查 |

第一项只证明客户端允许这一交付顺序，不证明对方底盘一定会执行迟到速度；底层可能另有防护。第四项是客户端算法的输出性质，不等于真实底盘已经发生同样的加速度跳变。

兜底的常量为 `ARRIVAL_DISTANCE_TOLERANCE_M=0.3`，距离分支未检查yaw、速度或定位新鲜度。源码：[常量](/home/tulay/桌面/car/Joystick_Controller/demo_mode.py:24)、[兜底判定](/home/tulay/桌面/car/Joystick_Controller/demo_mode.py:857)、[输入异常分支](/home/tulay/桌面/car/Joystick_Controller/joystick_controller_ui.py:1144)、[换向函数](/home/tulay/桌面/car/Joystick_Controller/joystick_core.py:520)。

**7. 测试和交付边界**

使用系统 `/usr/bin/python3` 3.12.3，现有PyYAML 6.0.1；没有安装依赖或修改环境。默认Python3.13缺少PyYAML，首轮55项中2项依赖错误；换用现有依赖齐全解释器后55项全部通过。

| 测试模块 | 测试数 | 已覆盖重点 |
|---|---:|---|
| `test_joystick_controller_demo.py` | 25 | 轴映射、死区、曲线、档位、载荷、发送时序及部分UI纯函数 |
| `test_demo_mode.py` | 18 | API载荷、Action解析、日志脱敏、查询超时重试 |
| `test_virtual_track.py` | 6 | 轨道字段、真实ID、端点复用、共享端点、拓扑和存储 |
| `test_virtual_wall.py` | 6 | 线段计算、超时对账、外部修改、删除回读、端点隔离 |

现有55项通过没有覆盖上述六个模拟边界，也不等于GUI全流程、真实USB设备、真实HTTP网络、厂商导航和停车效果已验证。没有运行任何EXE。

打包配置使用绝对D盘图标路径，并明确排除pygame；源码支持的后端不一定都能在该打包产物中使用。建议发布时提供构建版本、源码摘要和可用后端清单，而不是通过多个dist目录名推断功能。

隔离复现脚本：[run_isolated_review.py](/home/tulay/桌面/car/diagnostics/2026-11-03/joystick_review/deep_analysis/run_isolated_review.py)。
测试日志：[reference_tests.log](/home/tulay/桌面/car/diagnostics/2026-11-03/joystick_review/deep_analysis/reference_tests.log)。
复现结果：[probe_results.json](/home/tulay/桌面/car/diagnostics/2026-11-03/joystick_review/deep_analysis/probe_results.json)。

**8. 对我们待实现三项功能的具体结论**

应借鉴状态命名、到点后显式等待、停止唤醒等待和展示当前轮次／目标的方式；实现仍放在本车网关与数据库中。

建议的任务定义：每一步引用一个点位，并独立保存 `wait_s`、`require_continue`。设置属于任务步骤而不是点位库，同一点重复经过也可有不同规则；旧任务默认0秒且无需人工继续。

建议的运行记录：创建独立run_id并保存任务名、计划快照、地图版本、步骤、轮次、状态、原因、开始和结束时间。追加记录到达、定时等待、等待人工、放行、完成、取消和失败事件，不把每帧反馈都写成历史事件。

建议的执行顺序：

```text
导航到达成功
  → 关闭该段运动授权并确认可等待
  → 按本步骤设置进行定时等待
  → 如需人工继续，等待当前运行／当前步骤专属放行
  → 进入下一步骤，或完成整条任务
```

继续请求绑定run_id和当前等待令牌，重复请求只确认同一次放行，不能跳过下一次等待。等待期间保持现有监督，取消可立即结束等待；短时失联、网关重启和页面刷新不自动重放运动。运行进度和历史从服务器查询，刷新后可恢复显示。

这一轮先完成了上述详细分析，尚未开始三项功能实现；生产文件和数据库保持原状。
