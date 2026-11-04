# 北通 20PRO 开放 API 遥控 Demo

这是方案 A 的遥控 Demo：Windows 桌面程序读取北通 20PRO 无线 USB 手柄，通过开放 HTTP API 下发 `ManualControlAction` 到机器人。

完整使用说明：

```text
docs/北通20PRO遥控程序使用说明.md
```

## 快速启动

```powershell
cd D:\01-Dev_Tools\Code\Slamtec\Joystick_Controller
py .\joystick_controller_ui.py
```

第一次运行如缺少 pygame：

```powershell
py -m pip install -r .\requirements-optional.txt
```

## 当前控制方式

客户现场使用：

```text
configs/beitong_20pro.yaml
```

| 操作 | 功能 |
|---|---|
| 长按 `LB` | 遥控使能 |
| 左摇杆上下 | 前进/后退，输出 `vx` |
| 左摇杆左右 | 横移，输出 `vy` |
| 右摇杆左右 | 原地旋转，输出 `omega` |
| `LT` | 慢速模式，扣住扳机约 20% 以上生效 |
| `RT` | 高速模式，扣住扳机约 20% 以上生效 |
| `RB` | 急停锁定 |
| `START` | 解除急停 |
| `BACK` | 接管当前导航 action |

当前已修复横移方向：

```yaml
invert:
  vx: false
  vy: true
  omega: true
```

如果左摇杆右上推，机器人应向右上走；左上推，机器人应向左上走。

## 验证命令

枚举手柄：

```powershell
py .\joystick_controller_demo.py --config .\configs\beitong_20pro.yaml --list-devices
```

运行测试：

```powershell
py -m unittest discover -s tests
```
