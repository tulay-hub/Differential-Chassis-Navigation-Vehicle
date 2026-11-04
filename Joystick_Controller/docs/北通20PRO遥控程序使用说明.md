# 北通 20PRO 遥控程序使用说明

本文档对应方案 A：Windows 桌面程序读取北通 20PRO 无线 USB 手柄，通过开放 HTTP API 下发 `ManualControlAction` 到机器人。

当前目标是让摇杆方向和机器人运动方向一致：

```text
左摇杆右上 -> 机器人右上
左摇杆左上 -> 机器人左上
左摇杆右下 -> 机器人右下
左摇杆左下 -> 机器人左下
右摇杆左右 -> 机器人原地旋转
```

## 1. 当前修复结论

你反馈的现象是：

```text
右上推 -> 左上走
左上推 -> 右上走
右下推 -> 左下走
左下推 -> 右下走
```

这说明前后方向 `vx` 是对的，横移方向 `vy` 反了。修复方式是保留横移，并把 `vy` 取反：

```yaml
invert:
  vx: false
  vy: true
  omega: true
```

当前客户配置文件：

```text
configs/beitong_20pro.yaml
```

关键速度参数：

```yaml
control:
  speed_profiles:
    default: normal
    modes:
      low: { max_vx: 0.35, max_vy: 0.15, max_omega: 0.35 }
      normal: { max_vx: 0.50, max_vy: 0.30, max_omega: 0.60 }
      high: { max_vx: 0.90, max_vy: 0.45, max_omega: 0.80 }
  vector_limit: elliptical
  send_interval_ms: 50
  command_duration_ms: 800
```

## 2. 启动方式

打开 PowerShell：

```powershell
cd D:\01-Dev_Tools\Code\Slamtec\Joystick_Controller
py .\joystick_controller_ui.py
```

第一次运行如缺少 pygame：

```powershell
py -m pip install -r .\requirements-optional.txt
```

先点 `检测手柄`。正常应看到：

```text
xinput[0]: 已连接
pygame[0]: Controller (BTP-KP20D XINPUT DONGLE) axes=6 buttons=11
```

## 3. 手柄按钮操作

| 手柄操作 | 程序编号 | 当前功能 |
|---|---:|---|
| 左摇杆上下 | `axis1` | 前进/后退，输出 `vx` |
| 左摇杆左右 | `axis0` | 横移，输出 `vy` |
| 右摇杆左右 | `axis2` | 原地旋转，输出 `omega` |
| 右摇杆上下 | `axis3` | 预留 |
| LT | `axis4` | 慢速模式 |
| RT | `axis5` | 高速模式 |
| A | `button0` | 预留 |
| B | `button1` | 预留 |
| X | `button2` | 预留 |
| Y | `button3` | 预留 |
| LB | `button4` | 遥控使能，必须长按 |
| RB | `button5` | 急停锁定 |
| BACK | `button6` | 接管当前导航 action |
| START | `button7` | 解除急停 |
| 左摇杆按下 | `button8` | 预留 |
| 右摇杆按下 | `button9` | 预留 |
| 方向键 | `hat0_*` | 预留 |

`扣住 LT` 的意思是：像油门一样按下左扳机键，不是轻碰一下。当前程序把 LT 当成一个模拟轴，值大于 `0.2` 就认为慢速模式生效。实际操作是：

```text
长按 LB 保持使能
同时把 LT 扳机按下约 20% 以上
再推左摇杆
```

如果你觉得 LT 仍然很难触发，后续我建议在 UI 里加一个“扳机触发阈值”参数。

## 4. UI 字段解释

### 4.1 Transport

`Transport` 表示速度命令输出到哪里。

| 选项 | 含义 | 机器人会不会动 |
|---|---|---|
| `console` | 只在 UI/命令行打印 `vx/vy/omega`，不调用机器人接口 | 不会 |
| `http` | 通过 HTTP API 把速度发给机器人 | 会 |

调试顺序建议：

```text
先用 console 确认摇杆方向和速度值
再切到 http 实车验证
```

如果 `Transport=console`，即使按住 LB 推摇杆，机器人也不会动，这是正常的。

### 4.2 Input

`Input` 表示程序用哪个后端读取手柄。

| 选项 | 含义 | 适用场景 |
|---|---|---|
| `xinput` | Windows XInput 读取方式 | 北通 20PRO 接收器当前优先使用这个 |
| `pygame` | 通过 pygame/SDL 读取手柄 | 兼容更多普通 USB/蓝牙手柄 |
| `linuxjs` | Linux `/dev/input/js0` 读取方式 | 程序运行在 Linux 机器上时使用 |
| `auto` | 自动选择后端 | Windows 会优先选 `xinput`，Linux 优先选 `linuxjs` |

当前你的手柄日志显示：

```text
xinput[0]: 已连接
pygame[0]: Controller (BTP-KP20D XINPUT DONGLE)
```

所以现场建议固定用 `xinput`。

### 4.3 API Mode

`API Mode` 表示 HTTP payload 的格式。

| 选项 | 含义 | 当前是否使用 |
|---|---|---|
| `manual_action` | 调用 `/api/core/motion/v1/actions`，创建 `agent.actions.ManualControlAction` | 当前使用 |
| `speed` | 预留直接速度接口 `/api/core/motion/v1/speed` | 预留，等机器人实际支持 |

当前实车用：

```text
API Mode = manual_action
API Path = /api/core/motion/v1/actions
```

payload：

```json
{
  "action_name": "agent.actions.ManualControlAction",
  "options": {
    "vx": 0.1,
    "vy": 0.0,
    "omega": 0.0,
    "duration": 500,
    "smooth_stop": true
  }
}
```

预留 `speed` payload：

```json
{
  "vx": 0.1,
  "vy": 0.0,
  "omega": 0.0
}
```

### 4.4 Deadzone

`Deadzone` 是摇杆死区。摇杆回中时不一定完全是 `0.000`，可能有 `0.02`、`0.05` 的漂移。死区就是忽略这些小漂移。

例子：

```text
Deadzone = 0.08
摇杆值在 -0.08 ~ +0.08 之间 -> 当作 0
超过这个范围 -> 才开始输出速度
```

新版核心还支持滞回死区：

```yaml
deadzone_enter: 0.10
deadzone_exit: 0.06
```

含义是摇杆要超过 `0.10` 才进入运动；进入运动后，回落到 `0.06` 以下才彻底退出。这样可以减少手柄回中漂移导致的轻微抖动。

建议：

| 现象 | 调整 |
|---|---|
| 摇杆没动但机器人有轻微移动 | 增大到 `0.10~0.15` |
| 轻推摇杆没反应 | 降低到 `0.05~0.08` |

### 4.5 Mapping

`Mapping mode` 是映射确认模式。

勾选后：

```text
只读取手柄原始输入
只打印 axis/button/hat
不会计算速度
不会发送 HTTP
机器人不会动
```

用途：

```text
确认左摇杆是哪几个 axis
确认 A/B/X/Y/LB/RB/START/BACK 是哪些 button
确认方向键是否是 hat0
确认 LT/RT 是否是 axis4/axis5
```

实车遥控前必须取消勾选。

### 4.6 Start 和 Stop

`Start` 是启动本程序的手柄读取循环。点击后程序开始读手柄、计算速度、按 `Transport` 输出。

`Stop` 是停止手柄读取循环。如果本轮发过非零速度，Stop 会补发零速度。

注意：`Start/Stop` 是桌面程序生命周期，不是机器人速度本身。真正控制机器人是否运动的是：

```text
LB 是否长按
摇杆是否非零
Transport 是否为 http
Guard 是否允许发送
```

后续如果要集成到北通按钮，我建议不要把“程序 Start/Stop”直接绑到手柄上，因为程序没 Start 前还读不到手柄按钮。更合理的设计是：

| 功能 | 建议按钮 | 说明 |
|---|---|---|
| 遥控使能 | `LB` 长按 | 已实现，安全性最高 |
| 遥控 armed/disarmed 状态切换 | `START` 长按 2 秒 | 程序已运行时切换内部遥控状态 |
| 急停 | `RB` | 已实现 |
| 解除急停 | `START` | 已实现 |
| 接管导航 | `BACK` | 已实现 |
| 程序真正退出 | UI `Stop` 或窗口关闭 | 不建议用手柄触发 |

## 5. 实车验证步骤

1. `Config` 选择 `configs/beitong_20pro.yaml`。
2. `Input` 选择 `xinput`。
3. 取消勾选 `Mapping mode`。
4. 先选 `Transport=console`。
5. 点击 `Start`。
6. 长按 `LB`，轻推左摇杆四个斜向，确认 UI 中 `vx/vy` 符号随方向变化。
7. 切换 `Transport=http`。
8. 点击 `Start`。
9. 长按 `LB`，轻推左摇杆四个斜向验证机器人跟随摇杆方向。

期望：

| 操作 | 期望机器人 |
|---|---|
| 左摇杆右上 | 右上 |
| 左摇杆左上 | 左上 |
| 左摇杆右下 | 右下 |
| 左摇杆左下 | 左下 |
| 右摇杆左/右 | 原地旋转 |

如果左右再次反了，只改：

```yaml
vy: false
```

如果前后反了，只改：

```yaml
vx: true
```

如果旋转反了，只改：

```yaml
omega: false
```

## 6. 速度和卡顿优化

之前反馈 `max_vx=0.7` 时有点一卡一卡，`0.45` 没问题；本版 normal 档已下调到 `max_vx=0.50`、`max_vy=0.30`、`max_omega=0.60`。这里和 `duration` 有关系，但不只是 `duration`。

当前采用 `ManualControlAction`，它不是纯粹的底层速度流接口，而是 action 接口。新版本把“速度计算”和“HTTP 发送节奏”分开：核心算法可以连续平滑加减速，但 HTTP 默认只按固定周期刷新，避免加速过程中因为频繁创建 action 造成抖动。

已优化为：

```text
运动开始 -> 立即发
速度变化明显 -> 立即补发一次
持续运动 -> 每 50ms 保活刷新
摇杆回中 -> 按 decel_limit 平滑减速到 0，并持续发送
松开 LB / RB 急停 / 手柄超时 / 点 Stop -> 立即发零速度
duration -> 800ms
```

为什么这样更稳：

| 参数 | 作用 |
|---|---|
| `send_interval_ms=50` | 程序每 50ms 刷新一次速度，提升连续性，同时后台只发送最新速度，降低主界面阻塞 |
| `command_duration_ms=800` | 机器人 800ms 内没收到新命令才让该命令超时，覆盖偶发网络抖动 |
| `accel_limit_v=1.0` | 推摇杆时平移速度按最大 1.0m/s² 爬升，减少突然冲出去 |
| `accel_limit_omega=1.2` | 推右摇杆时旋转速度按最大 1.2rad/s² 爬升 |
| `decel_limit_v=2.0` | 松开摇杆后，平移速度按较快减速度平滑收回 0 |
| `decel_limit_omega=3.0` | 松开摇杆后，旋转速度按较快减速度平滑收回 0 |
| `stop_snap_threshold=0.02` | 速度低于该阈值时直接吸附为 0，避免极小速度拖尾 |
| `duration > send_interval` | 网络或调度偶发慢一下，不会立刻断速 |

如果 0.5 仍有轻微卡顿，建议按顺序调：

1. `send_interval_ms` 先试 `50~80`，横移如果偶发停顿，优先保持在 `50`。
2. `command_duration_ms` 试 `700~900`，现场网络抖动明显时优先用 `800`。
3. `accel_limit_v` 试 `0.8~1.2`，值越小越柔，值越大越跟手。
4. `max_vy` 不要直接等于 `max_vx`，客户版建议高速横移仍限制在 `0.4~0.5`。

如果要做客户最终版，方案 B 的本地 ROS2 `/cmd_vel` 会比开放 API action 链路更适合高频平滑遥控。

## 7. 慢速/高速模式

当前速度档位：

```yaml
low:
  max_vx: 0.35
  max_vy: 0.15
  max_omega: 0.35
normal:
  max_vx: 0.50
  max_vy: 0.30
  max_omega: 0.60
high:
  max_vx: 0.90
  max_vy: 0.45
  max_omega: 0.80
```

说明：高速前进是 `0.9m/s`，但高速横移默认限制为 `0.45m/s`，避免客户现场横移过猛。斜向移动使用 `vector_limit: elliptical`，会保持摇杆方向，同时限制合成速度不超过当前档位的椭圆边界。

操作：

| 模式 | 操作 |
|---|---|
| 正常 | 长按 `LB`，推摇杆 |
| 慢速 | 长按 `LB`，同时扣住 `LT` 约 20% 以上，再推摇杆 |
| 高速 | 长按 `LB`，同时扣住 `RT` 约 20% 以上，再推摇杆 |

如果慢速没生效，先勾选 `Mapping mode`，扣 LT，看日志是否有：

```text
axis4=+1.000
```

如果 LT 只有很小数值，说明扳机没有扣到触发阈值。运行日志里会显示 `speed=slow/normal/fast`，可以直接确认慢速是否生效。

## 8. 导航 action 互斥和接管

程序默认开启 `Guard`，发送非零速度前查询：

```text
GET /api/core/motion/v1/actions/:current
```

如果当前有导航类 action，默认不发送手柄速度，避免手柄心跳和导航 action 冲突。

接管方式：

| 操作 | 行为 |
|---|---|
| 只按 `LB` | 有导航 action 时会被拦截 |
| 按住 `BACK` 再遥控 | 尝试取消当前导航 action 后发送速度 |
| 勾选 `Takeover` | 不要求按 BACK，检测到导航 action 时直接取消，不建议客户默认开启 |

取消当前 action：

```text
DELETE /api/core/motion/v1/actions/:current
```

## 9. 预留接口设计

程序内部已经按接口抽象拆分：

```text
Joystick Input
  -> ControlLogic
  -> VelocityPlanner
  -> RobotMotionController
  -> Console / HTTP / Future SDK
```

后续新增 C++ SDK 或其他 HTTP 接口时，不要让手柄模块直接调用机器人接口。推荐新增一个控制器实现：

```text
SdkMotionController implements RobotMotionController
```

只需要实现：

```python
send_velocity(command: MotionCommand, takeover_requested: bool = False) -> bool
stop() -> bool
```

这样按钮、摇杆、速度曲线、急停、导航互斥逻辑都可以复用。

## 10. 后续功能扩展建议

| 功能 | 推荐按钮 | 建议 |
|---|---|---|
| 速度档循环 | 方向键上/下 | 比 LT/RT 更直观，可显示当前档位 |
| 鸣笛/蜂鸣 | A | 需要机器人辅助接口 |
| 灯光 | X | toggle 状态 |
| 停止当前 action | B 长按 | 建议长按，避免误触 |
| 遥控 armed/disarmed | START 长按 2 秒 | 替代 UI Start/Stop 的客户体验 |
| 接管导航 | BACK | 已实现 |
| 急停 | RB | 已实现 |

## 11. 测试命令

```powershell
cd D:\01-Dev_Tools\Code\Slamtec\Joystick_Controller
py -m unittest discover -s tests
py .\joystick_controller_demo.py --config .\configs\beitong_20pro.yaml --list-devices
```



