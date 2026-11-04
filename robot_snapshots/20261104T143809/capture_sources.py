from pathlib import Path
import os,sys,tarfile,hashlib,json,io,subprocess,datetime,gzip
excluded={'.git','__pycache__','.pytest_cache','.mypy_cache','build','install','log','node_modules'}
files=[]
def collect(path,prefix):
 path=Path(path)
 if not path.exists():return
 if path.is_file():files.append((path,prefix));return
 for base,dirs,names in os.walk(path,followlinks=False):
  dirs[:]=sorted(n for n in dirs if n not in excluded)
  for name in sorted(names):
   p=Path(base)/name
   if name=='.git' or p.suffix in ('.pyc','.pyo') or p.is_symlink():continue
   if p.is_file():files.append((p,str(Path(prefix)/p.relative_to(path))))
car=Path('/home/norco/car_controller');alg=Path('/home/norco/algorithm_ws')
for name in ['car_base','web','config','scripts','deployment','tests','models','examples','docs']:
 collect(car/name,'car_controller/'+name)
for name in ['README.md','install_ros_runtime.py']:collect(car/name,'car_controller/'+name)
for name in ['src','scripts','config','deployment','tests','integrations','third_party']:
 collect(alg/name,'algorithm_ws/'+name)
for p in sorted(alg.iterdir()):
 if p.is_file() and p.suffix in ['.md','.json','.repos']:collect(p,'algorithm_ws/'+p.name)
for p in Path('/etc/systemd/system').glob('*'):
 if p.is_file() and not p.is_symlink() and p.name.startswith(('car-','h7-platform','h7-web-gateway','norco-car-hotspot')):
  collect(p,'runtime_configuration/systemd/'+p.name)
collect('/etc/avahi/avahi-daemon.conf','runtime_configuration/avahi/avahi-daemon.conf')
collect('/home/norco/encoder_imu_fusion/config','runtime_configuration/encoder_imu_fusion/config')
manifest={'schema':1,'captured_at':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),'roots':{'car_controller':str(car),'algorithm_ws':str(alg)},'excluded':['build/install/logs/bags/databases/map data','Git object databases','Python caches','SSH keys, web authentication and NetworkManager connection secrets'],'files':{},'repositories':[]}
for root in [alg/'src/navigation2',alg/'src/slam_toolbox',alg/'src/drivers/livox_ros_driver2',alg/'src/mapping/cartographer_ros',alg/'third_party/cartographer']:
 if not root.exists():continue
 cmd=['git','-C',str(root)]
 rev=subprocess.run(cmd+['rev-parse','HEAD'],capture_output=True,text=True)
 if rev.returncode==0:
  dirty=subprocess.run(cmd+['status','--porcelain'],capture_output=True,text=True).stdout
  manifest['repositories'].append({'path':str(root),'head':rev.stdout.strip(),'dirty':bool(dirty.strip()),'changes':dirty.splitlines()[:300]})
with gzip.GzipFile(fileobj=sys.stdout.buffer,mode='wb',compresslevel=3) as compressed, tarfile.open(fileobj=compressed,mode='w|') as archive:
 for p,name in files:
  before=p.stat();raw=p.read_bytes();after=p.stat()
  if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise RuntimeError('Source changed during capture: '+str(p))
  digest=hashlib.sha256(raw).hexdigest();manifest['files'][name]={'source_path':str(p),'sha256':digest,'size':len(raw),'mode':before.st_mode&0o777,'mtime_ns':before.st_mtime_ns}
  item=tarfile.TarInfo(name);item.size=len(raw);item.mode=before.st_mode&0o777;item.mtime=before.st_mtime;archive.addfile(item,io.BytesIO(raw))
 data=json.dumps(manifest,ensure_ascii=False,indent=2).encode();item=tarfile.TarInfo('SNAPSHOT_MANIFEST.json');item.size=len(data);item.mode=0o600;archive.addfile(item,io.BytesIO(data))
print(json.dumps({'files':len(files),'bytes':sum(x['size'] for x in manifest['files'].values()),'captured_at':manifest['captured_at']},ensure_ascii=False),file=sys.stderr)
