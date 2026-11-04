"""Provision via SSH without placing generated credentials in command arguments/logs."""
import configparser
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess

root = Path(__file__).resolve().parent
credentials_file = Path.home() / '.config/norco_car/rdp_credentials.json'
credentials_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
assert not credentials_file.exists(), 'Existing credentials must be reviewed before retrying'
credentials = {'server': '10.10.24.172:3389', 'username': 'norco', 'password': secrets.token_urlsafe(18)}
fd = os.open(credentials_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as stream:
    json.dump(credentials, stream, indent=2)
    stream.write('\n')
ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IPQoS=none', '-o', 'ConnectTimeout=15',
       '-o', 'ControlMaster=auto', '-o', 'ControlPersist=600',
       '-o', 'ControlPath=/home/tulay/.ssh/cm-car-rdp-%C', '-o', 'StrictHostKeyChecking=yes',
       '-o', 'HostKeyAlias=192.168.30.66', '-i', '/home/tulay/.ssh/id_ed25519_car_norco',
       'norco@10.10.24.172']
command = '/usr/bin/python3 -c ' + shlex.quote((root / 'provision_remote.py').read_text())
result = subprocess.run(ssh + [command], input=json.dumps(credentials), text=True,
                        capture_output=True, timeout=120)
(root / 'provision_stderr.log').write_text(result.stderr)
if result.returncode:
    print(result.stderr)
    raise SystemExit(result.returncode)
report = json.loads(result.stdout)
report['local_credentials_file'] = str(credentials_file)
profile_path = Path.home() / '.local/share/remmina/group_rdp_norco_wireless.remmina'
assert not profile_path.exists(), 'Existing Remmina profile must be preserved'
profile_path.parent.mkdir(parents=True, exist_ok=True)
profile = configparser.ConfigParser(interpolation=None)
profile['remmina'] = {'name': '小车无线桌面 RDP', 'protocol': 'RDP',
    'server': credentials['server'], 'username': credentials['username'],
    'domain': '', 'resolution_mode': '2', 'colordepth': '32', 'network': 'auto',
    'security': 'nla', 'cert_ignore': '0', 'ssh_tunnel_enabled': '0', 'useproxyenv': '0'}
fd = os.open(profile_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as stream:
    profile.write(stream)
report['remmina_profile'] = str(profile_path)
(root / 'enable_result.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
print(json.dumps(report, indent=2, ensure_ascii=False))
