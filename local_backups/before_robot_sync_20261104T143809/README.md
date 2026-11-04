# 导航小车底盘控制器

主控板热点地址 `192.168.66.1`（默认控制入口），有线备用 `192.168.30.66`，用户 `norco`；Ubuntu 22.04 / ARM64；ZLAC8015D V4，RS-485 Modbus RTU，`/dev/ttyVIZ1`，115200 / 8N1，地址 1。

独立底盘控制器在本机项目根目录，主控板副本为 `/home/norco/car_controller/`。原有检修点动工具保留在 `/home/norco/car_diagnostics/`，两者不能同时占用串口。

## 网页控制台

连接小车热点NORCO-CAR，或用网线连接192.168.30.0/24网段后，在浏览器使用对应入口：

```text
http://192.168.66.1:8080/
# 网线连接时使用：
http://192.168.30.66:8080/
```

网页账号为norco；首次部署时密码与当时的小车热点密码一致，之后网页密码独立保存为哈希。新设备只需Wi-Fi和浏览器，不需要复制控制程序或配置SSH密钥。

- 地图显示真实轮式里程计的x/y/yaw、累计距离和行驶轨迹；支持跟随、全轨迹、缩放和拖动。地图上方可“清空轨迹 / 距离”（坐标保持不变）、“当前位置设为原点”（当前x/y/朝向与显示距离归零，并清空轨迹）、“恢复 odom 显示”（恢复底盘原始坐标与累计距离，已清空的轨迹不会恢复）。这些操作仅在当前网页生效，刷新后恢复原始显示；不修改底盘编码器、ROS /odom 或 TF，也不发送运动命令。它是米制网格视图，不是SLAM环境地图，不能显示障碍物或承诺绝对位置精度。
- “按住控制”模式中，六方向鼠标/触摸按住运动、松开停车；键盘方向键或W/S前后、A/D原地转、Q/C差速转，空格停车，E软件急停。页面失焦、隐藏和退出会释放控制。
- 低/中/高档使用现有配置；可以输入前后速度、转向速度、线加速度和角加速度。点击应用参数本身不使能、不运动；停止后不自动恢复旧动作。
- 自定义加速度受20RPM/s轮加速度上限约束，网页提供约0.173m/s²和0.797rad/s²的可输入上限；实际速度给定有1RPM分辨率。停车清除自定义慢加速度，继续使用原30RPM/s减速与停稳确认。
- 手动遥控支持“按住控制”和“定时点动”。定时模式填写0.2～10秒（默认2秒）后点击方向按钮；从第一条运动指令计时，到时请求停车，减速与停稳确认另计。浏览器与主控板均限制时长，持续续发也不能延长同次点动。方向键和WASD始终按住控制；前进+左/右可差速转向，Q/C也可直接差速转向。
- 快速换向时，新按住的输入会等待底盘停稳再接入；等待期间松键即取消。连续组合转向复用同一许可，不反复停车和重新使能。旧状态响应不取消较新的命令；松键、失焦、超时或急停后旧动作不会自动恢复。
- 地图“开启选点移动”后单击目标，主控板每100ms按真实轮式里程计执行转向与行驶闭环；浏览器只发送监督心跳，不再逐条计算/续发选点速度。单次目标距离最多1m，默认到点容差2cm（非实测定位精度），总时限按转向及行驶预计时间加余量计算、最多180秒。转向与行驶分别检查进展，默认起步宽限3秒、连续4秒无进展取消；阶段间有转向滞回，避免末段反复切换。
- 选点支持可选“到点朝向”：不指定时仅到位置；指定时先到位置，再原地调整到目标角度，位置与角度同时满足才完成。最终转向不超过所设角速度且默认最多0.2rad/s，制动按用户所设加速度计算；默认角度容差0.05rad（约2.9°），可在 `config/web_motion.json` 的 `heading_tolerance_rad` 中配置。网页输入-180～180°，按当前显示坐标系解释（0°沿+X、90°沿+Y、-90°沿-Y）；“使用当前朝向”只填值，不启动运动。使用本页原点时，角度与位置一起转换回原始odom坐标。目标箭头显示所设朝向，运行中锁定本次设置并显示剩余角差。指定朝向后也可点击当前位置执行原地转向，已满足位置/朝向则拒绝无意义启动。
- 直线路段采用固定起终点参考线的前视跟踪，使用航向角速度阻尼，转向误差降至约2°且残余角速度足够小时再进入直行；转向/直行切换或轮子改变方向前先确认两轮过零，避免一轮先加速造成蛇形。导航衔接保持原控制许可，衔接超时仍取消；最大横向误差写入point_finished日志。
- “网格吸附”默认关闭，开启后按当前可见网格交点吸附；缩放视图会改变网格间距。先在显示坐标系吸附，再转回原始odom，设本页原点后仍正确。
- “多点编辑”中点击地图只添加点，不启动运动；支持撤销末点、清空路线。最多20点，单击“开始路线”才执行，按各段直线依次到点并支持各点独立朝向。循环次数1～20，0为持续循环；持续循环没有网页总运行倒计时，但每段超时、停滞、监督失联、失焦、急停、外部停车仍终止整条路线，旧心跳不能恢复。循环路线至少两个不同位置点；初始段、相邻段及闭合段的目标间距均不超过1米。
- 地图橙色编号线显示计划路线、虚线显示当前参考线、绿色显示实际轮式里程计轨迹，遥控区显示当前点/圈及横向误差。刷新或底盘坐标重置会清除本页路线，不自动恢复执行。多点路线仍无避障/地图定位，长期循环会有轮式里程计累计误差。
- 选点监督每120ms发送新序号，可并行最多2个请求，单次回复丢失不直接取消；主控板连续1秒没有新的有效序号就停车，重放旧序号不能续命。底盘独立0.3秒指令保护、500ms硬件看门狗保持不变，网页进程冻结也会停车；停车或失去控制权后旧目标不会自动恢复。配置位于 `config/web_motion.json`。
- 选点前在需要时主动刷新里程计，旧回包不能覆盖新状态。选点阶段单次显示刷新失败不取消主控板目标，主控板仍检查真实反馈新鲜度。页面显示转向/行驶阶段、剩余距离和明确的结束原因；转向速度低于当前轮速分辨率会拒绝启动。拖动只平移，显示原点会逆变换到原始odom。未接入避障、地图定位或Nav2，需观察直达路径。
- 显示左右轮目标/反馈转速、电流、电压、温度、控制来源、反馈年龄和故障码；没有BMS电量时不伪造百分比。
- 浏览器每条控制消息使用一次性令牌和短期许可，手动/定时点动后端不代替浏览器续发运动，选点为受监督的主控板有限目标；网页进程暂停仍由底盘指令超时保护。一次仅一个网页/CLI/导航来源持有运动控制权。
- 遥控尚未接入障碍物检测。软件急停是锁定命令，不代替物理急停；界面显示停车完成需以底盘反馈为准。

主控板服务为car-web-controller.service，由norco普通用户运行，只监听热点192.168.66.1:8080和有线192.168.30.66:8080两个指定地址，启动时检查底盘服务并保留故障状态用于诊断。认证文件位于/home/norco/.config/norco_car/web_auth.json，权限0600，部署包不包含实际密码或认证文件。

```bash
ssh norco@192.168.66.1 'sudo systemctl status car-web-controller.service --no-pager'
```

修改网页登录密码时，在主控板执行下列命令并按终端提示输入；不通过命令行参数传递密码：

```bash
sudo python3 -B /home/norco/car_controller/scripts/setup_car_web_auth.py --force
sudo systemctl restart car-web-controller.service
```

本机纯仿真界面（不打开真实串口）：

```bash
python3 -B /home/tulay/桌面/car/tests/run_web_simulation.py
```

仿真网址为http://127.0.0.1:18780/，仿真账号norco、密码simulation-only。HTTP集成测试为tests/integration_web_control.py。

## 无线连接

小车通过p2p0连接公司2.4GHz Wi-Fi，同时通过wlan0发布WPA2热点 `NORCO-CAR`。热点固定地址192.168.66.1/24，DHCP范围192.168.66.10-254；AP与公司上行均固定2.4GHz信道6，当前20MHz。

电脑选择NORCO-CAR后，可直接运行原命令，无需网线：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh drive
```

本机已保存热点连接，也可以运行：

```bash
nmcli connection up norco-car-hotspot-client
ssh -i /home/tulay/.ssh/id_ed25519_car_norco norco@192.168.66.1
```

公司网络当前地址为10.10.24.97（DHCP地址可能变化）；电脑直接连接公司Wi-Fi时可以显式使用：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh --target norco@10.10.24.97 drive
```

有线备用使用 `--target norco@192.168.30.66`。操作端SSH主机身份已和已验证的主控板公钥核对。

共享方式为独立网段加NAT，电脑经小车的公司Wi-Fi上网。主控板定制内核缺少部分nftables共享功能，因此使用仅匹配192.168.66.0/24与p2p0的iptables-legacy规则。部署代码在deployment/network/，主控板开机服务为norco-car-hotspot.service，dispatcher负责网卡重连后补充规则。原有公司网络配置和有线配置保留。

密码由NetworkManager受限配置保存；本机受限副本位于~/.config/norco_car/hotspot_credentials.json，源码和诊断包不包含密码。此前5GHz热点扫描约39/100，切到2.4GHz后连接测试约65/100，随后扫描可达100；这是现场瞬时测量，不是距离保证。实测热点DHCP、绑定无线IP的SSH及HTTPS共享上网通过，整机重启验收尚未执行。

## 有线网口固定绑定

2026-10-20 已在主控板按 MAC 固定以下网卡名称，并在 NetworkManager 连接配置中同时绑定接口名和 MAC：

| 网卡 | 硬件 | MAC 地址 | 固定 IP | 网段 |
|---|---|---|---|---|
| eth0 | 板载以太网，原 SSH 入口 | 10:0c:29:01:b1:34 | 192.168.30.66/24 | 192.168.30.0/24 |
| eth1 | USB RTL8153，驱动 r8152 | 00:e0:4c:68:08:77 | 192.168.20.55/24 | 192.168.20.0/24 |
| eth2 | PCIe RTL8111/8168，驱动 r8168 | 10:0c:29:01:b1:35 | 192.168.1.50/24 | 192.168.1.0/24 |

eth1/eth2 的持久命名规则位于主控板 `/etc/udev/rules.d/70-persistent-net.rules`，使用 MAC 匹配及最终名称赋值 `NAME:=`。`Wired connection 2` 对应 USB eth1，`Wired connection 3` 对应 PCIe eth2；两份配置均增加 `802-3-ethernet.mac-address`，防止枚举名称变化时将 IP 配到另一块网卡。更换为不同 MAC 的 USB 网卡时，需要同步更新规则和连接配置。

已在线完成名称切换、两个网口千兆全双工链路和 udev 规则匹配检查；eth0、热点、默认 Wi-Fi 路由保持原配置，四个底盘相关服务状态均为 active。本次未执行整机重启或实体 USB 拔插验收。

主控板原文件及修改前后快照保存在 `/var/backups/norco-network/20261020-173816/`；本机操作脚本和验收记录位于 `diagnostics/2026-10-20/network_identity/`。操作脚本仅适用于此次修改前的接口状态，不应重复执行。

## 已确认的轮侧和几何

| 项目 | 当前值 | 依据 |
|---|---|---|
| 控制器左通道 | 车体左轮，正值前进 | 用户现场更正确认 |
| 控制器右通道 | 车体右轮，正值后退 | 用户在另一通道试转后确认 |
| 每圈编码器计数 | 16384 | 用户给定、4096线编码器配置和规格一致 |
| 轮距 | 0.434 m | URDF两轮关节y=0.192/-0.242，轮胎外圆网格中心验证 |
| 左右轮初始轮径 | 0.1653 m | 轮规格；STL外圆约0.165293828 m |

轮距和轮径是CAD/规格初值，尚未做带载地面标定。全局约定车体x向前、y向左、z向上；车体角速度正值向左转。API使用实际车体左右，控制器通道符号在底层转换。

## 启动和中文菜单

操作电脑已配置专用SSH密钥 `~/.ssh/id_ed25519_car_norco`。启动脚本会先自动连接已保存的NORCO-CAR热点，再免密连接主控板、自动检查或启动底盘服务，最后进入操作界面。显式指定公司/有线地址时不切换Wi-Fi，--no-auto-wifi可关闭自动连接。

直接进入实时驾驶，只需在操作电脑执行：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh drive
```

中文菜单：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh
```

只读状态面板：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh watch
```

无需先打开另一个SSH终端。`drive/menu` 自动准备允许运动的底盘服务，但启动不使能、不运动，方向键或明确的运动选择才触发使能。`watch/status` 在服务不存在时启动只读观察服务。已有正常服务会复用；由此脚本创建且已经停稳的只读服务可以切换为运动模式。故障和急停保持锁定，外部终端启动的只读服务不会被自动终止。

主控板服务由临时systemd单元 `car-base-controller.service` 管理；退出界面后服务保持待命，操作端断开停车保护继续生效。底盘进程本身使用临时单元，不直接设置开机自启；网页服务开机启动时会检查并按需拉起底盘，命令行脚本也可按需启动。底盘故障后不自动重启，不恢复旧运动。日志查看：

```bash
ssh norco@192.168.30.66 'sudo journalctl -u car-base-controller.service -n 50 --no-pager'
```

原有后台日志为 `/home/norco/car_controller/logs/base_controller.jsonl`。高级选项：`--no-auto-start` 只连接现有服务，`--key /密钥路径` 指定身份文件，`--target norco@地址` 指定主控板；这些选项放在 `drive/menu/watch` 等子命令之前。`CAR_SSH_TARGET` 和 `CAR_SSH_CONTROL_PATH` 继续可用。

菜单保留 `0=停车，1=前进，2=后退，3=原地左转，4=原地右转，5=差速左转，6=差速右转，7=定距离，8=定角度，9=停车后退出`。

- `v` 设置线速度m/s、转向速度rad/s；回车保持该项原值。`+/-` 提速25%/降速20%。
- `l/m/h` 低/中/高三档分别为 `0.02/0.10/0.20 m/s`、`0.08/0.30/0.60 rad/s`。仍受轮速、车体速度和曲率共同限幅。
- `d` 进入实时驾驶，`t` 进入只读实时状态面板，`s` 查看一次状态，`e` 软件急停，`r` 明确解除锁定。
- **动作执行中无需回车**：`空格/0/ESC`停车，`e`软件急停，`+/-`实时调速，`l/m/h`实时换档；六动作还可用数字1～6切换，持续时间仍按该次动作的原截止时间计算。位置目标调速保留原点和目标，不重新开始计算距离或角度。
- 收到外部停车或失去控制权后退出当前动作，续发报文不能重新起步；必须重新输入运动指令。

速度设置保存到操作电脑的 `${XDG_STATE_HOME:-~/.local/state}/norco_car/manual_speed_<目标摘要>.json`，按连接目标区分，文件权限0600，以原子替换方式保存。不保存动作、控制权、使能状态或目标，重新启动保持停止。`--settings /绝对路径/file.json` 可指定设置文件，`--no-save` 可完全关闭读写；无效设置会报告并使用默认值。

实时驾驶可独立启动：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh drive
```

实时驾驶：`W/S`前进/后退，`A/D`原地左/右转，`Q/C`差速左/右转，数字1～6也可；`空格/0`停车，`e`软件急停，`9/ESC`停车退出，`+/-`调速，`l/m/h`换档。每次进入最长90秒。

**终端只能接收按键重复，不能直接获得松键事件**：最后一次方向键后0.22秒请求停车，需要连续重复方向键才能持续驾驶；操作系统首次按键重复的延迟可能使刚起步短暂停车。该时间表示发出停车请求，实际停稳还包含减速和反馈确认。需要精确按下/释放事件时应使用后续图形驾驶界面或手柄。当前不要把终端重复事件当作独立物理急停。

只读实时状态面板：

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh watch
```

显示状态、使能、控制来源、停车原因、反馈年龄、左右轮目标/实际RPM（统一物理前进为正）、车体v/w、x/y/朝向、本次累计行驶距离、电压、电流、温度、故障码及指令剩余时间。未提供的传感值显示 `--`，反馈过期明确标记；不估算电池百分比，不凭空设置低电阈值。观察面板不获取运动控制权，退出也不干预其他控制来源。

中高档已于2026-10-20提高：中速0.10 m/s、0.30 rad/s，高速0.20 m/s、0.60 rad/s；低速0.02 m/s、0.08 rad/s保留。已保存的旧速度不会自动提高，重新打开界面后按m/h明确选择新档位，退出后会保存新值。

当前可设范围为 `0 < 线速度 ≤ 0.30 m/s`、`0 < 转向速度 ≤ 0.80 rad/s`，仍受40 RPM轮速限制；差速前进自动限制角速度以保持两轮向前。加减速仍使用已验证的20/30 RPM/s配置。新设置超限或NaN/Inf会被拒绝并保留原值。

## 直接控制命令

以下每次选择一条执行，不要把全部运动示例连续粘贴。需先在主控板启动允许运动的底盘进程，以下命令在操作电脑运行。

```bash
python3 -B /home/tulay/桌面/car/scripts/car_base_controller.py --ssh norco@192.168.30.66 action forward --speed 0.03 --seconds 3
```

将 `forward` 换为 `backward`、`spin_left`、`spin_right`、`arc_left`、`arc_right` 可执行其他动作。转弯角速度用 `--turn-rate`，单位rad/s；差速前进转弯限制内侧轮不反转。

统一车体速度接口，例如v=0.02 m/s、w=0.1 rad/s，持续3秒：

```bash
python3 -B /home/tulay/桌面/car/scripts/car_base_controller.py --ssh norco@192.168.30.66 twist --v 0.02 --w 0.1 --seconds 3
```

编码器闭环目标示例（表示轮式里程计目标，地面精度需标定）：

```bash
python3 -B /home/tulay/桌面/car/scripts/car_base_controller.py --ssh norco@192.168.30.66 distance 0.1 --speed 0.03
```

```bash
python3 -B /home/tulay/桌面/car/scripts/car_base_controller.py --ssh norco@192.168.30.66 rotate 30 --speed 0.15
```

距离正值前进、负值后退；角度正值左转、负值右转。角度命令单位为度，内部使用rad。

普通停车、软件急停、明确复位分别执行：

```bash
python3 -B /home/tulay/桌面/car/scripts/car_base_controller.py --ssh norco@192.168.30.66 stop
```

```bash
python3 -B /home/tulay/桌面/car/scripts/car_base_controller.py --ssh norco@192.168.30.66 estop
```

```bash
python3 -B /home/tulay/桌面/car/scripts/car_base_controller.py --ssh norco@192.168.30.66 reset
```

软件急停是锁定并立即请求零速/停机，不能替代独立物理急停。复位要求新鲜、静止、无硬件故障的反馈，不会自动清除驱动器故障，也不会恢复旧运动。

## 控制与保护

- 默认10 Hz串口循环；上层指令0.3秒无心跳进入停车，控制客户端断开也停车。
- SSH操作端采用同步逐次应答和一次性令牌；持有运动控制权时，主控板转发端0.25秒未收到下一条有效消息就关闭控制连接，不自行补发心跳。转发进程被挂起时仍由底盘0.3秒超时保护。恢复网络不会重放旧运动，需重新连接并输入新指令。这些是触发停车的时间，不能视为机械停稳时间。
- 驱动器掉线保护500 ms，运行时写入并读回，不保存EEPROM。尚未主动断线验证该硬件保护的触发行为。
- 重新上电后该寄存器可能恢复为0；默认观察模式不改配置，执行运动前会重新设置并验证500 ms保护。
- 目标转速上限±40 RPM，线速度0.30 m/s、角速度0.80 rad/s；这些是当前软件调试目标上限，尚未进行本版高速度实车验收；实际反馈可能有超调。
- 起步与停车平滑限速，反向先经过零速；同时按比例缩放两轮以保留目标曲率。
- 一个连接持有运动控制权；另一连接不能直接抢占运动，停车/急停可优先请求。
- 超时、驱动器故障、反馈异常、控制周期超时、目标无进展都会停车并记录原因。
- 停车后确认实际静止、状态字未使能、目标速度清零及停机控制字读回；日志滚动保存，每份10 MiB，最多3份备份。
- 距离目标调试范围±1 m，转角±180°；容差5 mm/0.03 rad均是编码器计算域的判定值，不能当作地面实测精度。

## 里程计与导航接口

状态接口输出x/y/yaw、展开角度、线速度、角速度、两轮累计角度、原始反馈、控制状态和反馈年龄；每次启动以当时编码器建立新基线，位置从零开始。有符号32位计数回绕正常处理，异常跳变拒绝积分，明确复位时才能重新建立编码器基线。

模型原始base_link并不位于轮轴中心。生成的 `models/h7_10/navigation/h7_10_navigation.urdf` 新增地面中心 `base_footprint`，连接到原CAD的固定偏移为 `(0.4668941465, 0.025, 0.05015)` m。原始模型保持不变；左右驱动关节L-DLL/R-DLL轴方向相反，JointState转换符号为[-1,+1]。

ROS 2适配层接收 `/cmd_vel`，发布 `/odom`、`/joint_states`、`/base_controller/status` 及 `odom → base_footprint` TF。支持Twist和TwistStamped，默认Twist；Stamped帧必须为空或base_footprint，时间戳需新鲜。导航命令0.2秒过期即请求停车。

主控板当前默认使用 `/opt/ros/humble/setup.bash` 中的 ROS 2 Humble。旧隔离环境 `/home/norco/ros2_humble_isolated/` 保留，需要使用时显式设置 `CAR_ROS_SETUP`；同一终端不要混合加载两套环境。

底盘进程运行后，直接启动导航桥接：

```bash
bash /home/norco/car_controller/scripts/start_base_ros2.sh
```

若上层使用TwistStamped：

```bash
bash /home/norco/car_controller/scripts/start_base_ros2.sh --ros-args -p enable_stamped_cmd_vel:=true
```

如需使用ros2命令行，在该终端执行 `source /opt/ros/humble/setup.bash`。也可通过CAR_ROS_SETUP环境变量让启动脚本使用其他已安装的ROS 2环境。

另开终端发布模型的 `base_footprint → base_link → 驱动轮` TF：

```bash
bash /home/norco/car_controller/scripts/start_robot_description.sh
```

主控板已配置 `car-base-ros2.service` 与 `car-robot-description.service` 两个独立服务，使用 ROS_DOMAIN_ID=0、ROS_LOCALHOST_ONLY=0，与现有 Livox 节点保持一致。查看和管理命令（在主控板执行）：

```bash
sudo systemctl status car-base-ros2.service car-robot-description.service --no-pager
sudo journalctl -u car-base-ros2.service -u car-robot-description.service -n 60 --no-pager
# 服务未运行时启动；已运行时不会重复创建节点
sudo systemctl start car-base-ros2.service car-robot-description.service
# 只订阅实际消息，不发布速度或接管串口
source /opt/ros/humble/setup.bash
/usr/bin/python3 -B /home/norco/car_controller/scripts/observe_ros2_runtime.py --seconds 8
```

该进程只发布模型变换，不发送电机指令。只发布两根驱动轮关节状态，机械臂和被动脚轮的活动关节仍需各自真实状态来源。移动项目目录后需重新执行 `scripts/prepare_navigation_urdf.py`，生成当前机器绝对网格路径和robot_description.yaml。

Nav2的robot_base_frame应与base_footprint一致。若以后由robot_localization发布odom TF，需在base_controller.json中关闭navigation.publish_tf并重启桥接层，避免两个发布者争用。当前协方差为初始名义值，尚未按实测误差标定。控制权丢失或被其他来源阻塞时丢弃缓存导航速度，需要新收到的有效指令才会再次请求运动。

本层完成底盘速度、里程计和TF接口；雷达/相机/IMU、传感器TF、建图、定位、地图和完整导航路线验收需要后续传感器配置。

官方接口依据：[Nav2里程计设置](https://docs.nav2.org/jazzy/configuration_and_development/first_time_robot_setup_guide/odom/setup_odom_gz/)、[Nav2速度消息兼容说明](https://api.nav2.org/nav2-jazzy/html/md_nav2_util_README.html)。

## 离线验证

在本机项目目录 `/home/tulay/桌面/car` 执行：

```bash
python3 -B -m unittest discover -s tests -v
python3 -B tests/integration_base_ipc.py
python3 -B tests/integration_operator_control.py
python3 -B scripts/car_base_controller.py plan
```

单元测试和IPC集成默认不连接机器人。`tests/hardware_base_acceptance.py` 默认只读，带 `--motion --wheels-supported` 才执行一组架空验收动作，不能随意在落地车辆上运行。

ROS接口验收在主控板隔离环境中执行，默认使用模拟轮子，验证Twist、里程计、关节状态和完整TF链：

```bash
source /home/norco/ros2_humble_isolated/setup.bash
/usr/bin/python3 -B /home/norco/car_controller/tests/ros2_interface_acceptance.py
```

加 `--stamped` 验证TwistStamped及过期/未来时间戳和错误坐标系拒绝；加 `--hardware-observe` 则只读真实串口并拒绝运动，验收节点使用独立ROS_DOMAIN_ID=86且仅本机通信。普通导航桥接不会替用户修改ROS_DOMAIN_ID。

## 当前验收状态（2026-10-20）

速度上限调整记录见 `diagnostics/2026-10-20/speed_limits/acceptance.md`。操作端实时控制验证记录见 `diagnostics/2026-10-20/operator_control/acceptance.md`；以下旧记录保留各阶段验证边界。

- 加入菜单可调速后，本机与主控板单元测试50/50通过；模拟IPC与实际菜单输入流程也通过。验证记录见diagnostics/2026-10-20/adjustable_speed/，覆盖速度路由、输入边界、无运动副作用和模拟菜单联调。
- 2026-10-19完成两轮方向确认和六动作架空验收，编码器等效3 cm、15°目标及超时/软件急停通过；这不是地面位移和转角精度验收。
- 2026-10-20在主控板真实ROS环境中通过Twist、TwistStamped与完整TF链测试；过期、未来时间戳、错误坐标系拒绝通过。
- 真实串口只读ROS发布及两个交付启动脚本已验证，未使能电机；读取故障时观察循环也不自行写停机指令。显式软件急停仍属于主动停机操作。
- 验收进程已退出，日常使用按本文启动；尚未配置开机自启。
- 待完成：带载地面轮径/轮距精标、主动断线与物理急停验收、实际传感器与建图定位、完整Nav2路线/避障验收。

网页输入与定时/选点的软件回归检查（只使用模拟轮子）：

```bash
cd /home/tulay/桌面/car
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -B tests/integration_web_control.py
/home/tulay/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node tests/test_web_input_control.cjs
/home/tulay/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node tests/test_web_odometry_display.cjs
```
