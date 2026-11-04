#!/usr/bin/env python3
"""Split pcap at record boundaries into independent time segments and ZIPs."""
import argparse,json,struct,hashlib,zipfile
from pathlib import Path
from datetime import datetime

def main():
 p=argparse.ArgumentParser();p.add_argument('--directory',type=Path,required=True);p.add_argument('--parts',type=int,default=5);a=p.parse_args();root=a.directory;source=root/'all_interfaces_full.pcap';out=root/'wechat';out.mkdir(exist_ok=False)
 result=json.loads((root/'result.json').read_text());last=max(v['last_epoch_s'] for v in result['udp']['streams'].values());parts=[];z=None;entry=None;rawhash=hashlib.sha256();fullhash=hashlib.sha256();idx=-1;count=0
 with source.open('rb') as f:
  header=f.read(24);fullhash.update(header);endian='<' if header[:4].hex() in ['d4c3b2a1','4d3cb2a1'] else '>';scale=1e9 if header[:4].hex() in ['4d3cb2a1','a1b23c4d'] else 1e6;first=None
  while True:
   h=f.read(16)
   if not h:break
   if len(h)!=16:raise RuntimeError('Incomplete packet header')
   sec,frac,size,orig=struct.unpack(endian+'IIII',h);body=f.read(size)
   if len(body)!=size:raise RuntimeError('Incomplete packet payload')
   record=h+body;at=sec+frac/scale
   if first is None:first=at;span=max(last-first,1)/a.parts
   target=min(a.parts-1,max(0,int((at-first)/span)))
   if target>idx:
    if entry is not None:
     entry.close();z.close();parts[-1]['pcap_sha256']=rawhash.hexdigest();print('PART_WRITTEN '+json.dumps(parts[-1]),flush=True)
    idx=target;name=f'197_capture_{idx+1:02d}_of_{a.parts:02d}';z=zipfile.ZipFile(out/(name+'.zip'),'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1,allowZip64=True);entry=z.open(name+'.pcap','w',force_zip64=True);entry.write(header);rawhash=hashlib.sha256(header)
    parts.append({'part':idx+1,'zip_name':name+'.zip','pcap_name':name+'.pcap','start_epoch_s':at,'end_epoch_s':at,'packets':0,'pcap_bytes':24})
   entry.write(record);rawhash.update(record);fullhash.update(record);parts[-1]['end_epoch_s']=at;parts[-1]['packets']+=1;parts[-1]['pcap_bytes']+=len(record);count+=1
 if entry is not None:entry.close();z.close();parts[-1]['pcap_sha256']=rawhash.hexdigest()
 if fullhash.hexdigest()!=result['pcap_sha256']:raise RuntimeError('Source hash mismatch')
 for part in parts:
  start=datetime.fromtimestamp(part['start_epoch_s']).astimezone().strftime('%H:%M:%S');end=datetime.fromtimestamp(part['end_epoch_s']).astimezone().strftime('%H:%M:%S')
  notes=f"197雷达同步抓包，第{part['part']}/{a.parts}段。\n时间：2026-11-03 {start} 至 {end}（中国时间）。\n解压本ZIP后，用Wireshark打开同名.pcap即可，不需要与其他段合并。\n本段保留所有网卡可见的原始报文，未做捕获过滤或报文截短。\n五段合计对应完整原始抓包；详细异常时刻见总说明。\n"
  with zipfile.ZipFile(out/part['zip_name'],'a',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as arc:arc.writestr('说明.txt',notes.encode('utf-8-sig'))
  path=out/part['zip_name'];digest=hashlib.sha256()
  with path.open('rb') as f:
   for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
  part.update(zip_bytes=path.stat().st_size,zip_sha256=digest.hexdigest(),start_time=start,end_time=end)
 manifest={'parts':parts,'original_pcap_sha256':result['pcap_sha256'],'original_pcap_bytes':source.stat().st_size,'total_packets':count,'all_packets_preserved':count==result['udp']['total_packets'],'note':'Each ZIP contains a standalone PCAP and instructions. Ordered concatenation of PCAP record bodies reconstructs the exact original PCAP.'}
 (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2));print('PACK_RESULT '+json.dumps(manifest,ensure_ascii=False),flush=True)
if __name__=='__main__':main()
