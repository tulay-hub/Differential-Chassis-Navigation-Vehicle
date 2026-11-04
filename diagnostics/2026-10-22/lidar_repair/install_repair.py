"""Apply the three scoped transport files with a complete prior-file backup."""
import base64
import json
from pathlib import Path
import subprocess

root = Path(__file__).resolve().parents[3]
paths = ["car_base/lidar_frames.py", "config/lidar_fastdds.xml",
         "deployment/60-car-lidar-dds.conf"]
payload = {p: base64.b64encode((root/p).read_bytes()).decode() for p in paths}
program = '''
import base64, datetime, hashlib, json, os, shutil, subprocess
from pathlib import Path
files = PAYLOAD
root = Path('/home/norco/car_controller')
stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
backup = root/'logs/source_backups'/('lidar_transport_'+stamp)
backup.mkdir(parents=True)
manifest = {'backup':str(backup), 'files':{}, 'runtime_rmem_max_before_test':212992}
for name, encoded in files.items():
    target = root/name
    prior = backup/'previous'/name
    prior.parent.mkdir(parents=True,exist_ok=True)
    data = base64.b64decode(encoded)
    if target.exists():
        shutil.copy2(target,prior)
    candidate = backup/'candidate'/name
    candidate.parent.mkdir(parents=True,exist_ok=True)
    candidate.write_bytes(data)
    manifest['files'][name] = {'existed':target.exists(), 'sha256':hashlib.sha256(data).hexdigest()}
sysctl = Path('/etc/sysctl.d/60-car-lidar-dds.conf')
manifest['sysctl_existed'] = sysctl.exists()
if sysctl.exists():
    shutil.copy2(sysctl, backup/'previous_sysctl.conf')
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\\n')
for name in files:
    target=root/name
    target.parent.mkdir(parents=True,exist_ok=True)
    staged=target.with_name(target.name+'.lidar_transport_new')
    shutil.copy2(backup/'candidate'/name,staged)
    os.replace(staged,target)
compile((root/'car_base/lidar_frames.py').read_text(),str(root/'car_base/lidar_frames.py'),'exec')
subprocess.run(['sudo','-n','install','-m','644',str(root/'deployment/60-car-lidar-dds.conf'),str(sysctl)],check=True)
manifest['sysctl_apply'] = subprocess.check_output(['sudo','-n','sysctl','-p',str(sysctl)],text=True).strip()
subprocess.run(['sudo','-n','systemctl','restart','car-lidar-frames.service'],check=True)
manifest['service_active'] = subprocess.check_output(['systemctl','is-active','car-lidar-frames.service'],text=True).strip()
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\\n')
print(json.dumps(manifest,indent=2))
'''.replace('PAYLOAD', repr(payload))
args = ['ssh', '-S', 'none', '-i', '/home/tulay/.ssh/id_ed25519_car_norco',
        '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
        'norco@192.168.66.1', '/usr/bin/python3 -']
result = subprocess.run(args, input=program, text=True, capture_output=True)
if result.stderr:
    print(result.stderr, end='', file=__import__('sys').stderr)
print(result.stdout, end='')
raise SystemExit(result.returncode)
