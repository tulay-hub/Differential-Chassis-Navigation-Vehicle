# 热点网页恢复验收（2026-10-21）

问题：连接NORCO-CAR后无法访问192.168.66.1:8080。网页服务在有线、热点两个地址均正常监听，小车本机GET均200，INPUT策略ACCEPT。失败时DHCP反复DISCOVER/OFFER、无REQUEST/ACK。

定位：开机热点服务早于p2p0就绪，固定信道配置激活失败；NetworkManager随后自动启用未限制信道的公司配置，连接信道1。驱动实时状态显示AP/STA实际都被拉到信道1，而热点配置及操作电脑保存的热点配置仍固定信道6。

修复：公司上行固定使用norco-car-uplink-24g（2.4GHz、信道6、自动优先级200）；原公司/5GHz配置保留，自动连接关闭，仍可手动使用。启动脚本等待p2p0可用并重试，最长约35秒；上行重对齐后重新激活热点。热点SSID、密码、地址和现有有线配置保持不变，未扩大防火墙规则。安装脚本与项目deployment/network/car_hotspot_network.py一致。

实测：驱动AP/STA均回到信道6；操作电脑通过热点DHCP取得192.168.66.111，日志出现REQUEST/ACK；绑定无线源地址的SSH成功，网页HTML/JS/CSS均HTTP200且与当前源码一致。第二轮绑定wlo1的正常DNS HTTPS及指定解析地址HTTPS均200。第一轮单次HTTPS超时保留在client_verification.json，第二轮完整结果见full_client_verification.json。无约束public_route因同时插网线可能选有线，HTTPS探测明确绑定无线接口，不以该无约束路由作为无线验证依据。

4项启动等待逻辑测试在本机和主控板均通过。未做整机冷启动验收。没有发送运动指令，没有重启底盘、网页或ROS服务；最终底盘DISABLED、未使能、无控制来源，两轮目标零。操作电脑测试后恢复公司Wi-Fi，临时恢复计时任务清理。

受限系统备份：/var/backups/norco-hotspot/20261021T111144/（包含原NetworkManager配置，仅root可读，未拷入项目）。热点密码比较确认未变，key management仍为wpa-psk。项目保存程序与非敏感诊断结果。

使用：重新连接NORCO-CAR，再打开 http://192.168.66.1:8080/。公司Wi-Fi连接不能直接访问该热点私网入口；网线仍使用 http://192.168.30.66:8080/。
