#!/usr/bin/env python3
"""Offline Livox SDK2 state-push decoder; never contacts/configures the sensor."""
import argparse, binascii, collections, csv, datetime, hashlib, json
from pathlib import Path
import socket, struct, zlib, zipfile

LABELS = {0x0102:'设备运行环境温度偏高',0x0103:'设备运行环境温度较高',
 0x0104:'球形光窗脏污',0x0105:'升级过程中出现错误',0x0111:'内部器件温度异常',
 0x0112:'内部器件温度异常',0x0113:'内部IMU器件暂停工作',0x0114:'设备运行环境温度高',
 0x0115:'环境温度超过极限、设备停止工作',0x0116:'外部电压异常',0x0117:'设备参数异常',
 0x0118:'内部器件损坏',0x0201:'扫描模块低温加热中',0x0304:'TIA DC异常、测距点云异常',
 0x0401:'检测到以太网连接曾断开过（360S）',0x0402:'PTP同步中断或时间跳变太大',
 0x0403:'PTP版本不受支持',0x0404:'PPS同步异常',0x0405:'时间同步曾发生异常',
 0x0406:'时间同步精度低',0x0407:'缺失GPS信号导致GPS时间同步失败',
 0x0408:'缺失PPS信号导致GPS时间同步失败',0x0409:'GPS信号异常',0x040a:'PTP与gPTP信号同时存在'}
LEVELS={1:'info',2:'warning',3:'error',4:'fatal'}
TZ=datetime.timezone(datetime.timedelta(hours=8))
def stamp(t):return datetime.datetime.fromtimestamp(t,TZ).isoformat(timespec='milliseconds')
def hms(v):
 return {'code':f'0x{v:08X}','abnormal_id':f'0x{v>>16:04X}',
         'level':LEVELS.get(v&255,str(v&255)), 'reserved_byte':(v>>8)&255,
         'meaning':LABELS.get(v>>16,'扫描模块异常' if 0x0210<=v>>16<=0x0219 else '未匹配官方诊断码表')}
def packets(f):
 h=f.read(24)
 formats={b'\xd4\xc3\xb2\xa1':('<',1e6),b'\xa1\xb2\xc3\xd4':('>',1e6),
 b'\x4d\x3c\xb2\xa1':('<',1e9),b'\xa1\xb2\x3c\x4d':('>',1e9)}
 if h[:4] not in formats:raise ValueError('Expected classic PCAP')
 endian,scale=formats[h[:4]]; link=struct.unpack(endian+'I',h[20:24])[0]
 if link not in [1,113,276]:raise ValueError('Unsupported link type '+str(link))
 num=0
 while True:
  ph=f.read(16)
  if not ph:break
  if len(ph)!=16:raise ValueError('Incomplete PCAP record header')
  s,us,cap,wire=struct.unpack(endian+'IIII',ph); b=f.read(cap); num+=1
  if len(b)!=cap:raise ValueError('Incomplete PCAP record body')
  yield num,s+us/scale,b,wire,link,h,ph

def ipv4(b,link):
 if link==276: off=20; et=b[:2]
 elif link==113:off=16;et=b[14:16]
 else:
  off=14;et=b[12:14]
  while et in [b'\x81\x00',b'\x88\xa8']:
   et=b[off+2:off+4];off+=4
 if et!=b'\x08\x00' or len(b)<off+20 or b[off]>>4!=4:return None
 ihl=(b[off]&15)*4;total=struct.unpack('!H',b[off+2:off+4])[0]
 if ihl<20 or len(b)<off+total:return None
 if struct.unpack('!H',b[off+6:off+8])[0]&0x3fff:return None
 return socket.inet_ntoa(b[off+12:off+16]),socket.inet_ntoa(b[off+16:off+20]),b[off+9],b[off+ihl:off+total]

def decode(p):
 if len(p)<24 or p[0]!=0xaa:return None
 length,seq,cmd=struct.unpack_from('<HIH',p,2)
 if cmd!=0x0102:return None
 if length!=len(p):raise ValueError('State-push packet length mismatch')
 crc16=struct.unpack_from('<H',p,18)[0];crc32=struct.unpack_from('<I',p,20)[0]
 if binascii.crc_hqx(p[:18],0xffff)!=crc16:raise ValueError('State-push CRC16 mismatch')
 if zlib.crc32(p[24:])!=crc32:raise ValueError('State-push CRC32 mismatch')
 n,resv=struct.unpack_from('<HH',p,24);off=28;values={}
 for _ in range(n):
  if off+4>len(p):raise ValueError('Truncated TLV header')
  key,size=struct.unpack_from('<HH',p,off);off+=4
  if off+size>len(p):raise ValueError('Truncated TLV value')
  if key in values:raise ValueError('Duplicate TLV key')
  values[key]=p[off:off+size];off+=size
 if off!=len(p):raise ValueError('Trailing bytes after TLV list')
 result={'seq':seq,'key_count':n,'raw_keys':{f'0x{k:04X}':v.hex() for k,v in values.items()}}
 defs={0x8006:('work_state',1,False),0x8007:('core_temp_centi_c',4,True),
       0x8008:('powerup_count',4,False),0x8009:('device_local_time_ns',8,False),
       0x800a:('last_sync_time_ns',8,False),0x800b:('time_offset_ns',8,True),
       0x800c:('time_sync_type',1,False),0x800e:('diag_status',2,False),0x8010:('fw_type',1,False)}
 for key,(name,size,signed) in defs.items():
  if key in values:
   if len(values[key])!=size:raise ValueError(f'Wrong length of {key:04x}')
   result[name]=int.from_bytes(values[key],'little',signed=signed)
 if 0x8011 in values:
  if len(values[0x8011])!=32:raise ValueError('HMS array is not 32 bytes')
  result['hms_codes']=[hms(v) for v in struct.unpack('<8I',values[0x8011]) if v]
 if 'core_temp_centi_c' in result:result['core_temp_c']=result['core_temp_centi_c']/100
 if 0x800d in values:result['legacy_status_code_hex']=values[0x800d].hex()
 if 'diag_status' in result:
  result['module_status']={name:(result['diag_status']>>shift)&15 for name,shift in [('system',0),('scan',4),('ranging',8),('communication',12)]}
 for key,name in [(0x8000,'serial'),(0x8001,'product_info')]:
  if key in values:result[name]=values[key].split(b'\0')[0].decode(errors='replace')
 return result

def analyze(path,out,ip,member=None):
 path=Path(path);out=Path(out);out.mkdir(parents=True,exist_ok=True)
 archive=None
 if member:
  archive=zipfile.ZipFile(path); f=archive.open(member)
 else:f=path.open('rb')
 states=[];counts=collections.Counter();errors=[];streams={};gaps=[];total=0;trunc=0;start=end=None;digest=hashlib.sha256()
 sf=(out/'status_push_packets.pcap').open('wb');header_written=False
 try:
  for num,t,b,wire,link,gh,ph in packets(f):
   total+=1;trunc+=len(b)<wire;start=t if start is None else start;end=t;digest.update(ph);digest.update(b)
   v=ipv4(b,link)
   if not v:continue
   src,dst,proto,p=v
   if src!=ip:continue
   stream=None
   if proto==1 and len(p)>=8 and p[0]==0:stream='icmp_echo_reply'
   elif proto==17 and len(p)>=8:
    sp,dp,size,ck=struct.unpack_from('!HHHH',p);counts[f'{sp}->{dp}']+=1
    if len(p)!=size:errors.append({'frame':num,'error':'UDP length mismatch'});continue
    stream={56300:'point_udp',56400:'imu_udp',56200:'state_push_udp'}.get(sp)
    if sp in [56100,56200]:
     try:state=decode(p[8:])
     except ValueError as e:errors.append({'frame':num,'time':stamp(t),'error':str(e)});state=None
     if state is not None:
      state.update({'frame':num,'host_unix':t,'host_time':stamp(t),'src_port':sp,'dst_port':dp});states.append(state)
      if not header_written:sf.write(gh);header_written=True
      sf.write(ph);sf.write(b)
   if stream:
    info=streams.setdefault(stream,{'count':0,'first_unix':t,'last_unix':t,'max_gap_s':0})
    if info['count']:
     gap=t-info['last_unix']; info['max_gap_s']=max(info['max_gap_s'],gap)
     if gap>=(1.5 if stream=='state_push_udp' else 1):gaps.append({'stream':stream,'before_unix':info['last_unix'],'after_unix':t,'before':stamp(info['last_unix']),'after':stamp(t),'gap_s':gap})
    info['last_unix']=t;info['count']+=1
 finally:
  sf.close();f.close()
  if archive:archive.close()
 codes=collections.Counter(c['code'] for s in states for c in s.get('hms_codes',[]))
 transitions=[];last=None
 fields=['work_state','diag_status','time_sync_type','powerup_count','last_sync_time_ns','time_offset_ns','legacy_status_code_hex']
 for s in states:
  v={k:s[k] for k in fields if k in s};v['hms_codes']=[c['code'] for c in s.get('hms_codes',[])]
  if v!=last:transitions.append({'frame':s['frame'],'host_time':s['host_time'],'state':v});last=v
 outages=[]
 for gap in gaps:
  if gap['stream']!='point_udp':continue
  before=[s for s in states if s['host_unix']<=gap['before_unix']]
  after=[s for s in states if s['host_unix']>=gap['after_unix']]
  x={'point_gap':gap,'last_status_before':before[-1] if before else None,'first_status_after':after[0] if after else None}
  if before and after and 'device_local_time_ns' in before[-1] and 'device_local_time_ns' in after[0]:
   x['device_clock_delta_s']=(after[0]['device_local_time_ns']-before[-1]['device_local_time_ns'])/1e9
   x['host_clock_delta_s']=after[0]['host_unix']-before[-1]['host_unix']
  outages.append(x)
 summary={'source':str(path),'zip_member':member,'ip':ip,'first_time':stamp(start) if start else None,'last_time':stamp(end) if end else None,'total_records':total,'truncated_records':trunc,'record_bytes_sha256':digest.hexdigest(),'udp_counts':dict(counts),'valid_status_pushes':len(states),'decode_errors':errors,'streams':streams,'gaps':gaps,'hms_occurrences':dict(codes),'hms_meanings':{c['code']:c for s in states for c in s.get('hms_codes',[])},'state_transitions':transitions,'status_field_ranges':{k:sorted(set(s[k] for s in states if k in s)) for k in fields+['core_temp_c']},'outage_status_comparison':outages,'key_presence_counts':dict(collections.Counter(k for s in states for k in s['raw_keys']))}
 (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
 (out/'status_pushes.json').write_text(json.dumps(states,ensure_ascii=False,indent=2))
 with (out/'status_timeline.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=['frame','host_time','work_state','core_temp_c','powerup_count','diag_status','time_sync_type','hms_codes']);w.writeheader()
  for s in states:
   row={k:s.get(k,'') for k in w.fieldnames};row['hms_codes']=';'.join(c['code'] for c in s.get('hms_codes',[]));w.writerow(row)
 print(json.dumps({k:summary[k] for k in ['source','first_time','last_time','total_records','valid_status_pushes','decode_errors','hms_occurrences','state_transitions','status_field_ranges']},ensure_ascii=False,indent=2))

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('pcap');p.add_argument('--output',required=True);p.add_argument('--ip',default='192.168.1.197');p.add_argument('--zip-member');a=p.parse_args()
 analyze(a.pcap,a.output,a.ip,a.zip_member)
