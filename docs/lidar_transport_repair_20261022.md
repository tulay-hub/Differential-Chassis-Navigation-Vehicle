# MID360 点云转发掉频修复与实流验收

日期：2026-10-22。状态：用户已明确确认安装；正式修复已部署，生产话题 60 秒实流验收通过。

## 定位结果

- 旧转发服务端点 GUID 以 010f7f01 开头，后启动的 Livox 驱动为 010f1b64，DDS 主机标识不同；旧服务启动于开机阶段。结合启动时序，判断与网络尚未就绪时创建 DDS 参与者有关。
- 同机新建、使用原样序列化转发代码的诊断转发器接近 10 Hz，旧服务约 2 Hz。单次序列化标签替换及发布中位约 1 ms，排除点遍历/计算瓶颈。
- 旧进程仅映射开机阶段其他参与者的共享内存，未映射后启动驱动的段；UDP RcvbufErrors 从 11410 增至 16606。默认 rmem_max/rmem_default 均 212992 字节，而单帧约 0.52 MB。
- 仅重启转发服务后，现有话题恢复约 9.4/9.8 Hz。这一阶段为定位对照，随后已正式安装下述修复。

## 强制 UDP 对照

| 配置 | 左前原始接收 Hz | 右后原始接收 Hz | 左前最大间隔 s | 右后最大间隔 s |
|---|---:|---:|---:|---:|
| 208 KiB 接收缓冲 | 4.528 | 3.310 | 0.800 | 1.001 |
| 8 MiB 接收缓冲 | 10.000 | 9.997 | 0.117 | 0.117 |

两次对照均禁用 SHM 强制走 UDP，系统上限均临时允许 8 MiB，仅进程实际接收缓冲不同。大缓冲采样尾部测试驱动到达运行时限，总帧数为每路 128；表中频率按首末收到帧计算，未将其表述为连续 15 秒全部有数据。

## 候选程序验证

| 候选话题 | 20 秒帧数 | 实收 Hz | 最大间隔 s | 正确扫描坐标系 |
|---|---:|---:|---:|---|
| `/diagnostics/candidate_116` | 200 | 9.998 | 0.110 | lidar_front_left_scan |
| `/diagnostics/candidate_197` | 200 | 9.998 | 0.110 | lidar_rear_right_scan |

原始/候选相同时间戳帧共匹配 369 对，零字节不一致。原始数据先按原有算法替换预期 frame_id，再比较整条序列化消息的 SHA256，覆盖坐标、字段、点数据和时间戳；检测没有任何时间戳倒退或重复。原始订阅者自身仍有少量未接收帧，因此只对成功配对的帧作完整性结论。

候选节点成功加载专用 XML 并创建 16802336 字节的 SHM 文件（16 MiB 数据段加管理开销），无 XML 解析错误。4 项现有序列化单元测试通过，Python 语法检查通过。

## 已准备的持久修改

- `car_base/lidar_frames.py`：在创建 DDS 参与者前为 Fast DDS 默认加载专用 XML，保留显式外部 profile；内核缓冲上限过小时输出提示。
- `config/lidar_fastdds.xml`：UDP receiveBufferSize=8388608，SHM segment_size=16777216，同时保留 UDP 和 SHM，未修改传感器 QoS、话题、外参或点坐标。
- `deployment/60-car-lidar-dds.conf`：将 net.core.rmem_max 允许上限设为 8 MiB，不改变全系统默认接收缓冲；正式安装目标 `/etc/sysctl.d/60-car-lidar-dds.conf`。

安装程序：`diagnostics/2026-10-22/lidar_repair/install_repair.py`。会在主控板 `/home/norco/car_controller/logs/source_backups/lidar_transport_<时间>/` 备份原文件和安装清单，再原子替换三项文件、安装 sysctl 配置并只重启 car-lidar-frames.service。已执行安装，备份位于 `/home/norco/car_controller/logs/source_backups/lidar_transport_20261022T110831/`；主控板实际代码、XML 和 `/etc/sysctl.d/60-car-lidar-dds.conf` 的 SHA256 均与本地候选一致。

## 当前边界

诊断驱动和候选节点已清理，临时参数先恢复后再正式安装，详见 cleanup.json 与 deployment.json。正式转发代码和内核上限配置已持久保存。雷达驱动目前由临时 systemd 单元 `car-livox-runtime.service` 持续运行，使用相同传输 XML，退出 SSH 不会停止；该临时单元不会在主控板重启后自动创建，本次未配置驱动开机自启。底盘最终仍 DISABLED、无控制占用、目标轮速为零。没有发送底盘运动、使能、清故障或超声波请求。

尚未执行冷启动、跨主机 Wi-Fi 点云订阅、长时运行测试；本次结果针对主控板本机点云接收/转发。正式安装后的生产话题验收已完成，见下节。

## 官方配置依据

- [Fast DDS 2.6 传输 XML 配置](https://fast-dds.docs.eprosima.com/en/2.6.x/fastdds/xml_configuration/transports.html)：receiveBufferSize、SHM segment_size。
- [Fast DDS 2.6 SHM](https://fast-dds.docs.eprosima.com/en/2.6.x/fastdds/transport/shared_memory/shared_memory.html)：默认段大小及段容量接近消息大小时的数据丢失风险。
- [Fast DDS GUID 主机识别说明](https://fast-dds.docs.eprosima.com/en/2.x/fastdds/transport/shared_memory/shared_memory.html)：前四字节用于同机识别。

详细 JSON、候选日志和对照脚本均位于 diagnostics/2026-10-22/lidar_repair/。

## 正式安装后 60 秒验收

实际采样时长 60.025 秒。

| 生产话题 | 接收帧数 | 实收 Hz | 最大间隔 ms | 时间戳年龄中位数 ms | 最大年龄 ms |
|---|---:|---:|---:|---:|---:|
| `/livox/lidar_192_168_1_116` | 601 | 9.9995 | 109.30 | 108.07 | 119.78 |
| `/livox/points_116` | 600 | 9.9987 | 111.38 | 113.39 | 127.51 |
| `/livox/lidar_192_168_1_197` | 600 | 9.9985 | 110.47 | 115.83 | 128.00 |
| `/livox/points_197` | 600 | 9.9984 | 109.90 | 119.63 | 133.34 |

共匹配左前 600 对、右后 600 对相同时间戳消息，零字节不一致、零时间戳倒退/重复；左前采样首末边界原始比转发多 1 帧，不据此声称长期绝对零丢帧。同期 20 秒六路采样：四路点云均约 10 Hz，两路 IMU 均约 200 Hz，扫描 TF 均可查询，抽样点有效。

UDP RcvbufErrors 在验收前后均为 19254，无新增接收缓冲溢出。该项是系统累计计数，不能解释为历史零错误；系统 SndbufErrors 为 2，属于不同统计，本报告未将其混称为零总网络丢包。

## 8 MiB 缓冲影响

- 系统 rmem_default 仍 212992 字节（208 KiB），rmem_max=8388608 字节（8 MiB）；提高的是允许上限，专用 Fast DDS 配置才显式请求 8 MiB。
- UDP 缓冲是容量限制，不会等待装满再交付，也不等于立刻预留全部允许容量；Linux SO_RCVBUF 返回的限额还包含内核记账开销，不能将配置值当作唯一的实际占用。
- 调大缓冲不能消除处理阻塞；处理跟不上时可能排队、增加旧数据延迟。因此同时检验消息年龄、频率、时间戳和资源使用，而不只看帧数。
- 验收期间主控板总内存 7918 MiB，可用约 7013～7066 MiB，交换区使用为 0；启动后快照转发进程 RSS 77684 KiB、驱动 RSS 64164 KiB，包含共享内存映射，不能相加作为新增独占内存。
- 60 秒实测转发消息年龄中位数约 113/120 ms、最大约 128/133 ms，没有本次测试可见的秒级积压；年龄含扫描采集时间，不是纯网络延迟。

[Linux 内核缓冲参数说明](https://www.kernel.org/doc/html/latest/admin-guide/sysctl/net.html)；[Linux socket SO_RCVBUF 说明](https://man7.org/linux/man-pages/man7/socket.7.html)。

新增证据：production_validation.json、production_streams.json、memory_before.txt、runtime_after.txt、final_state.txt、deployment.json。
