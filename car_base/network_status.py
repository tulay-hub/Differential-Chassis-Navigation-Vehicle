"""Cached, unprivileged network observations; never changes links or credentials."""
import copy
import ipaddress
import json
from pathlib import Path
import subprocess
import threading
import time

DEFAULT_PATH=Path(__file__).resolve().parents[1]/'config/web_network.json'
EDITABLE=('router_name','router_admin_ip','router_ssid_24g','router_ssid_5g','router_mode')


def lan_address(address):
    try:
        value=ipaddress.ip_address(address)
        return value.version==4 and any(value in ipaddress.ip_network(n) for n in
            ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))
    except ValueError:return False


def split_nmcli(line):
    fields,field,escaped=[],[],False
    for char in line:
        if escaped:field.append(char);escaped=False
        elif char=='\\':escaped=True
        elif char==':':fields.append(''.join(field));field=[]
        else:field.append(char)
    fields.append(''.join(field))
    return fields


def router_lease(paths, macs, hotspot_ip, now=None):
    now=time.time() if now is None else now
    network=ipaddress.ip_network(hotspot_ip+'/24',strict=False)
    matches=[]
    for path in paths:
        try:lines=Path(path).read_text().splitlines()
        except OSError:continue
        for line in lines:
            parts=line.split()
            if len(parts)<4 or parts[1].lower() not in macs:continue
            try:
                expiry=int(parts[0]);address=ipaddress.ip_address(parts[2])
                if address in network and (expiry==0 or expiry>now):
                    matches.append({'ip':str(address),'mac':parts[1].lower(),'expires_at':expiry})
            except ValueError:continue
    return max(matches,key=lambda row:row['expires_at'],default=None)


class NetworkInfo:
    def __init__(self, path=DEFAULT_PATH):
        self.path=Path(path)
        self.lock=threading.Lock()
        self.wake=threading.Event()
        self.stopped=threading.Event()
        self.cached={'available':False,'reason':'正在读取网络状态','interfaces':[]}
        self.thread=threading.Thread(target=self.run,daemon=True,name='web-network-status')

    def config(self):
        return json.loads(self.path.read_text())

    def start(self):self.thread.start()

    def close(self):
        self.stopped.set();self.wake.set()
        if self.thread.is_alive():self.thread.join(timeout=1)

    def snapshot(self, peer=None):
        with self.lock:result=copy.deepcopy(self.cached)
        lease=result.get('router',{}).get('lease')
        peers=result.pop('_neighbors',{})
        macs=result.get('router',{}).get('known_macs',[])
        result['request_via_router']=bool(peer and (
            (lease and peer==lease['ip']) or peers.get(peer,'').lower() in macs))
        return result

    def save(self, values):
        if set(values)!=set(EDITABLE):raise ValueError('网络记录字段不完整')
        for key,value in values.items():
            if not isinstance(value,str) or len(value)>64 or any(ord(c)<32 for c in value):
                raise ValueError('网络名称或地址格式无效')
        if not values['router_name'].strip():raise ValueError('请填写路由器名称')
        address=ipaddress.ip_address(values['router_admin_ip'])
        if address.version!=4 or not address.is_private or address.is_loopback or address.is_unspecified or address.is_multicast:
            raise ValueError('管理地址需为局域网 IPv4 地址')
        if values['router_mode'] not in ('repeater','wisp','wired_ap'):
            raise ValueError('接入方式无效')
        if any(len(values[k].encode())>32 for k in ('router_ssid_24g','router_ssid_5g')):
            raise ValueError('Wi-Fi 名称不能超过32字节')
        with self.lock:
            config=self.config();config.update({k:v.strip() for k,v in values.items()})
            temp=self.path.with_name(self.path.name+'.new')
            temp.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n')
            temp.replace(self.path)
        self.wake.set()
        return {k:config[k] for k in EDITABLE}

    def save_access(self, values, current_address, required_addresses):
        by_interface=set(values)=={'interface_macs'}
        by_address=set(values)=={'action','address'}
        if not by_interface and not by_address:raise ValueError('请选择网络接口或填写控制地址')
        with self.lock:
            if not self.cached.get('available'):raise ValueError('请等待网络状态就绪')
            config=self.config()
            selected=values['interface_macs'] if by_interface else config.get('enabled_interface_macs',[])
            if not isinstance(selected,list) or len(selected)>8 or any(not isinstance(mac,str) for mac in selected):
                raise ValueError('网络接口格式无效')
            selected=list(dict.fromkeys(mac.lower() for mac in selected))
            known={r['mac']:r for r in self.cached['interfaces'] if r.get('mac') and r['role']!='sensor'}
            if by_interface and any(mac not in known for mac in selected):
                raise ValueError('网络接口不存在或为雷达专用接口')
            local={ip for row in self.cached['interfaces'] if row['role']!='sensor'
                   for ip in row['addresses'] if lan_address(ip)}
            explicit=list(config.get('enabled_addresses',[]))
            if by_address:
                action,address=values['action'],values['address']
                if action not in ('add','remove') or not isinstance(address,str) or not lan_address(address):
                    raise ValueError('请填写有效的局域网 IPv4 地址，不含 http:// 或端口')
                if action=='add':
                    if address not in local:raise ValueError('该地址不是小车当前接口的 IP；请先让小车接入对应网络，再刷新选择地址')
                    if address not in explicit and address not in required_addresses:explicit.append(address)
                    if len(explicit)>16:raise ValueError('额外控制地址最多16个')
                else:explicit=[ip for ip in explicit if ip!=address]
            addresses=set(required_addresses)|(set(explicit)&local)|{ip for mac in selected if mac in known
                for ip in known[mac]['addresses'] if lan_address(ip)}
            if current_address not in addresses:
                raise ValueError('不能关闭当前使用的入口，请先从保留入口登录后再关闭此网络')
            config['enabled_interface_macs']=selected
            config['enabled_addresses']=explicit
            temp=self.path.with_name(self.path.name+'.new')
            temp.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n');temp.replace(self.path)
        self.wake.set()
        return selected

    @staticmethod
    def command(args):
        result=subprocess.run(args,capture_output=True,text=True,timeout=2)
        if result.returncode:raise RuntimeError('网络信息读取失败：'+args[0])
        return result.stdout

    def collect(self):
        config=self.config()
        addresses=json.loads(self.command(['ip','-j','-4','addr','show']))
        routes=json.loads(self.command(['ip','-j','-4','route','show']))
        warnings=[]
        try:
            wifi={r[2]:{'ssid':r[1],'signal':int(r[3]) if r[3].isdigit() else None}
                for r in (split_nmcli(line) for line in self.command(
                    ['nmcli','-t','-f','IN-USE,SSID,DEVICE,SIGNAL','device','wifi','list','--rescan','no']).splitlines())
                if len(r)==4 and r[0]=='*'}
        except (OSError,RuntimeError,subprocess.TimeoutExpired):
            wifi={};warnings.append('Wi-Fi 名称暂不可读取')
        defaults=sorted((r for r in routes if r.get('dst')=='default'),key=lambda r:r.get('metric',0))
        upstream=defaults[0] if defaults else {}
        interfaces=[]
        for row in addresses:
            if row['ifname']=='lo':continue
            interface=row['ifname'];ips=[a['local'] for a in row.get('addr_info',[])
                if a.get('scope')=='global' and not a['local'].startswith('169.254.')]
            role='hotspot' if interface==config['hotspot_interface'] else 'uplink' if interface==upstream.get('dev') else 'wired'
            if '192.168.1.50' in ips:role='sensor'
            try:mac=(Path('/sys/class/net')/interface/'address').read_text().strip().lower()
            except OSError:mac=''
            interfaces.append({'name':interface,'role':role,'connected':'LOWER_UP' in row.get('flags',[]),
                'mac':mac,'addresses':ips,'ssid':wifi.get(interface,{}).get('ssid'),
                'signal_pct':wifi.get(interface,{}).get('signal') if role=='uplink' else None})
        leases=router_lease(Path('/var/lib/NetworkManager').glob('dnsmasq-*.leases'),
                            config['router_macs'],config['hotspot_address'])
        try:
            neighbors=json.loads(self.command(['ip','-j','neigh','show']))
            peers={r['dst']:r.get('lladdr','') for r in neighbors}
        except (OSError,RuntimeError,subprocess.TimeoutExpired):peers={}
        hotspot=next((r for r in interfaces if r['role']=='hotspot'),{})
        uplink=next((r for r in interfaces if r['role']=='uplink'),{})
        return {'available':True,'observed_at':time.time(),'interfaces':interfaces,
            'upstream':{**uplink,'gateway':upstream.get('gateway')},'hotspot':hotspot,
            'primary_url':'http://%s:%s/'%(config['hotspot_address'],config['web_port']),
            'wired_url':'http://%s:%s/'%(config['wired_address'],config['web_port']),
            'router':{**{k:config[k] for k in EDITABLE},'lease':leases,
                'known_macs':config['router_macs'],'upstream_target':hotspot.get('ssid') or 'NORCO-CAR',
                'admin_url':'http://'+config['router_admin_ip']+'/'},
            '_neighbors':peers,'warnings':warnings}

    def run(self):
        while not self.stopped.is_set():
            try:result=self.collect()
            except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired):
                result={'available':False,'reason':'网络信息暂不可用，控制连接不受影响','interfaces':[]}
            with self.lock:self.cached=result
            self.wake.wait(8);self.wake.clear()
