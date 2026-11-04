# 免密与自动启动验收（2026-10-20）

用户报告start_operator.sh drive出现socket不存在。原因是原脚本只启动操作界面，主控板底盘服务未运行。

## 已完成

- 本机新增专用SSH身份~/.ssh/id_ed25519_car_norco，私钥0600。公钥添加到norco用户authorized_keys，独立新SSH连接BatchMode认证通过。未将账号密码写入脚本/配置。
- start_operator.sh进入launcher，自动创建/复用SSH连接，sudo -n调用主控板ensure_base_service.py，然后进入drive/menu/watch等操作。
- 主控板使用临时systemd单元car-base-controller.service运行底盘，无开机自启和故障自动重启。
- drive/menu/action等准备允许运动服务；watch/status在缺失时启动只读服务；正常服务复用，自建且已停稳只读服务可切换运动模式。不会自动复位故障/急停，也不终止外部观察进程。
- 启动服务不会使能或运动；运动只由后续明确指令触发。操作端断线保护保留。

## 验证

- 本机与主控板各68项单元测试通过。
- 独立仿真systemd验收通过：自动观察服务启动、停稳后运动模式切换、重复运行复用同一PID、启动从不使能。测试临时服务已清理。
- 实际执行bash /home/tulay/桌面/car/scripts/start_operator.sh drive，无密码提示，自动start，进入界面，未发送任何方向键，仅按9退出。完整输出见autostart_real_drive.txt。
- 再次执行start_operator.sh status返回reuse，主控板服务保持同一PID32991。
- 验证时真实反馈DISABLED、enabled=false、allow_motion=true、owner=null；两轮目标/反馈均0、故障0x0000/0x0000、电压约52.75V。
- 当前主控板底盘服务active/running并待命；未执行轮子运动。

## 使用

```bash
bash /home/tulay/桌面/car/scripts/start_operator.sh drive
```

菜单去掉drive；只读面板将drive换成watch。主控板重启后再运行本命令即可自动重新启动。故障/急停需先排查并明确复位，可用start_operator.sh --no-auto-start status查看、--no-auto-start reset明确请求复位，复位不恢复旧运动。
