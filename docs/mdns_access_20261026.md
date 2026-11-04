# norco.local 固定名称访问

日期：2026-10-26。状态：用户确认后配置并验证通过，验证客户端为连接 Tenda_E3D560 的当前操作电脑。

## 使用

网页：`http://norco.local:8080/`。

SSH：

```bash
ssh norco@norco.local
```

数值入口继续可用：当前上联网 `http://10.10.24.203:8080/`、小车热点 `http://192.168.66.1:8080/`、有线 `http://192.168.30.66:8080/`。SSH 验收使用已有专用密钥并按已保存的小车主机密钥核验身份，没有关闭主机密钥检查。

## 问题和修复

原来同一名称在当前网络能收到 `192.168.30.66` 与 `10.10.24.203` 两条 mDNS 回复，客户端选到有线地址时无法访问。修复前8次网页请求成功6次，按名称SSH曾超时。

在 `/etc/avahi/avahi-daemon.conf` 的 `[server]` 中增加：

```ini
allow-interfaces=p2p0,wlan0
```

只允许小车上联网与热点发布名称，有线与雷达接口不再参与名称广播。有线按原数值IP访问。仅重启 avahi-daemon，控制服务、IP、路由和DHCP配置均没有修改。

## 验证与回滚

修复后8次解析全部为10.10.24.203，8次网页请求全部HTTP200，SSH主机身份核验与登录通过。应用前后7个小车服务PID、各接口IPv4均一致。设置了180秒自动回滚保护，全部验收后已取消。

备份：`/var/backups/norco-mdns/20261026T111811/avahi-daemon.conf`。

证据：`diagnostics/2026-10-26/mdns_check/acceptance.json`、`verified.json`、`multicast_reply.json`、`proposed.diff`。

IP仍通过DHCP自动分配，此功能固定的是名称。配置已写入/etc持久化；本次未重启整车、未切换其他Wi-Fi测试。mDNS用于当前可互相发现的局域网，跨网段或隔离网络需另行验证。
