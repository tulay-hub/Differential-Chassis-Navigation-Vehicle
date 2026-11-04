# 操作端实时控制验收（2026-10-20）

完成范围：修正动作执行期间键盘被阻塞、SSH登录主控板自行续发心跳两个问题；实现前四项优先功能：实时控制、操作端断线停车、速度档位与参数记忆、实时状态面板。

## 代码与位置

- 本机：/home/tulay/桌面/car/
- 主控板：norco@192.168.30.66:/home/norco/car_controller/
- cli.py：运行中立即读取按键、目标调速、实时驾驶、只读面板；旧SSH内部运动循环拒绝执行。
- operator.py：低中高档、速度原子保存/加载、终端恢复、状态显示。
- transport.py：操作电脑SSH客户端和主控板同步转发；主控板不补发运动心跳；一次性令牌拒绝旧请求。
- controller.py/ipc.py：目标调速保持进度、续发报文必须仍持有运行控制权；外部停车后不能续发起步。
- model.py：本次累计行驶距离，往返不相互抵消，原地旋转不累计车体平移距离。
- scripts/start_operator.sh：操作电脑入口。

## 已执行验证

- 本机单元测试61/61通过，日志local_unit.log。
- 主控板ARM64单元测试61/61通过，日志remote_tests.log。
- 本机与主控板原有真实子进程IPC仿真回归通过：六动作、距离/角度、超时、断开、急停、菜单输入。
- 本机与主控板新增PTY/转发仿真10场景通过：运行中换档及空格停车、急停锁定、目标调速不重置、外部停车不重放、方向键静默停车、操作端静默使转发退出、旧令牌拒绝、转发挂起后旧消息拒绝、面板不获取控制权、面板q键退出。
- 实际SSH链路连接主控板临时仿真服务通过：操作端心跳、暂停操作端进程导致主控板停车、恢复旧会话拒绝旧运动、新会话保持停止。见real_ssh_simulation.json。
- 新操作端启动脚本连接真实RS485只读服务通过：DISABLED、allow_motion=false、enabled=false、目标与反馈轮速均0、故障码0x0000/0x0000。母线52.75V，电机22/22°C，驱动器26.1°C。见real_hardware_status.json、real_hardware_watch.txt。
- 所有测试子进程正常退出；本次未执行实车运动。

## 参数与实际边界

- 低/中/高档：线速度0.02/0.04/0.06m/s，角速度0.08/0.15/0.22rad/s。后端仍限10RPM、0.08m/s、0.35rad/s，加减速20/30RPM/s。
- 动作运行中空格/0/ESC停车，e软件急停，+/-调速，l/m/h档位；六动作可用1～6切换。
- 终端没有真实松键事件：实时驾驶依靠方向键重复，停止重复后0.22秒发出停车请求。首次按键重复延迟可能使起步短暂停车；精确松键需后续图形界面/手柄。
- 主控板SSH转发在持有运动控制权时0.25秒无有效报文关闭控制连接，底盘指令超时0.3秒；数值表示触发停车而非机械停稳时间。
- 速度只保存参数，不保存运动、使能、目标或控制权；新连接和重新启动不会恢复旧动作。设置损坏/超限会拒绝使用。
- 未做本版架空运动、主动拔网线、物理急停、落地标定或完整导航验收。仿真运动与真实只读验证分别记录。

## 启动

主控板在现场允许运动时启动底盘进程：

```bash
sudo python3 -B /home/norco/car_controller/scripts/car_base_controller.py daemon --allow-motion --safety-ready
```

操作电脑启动菜单（不要先SSH进入主控板后再启动菜单）：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh
```

操作电脑实时驾驶、状态观察分别为：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh drive
bash /home/tulay/桌面/car/scripts/start_operator.sh watch
```

速度文件默认位于操作电脑~/.local/state/norco_car/，按连接目标隔离；XDG_STATE_HOME可覆盖。--settings可指定，--no-save可禁用。退出实时观察用q/9/ESC；观察不干预其他运动来源。
