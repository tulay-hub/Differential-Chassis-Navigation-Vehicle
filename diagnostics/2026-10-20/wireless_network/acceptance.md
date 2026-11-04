# 小车无线热点验收（2026-10-20）

## 当前拓扑

小车p2p0连接公司Wi-Fi，wlan0提供NORCO-CAR热点。两接口同属rtl8733bu/phy0，驱动启用CONFIG_CONCURRENT_MODE。最终AP/STA均为2.4GHz信道6、20MHz。热点固定192.168.66.1/24，公司地址当前10.10.24.97，后者为DHCP地址。

使用独立网段NAT而非公司Wi-Fi二层透明桥。定制内核缺少部分nftables共享能力，已使用仅匹配192.168.66.0/24与p2p0的iptables-legacy规则。NetworkManager提供DHCP/DNS，norco-car-hotspot.service负责开机启动，dispatcher在接口重连后补规则。原公司5GHz/其他有线配置保留。

## 已验证

- 5GHz热点曾扫描约39/100，切至2.4GHz后实际连接测试约65/100，后续扫描可达100；为瞬时现场测量，不构成范围保证。
- 电脑通过热点获取192.168.66.111，绑定该无线源IP的SSH成功。
- 绑定wlo1的HTTPS请求返回HTTP/2 200，共享上网通过。
- 热点密码已按用户要求修改，小车NetworkManager与电脑保存记录已同步；当前密码仅保存在受限系统配置，报告与源码不记录明文。
- 控制脚本新增自动连接：目标192.168.66.1时，优先复用已连接热点，否则启用已保存的热点配置；失败尝试恢复原Wi-Fi。显式使用公司/有线地址不切换，--no-auto-wifi可禁用。
- 实测先切电脑至公司Wi-Fi，再运行start_operator.sh status，自动切回NORCO-CAR、免密SSH、复用底盘服务，最终DISABLED、enabled=false；共享上网仍通过。见auto_wifi_real_result.json。
- 临时恢复计时任务已清理。热点服务已设置enabled、active；本次未重启整机进行冷启动验收。

## 新设备

新设备在系统Wi-Fi中连接NORCO-CAR，密码使用用户设置值。SSH入口ssh norco@192.168.66.1，SSH账号密码未随Wi-Fi密码变更。浏览器可直接访问http://192.168.66.1:8080/，无需SSH密钥或本机控制代码。
