# 六路超声波实时监控

在操作电脑连接小车路由器或热点后运行：

```bash
python3 /home/tulay/桌面/car/scripts/ultrasonic_monitor.py
```

脚本默认通过 SSH 连接 `norco.local`，优先绑定当前已连接的 Wi-Fi 网卡；有线和 Wi-Fi 处于相同网段时，这样仍可从 Wi-Fi 访问小车。脚本将自身临时传给小车执行，不需要在小车安装文件或启动服务。当前操作电脑会自动使用已有的小车 SSH 密钥；小车侧需要非交互 `sudo` 访问串口。退出使用 Ctrl+C。

指定有线/车载路由器地址或小车热点地址：

```bash
python3 /home/tulay/桌面/car/scripts/ultrasonic_monitor.py --host 192.168.30.66
python3 /home/tulay/桌面/car/scripts/ultrasonic_monitor.py --host 192.168.66.1
```

需要手动指定 Wi-Fi 网卡时，可加 `--interface wlo1`；若要按系统路由而不绑定网卡，可加 `--system-route`。

只读取两轮后退出：

```bash
python3 /home/tulay/桌面/car/scripts/ultrasonic_monitor.py --cycles 2
```

显示六个已确认的接口：前中 2、后中 7、左前 4、左后 5、右前 1、右后 8；3、6 是空口，不轮询。默认 E09 地址 1、9600/8N1 和已确认 USB 稳定设备路径。

由于尚未读回各 A22 探头的 UART 输出单位，默认显示原始值。需要人工观察“如果单位是毫米”的换算时，可使用：

```bash
python3 /home/tulay/桌面/car/scripts/ultrasonic_monitor.py --unit mm
```

屏幕会明确标注“按毫米换算”；这不是已经确认设备单位或校准精度。若之后确认输出为回波微秒，可使用 `--unit us`，按 A22 资料除以 5.75 换算成毫米。

`0xFFFD` 显示无回波，`0xFFFE` 显示同频干扰，`0xFFFF`、0、通信超时、校验失败和过期数据均不会作为有效距离显示。脚本仅读取功能码 03，不修改模块或探头设置，不访问电机控制端口。

串口只能由一个进程使用；如果提示占用，请先确认当前是否已有超声波驱动在运行。退出时会恢复原有串口设置。若 SSH 免密或小车的 `sudo -n` 不可用，请先按现场账号配置授权；程序不保存密码。
