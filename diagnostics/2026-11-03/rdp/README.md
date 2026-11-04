# 小车 GNOME RDP 启用记录

2026-11-03 已通过 Tenda_E3D560 桥接网络在 norco 的现有 GNOME X11 桌面启用 RDP，使用 GNOME Remote Desktop 42.9；未安装 xrdp。

## 连接

- 协议：RDP，安全协商 NLA。
- 当前服务器：`10.10.24.172:3389`。
- 用户名：`norco`。
- 初始 RDP 密码：仅保存在本机 `/home/tulay/.config/norco_car/rdp_credentials.json` 和小车 `/home/norco/.config/norco-rdp/credentials.json`，权限均为 0600。本目录不记录密码。
- Remmina 配置：`/home/tulay/.local/share/remmina/group_rdp_norco_wireless.remmina`，名称“小车无线桌面 RDP”，不使用 SSH 隧道，不使用系统代理。

在操作电脑执行：

```bash
remmina -c /home/tulay/.local/share/remmina/group_rdp_norco_wireless.remmina
```

首次连接会校验证书。此次证书 SHA-256 指纹：

```text
0E:54:2C:E6:1A:31:43:B8:F0:89:A8:F5:03:7A:23:6A:BB:0D:DA:4A:A5:5A:DB:70:77:2A:11:1C:96:29:E5:56
```

无线地址由 DHCP 分配；后续若变化，可以用 `getent ahostsv4 norco.local` 查询后更新 Remmina 服务器字段。

## 持久配置

小车登录密钥环原先锁定，未修改、解锁或重置该密钥环。RDP 的专用凭据保存在 norco 所有的 0600 文件中，由 `/home/norco/.local/libexec/norco-rdp-load-credentials.py` 加载到每次登录的 session 密钥环。凭据的 Schema 和 GVariant 格式与 GNOME 42.9 源码一致。

`/home/norco/.config/systemd/user/gnome-remote-desktop.service.d/10-norco-credentials.conf` 使用 ExecStartPre 执行载入脚本。用户服务 `gnome-remote-desktop.service` 已 enabled，会随 GNOME 桌面会话启动；这是现有桌面的共享服务，需要该桌面会话已登录。

TLS 私钥与证书位于 `/home/norco/.local/share/gnome-remote-desktop/norco-rdp.key` 和 `norco-rdp.crt`，私钥权限 0600。配置前的 dconf 与服务状态备份位于 `/home/norco/.local/state/norco-rdp-backups/20261103-151237/`。

## 验证

- 服务 active、enabled，监听 `*:3389`，允许键鼠控制。
- 从本机通过现有桥接无线网络进行 FreeRDP 认证测试，使用证书 SHA-256 指纹校验，通过。
- 重启新启用的 RDP 用户服务后，凭据自动加载；再次认证通过。
- 原登录密钥环仍为 locked。
- car-base-controller、car-base-ros2、car-robot-description、car-web-controller、norco-vnc 状态保持 active，未重启这些服务，未发送运动命令。
- 尚未进行整机重启验收和 Remmina 图形交互验收。

`enable_result.json` 保存无密码的结果，`rdp_auth_direct.log` 和 `rdp_auth_after_restart.log` 保存认证日志。首次测试受本机 HTTP 代理干扰，直连后认证通过；此问题未通过修改系统代理解决。

`enable_rdp.py` 和 `provision_remote.py` 是此次一次性部署脚本，存在配置或凭据时会拒绝覆盖，不应直接重复执行。
