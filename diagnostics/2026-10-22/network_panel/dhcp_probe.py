"""Bounded DHCP DISCOVER only: never REQUEST/ACK or apply an address/route."""
import json
import secrets
import select
import socket
import struct
import time

interface='eth0'
mac=bytes.fromhex(open('/sys/class/net/'+interface+'/address').read().strip().replace(':',''))
xid=secrets.randbits(32)
boot=struct.pack('!BBBBIHH4s4s4s4s16s64s128s',1,1,6,0,xid,0,0x8000,
    b'\0'*4,b'\0'*4,b'\0'*4,b'\0'*4,mac+b'\0'*10,b'\0'*64,b'\0'*128)
dhcp=boot+b'\x63\x82\x53\x63'+b'\x35\x01\x01'+b'\x3d\x07\x01'+mac+b'\x37\x04\x01\x03\x06\x36\xff'
udp=struct.pack('!HHHH',68,67,8+len(dhcp),0)+dhcp
ip=struct.pack('!BBHHHBBH4s4s',0x45,0,20+len(udp),xid&65535,0,64,17,0,b'\0'*4,b'\xff'*4)
words=struct.unpack('!10H',ip);checksum=sum(words)
while checksum>>16:checksum=(checksum&65535)+(checksum>>16)
ip=ip[:10]+struct.pack('!H',(~checksum)&65535)+ip[12:]
packet=b'\xff'*6+mac+b'\x08\x00'+ip+udp
offers=[]
with socket.socket(socket.AF_PACKET,socket.SOCK_RAW,socket.htons(0x0800)) as sock:
    sock.bind((interface,0));sock.setblocking(False)
    start=time.monotonic();next_send=0
    while time.monotonic()-start<6:
        elapsed=time.monotonic()-start
        if elapsed>=next_send:sock.send(packet);next_send+=2
        if not select.select([sock],[],[],.15)[0]:continue
        data=sock.recv(65535)
        if len(data)<282 or data[23]!=17:continue
        offset=14+(data[14]&15)*4
        if struct.unpack_from('!HH',data,offset)!=(67,68):continue
        body=data[offset+8:]
        if len(body)<240 or struct.unpack_from('!I',body,4)[0]!=xid:continue
        options={};i=240
        while i<len(body):
            code=body[i];i+=1
            if code==255:break
            if code==0:continue
            if i>=len(body):break
            n=body[i];i+=1;options[code]=body[i:i+n];i+=n
        if options.get(53)!=b'\x02':continue
        def ips(code):return [socket.inet_ntoa(options[code][i:i+4]) for i in range(0,len(options.get(code,b'')),4)]
        offer={'server_mac':':'.join('%02x'%v for v in data[6:12]),
            'offered_ip':socket.inet_ntoa(body[16:20]),'server':ips(54),'gateway':ips(3),'netmask':ips(1)}
        if offer not in offers:offers.append(offer)
print(json.dumps({'interface':interface,'mac':mac.hex(':'),'discover_only':True,'offers':offers},indent=2))
