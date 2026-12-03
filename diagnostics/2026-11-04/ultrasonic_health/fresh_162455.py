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
result['test']='fresh 20-second 8-interface check';samples=[]
with Port(stable,9600,'current') as p:
 result['parameters']=[query(p.fd,1,reg) for reg in [0x0200,0x0201,0x0202]]
 start=time.monotonic();cycle=0
 while time.monotonic()-start<20:
  cycle+=1
  for channel in range(1,9):
   q=query(p.fd,1,0x0105+channel,timeout=1.2);q.update(channel=channel,cycle=cycle,wall_time=time.time(),relative_s=round(time.monotonic()-start,3));samples.append(q)
   time.sleep(.015)
result['samples']=samples;result['duration_s']=round(time.monotonic()-start,3)
print(json.dumps(result,ensure_ascii=False))
