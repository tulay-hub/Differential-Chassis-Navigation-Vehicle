import sys,os,select,time,json,termios,datetime
from pathlib import Path
sys.path[:0]=['/home/norco/car_controller/scripts','/home/norco/ultrasonic']
from zlac_readonly_probe import Port
from dyp_protocol import read_request,take_reply,ProtocolError
stable='/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_BH00C1OG-if00-port0'
assert os.path.realpath(stable)=='/dev/ttyUSB0','USB serial identity changed'
assert os.path.realpath(stable)!=os.path.realpath('/dev/ttyVIZ1')
result={'tested_at':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),'port':stable,'device':os.path.realpath(stable),'function_code':3,'configuration_writes':False,'motor_commands_sent':False,'attempts':[]}
def receive(fd,seconds):
 raw=bytearray();end=time.monotonic()+seconds
 while time.monotonic()<end:
  if select.select([fd],[],[],max(0,end-time.monotonic()))[0]:
   try:part=os.read(fd,4096)
   except BlockingIOError:continue
   if part:raw.extend(part)
 return bytes(raw)
def query(fd,address,register,timeout=1.2):
 termios.tcflush(fd,termios.TCIFLUSH);tx=read_request(address,register);started=time.monotonic();assert os.write(fd,tx)==len(tx);termios.tcdrain(fd)
 raw=bytearray();buf=bytearray();value=None;error=None;end=time.monotonic()+timeout
 while time.monotonic()<end:
  if not select.select([fd],[],[],max(0,end-time.monotonic()))[0]:break
  try:part=os.read(fd,4096)
  except BlockingIOError:continue
  raw.extend(part);buf.extend(part)
  try:value=take_reply(buf,address)
  except ProtocolError as e:error=str(e);break
  if value is not None:break
 return {'register':hex(register),'request_hex':tx.hex(),'response_hex':bytes(raw).hex(),'value':value,'error':error,'elapsed_s':round(time.monotonic()-started,4)}
for baud in [9600,115200]:
 row={'baud':baud,'address':1,'parameters':[],'channels':[]}
 try:
  with Port(stable,baud,'current') as p:
   row['passive_hex']=receive(p.fd,.8).hex()
   for cycle in range(2):
    for reg in [0x0200,0x0201,0x0202]:
     sample=query(p.fd,1,reg);sample['cycle']=cycle+1;row['parameters'].append(sample)
    vals={x['register']:x['value'] for x in row['parameters'][-3:]}
    if vals.get('0x200')==1 and vals.get('0x201')==({9600:3,115200:9}[baud]) and vals.get('0x202') in (0,1):
     row['identity_confirmed']=True;break
   if row.get('identity_confirmed'):
    for cycle in range(6):
     for channel in range(1,9):
      sample=query(p.fd,1,0x0105+channel,timeout=1.5);sample.update(channel=channel,cycle=cycle+1);row['channels'].append(sample)
      time.sleep(.05)
 except Exception as e:row['port_error']=type(e).__name__+': '+str(e)
 result['attempts'].append(row)
 if row.get('identity_confirmed'):break
result['identity_confirmed']=any(x.get('identity_confirmed') for x in result['attempts'])
result['received_bytes']=sum(len(bytes.fromhex(x.get('passive_hex','')))+sum(len(bytes.fromhex(q['response_hex'])) for q in x['parameters']+x['channels']) for x in result['attempts'])
print(json.dumps(result,ensure_ascii=False))
