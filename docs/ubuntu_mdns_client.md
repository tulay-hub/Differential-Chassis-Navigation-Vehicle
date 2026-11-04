# 另一台 Ubuntu 通过 norco.local 访问小车

2026-10-27现场诊断：当前电脑连接Tenda_E3D560，地址10.10.24.198；小车10.10.24.178。用户确认另一台Ubuntu连接相同Wi-Fi时，数字IP网页可以打开，norco.local打不开，故障类别为名称解析，网页端口和IP访问通路正常。

norco.local通过局域网mDNS解析。已正常访问的操作电脑装有avahi-daemon、libnss-mdns，Avahi运行，NSS hosts行启用mdns4_minimal，/etc/hosts没有固定norco映射。nss-mdns需要可用Avahi参与解析，NSS也需要启用相应模块。[项目官方说明](https://github.com/avahi/nss-mdns)、[mDNS标准](https://www.rfc-editor.org/rfc/rfc6762.html)。另一台电脑的具体组件和配置尚未取得，未对它执行修改。

以下命令供用户在那台打不开域名的Ubuntu上运行，无工作目录要求：

```bash
sudo apt update
sudo apt install -y avahi-daemon libnss-mdns avahi-utils
sudo systemctl enable --now avahi-daemon

avahi-resolve-host-name -4 norco.local
getent ahostsv4 norco.local
```

正常应得到小车当前IP（本次为10.10.24.178），随后打开 http://norco.local:8080/。这些修复命令没有在另一台电脑上代为执行；修复后仍需用上述解析结果验收。

若Avahi能解析但getent无结果，查看NSS：

```bash
grep '^hosts:' /etc/nsswitch.conf
```

正常操作电脑的参考行为：

```text
hosts: files mdns4_minimal [NOTFOUND=return] dns
```

保留另一台电脑已有的其他解析模块，检查mdns4_minimal是否位于dns/resolve之前；修改前先备份并根据实际hosts行处理。若两个解析命令都失败，继续检查Avahi状态及UDP5353组播发现通路。暂时仍可用已验证的数字IP访问网页。

小车公司网地址来自DHCP，可能变化。修复mDNS可以保留使用名称的方式；把当前IP写死到客户端hosts文件会在地址变化后过期。
