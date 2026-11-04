"""Provision GNOME 42 RDP on the existing NORCO desktop. Input: JSON via SSH."""
import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

os.environ['XDG_RUNTIME_DIR'] = '/run/user/1000'
os.environ['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=/run/user/1000/bus'


def run(*args, input=None, check=True):
    result = subprocess.run(args, input=input, capture_output=True, text=True, timeout=30)
    if check and result.returncode:
        raise RuntimeError(f'{args!r}: {result.stderr.strip() or result.stdout.strip()}')
    return result.stdout.strip()


def private_write(path, content, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, 'w') as stream:
        stream.write(content)


assert os.geteuid() == 1000 and socket.gethostname() == 'norco'
data = json.load(sys.stdin)
assert data['username'] == 'norco' and len(data['password']) >= 20
home = Path.home()
credentials = home / '.config/norco-rdp/credentials.json'
loader = home / '.local/libexec/norco-rdp-load-credentials.py'
dropin = home / '.config/systemd/user/gnome-remote-desktop.service.d/10-norco-credentials.conf'
tls_dir = home / '.local/share/gnome-remote-desktop'
key, cert = tls_dir / 'norco-rdp.key', tls_dir / 'norco-rdp.crt'
for path in (credentials, loader, dropin, key, cert):
    assert not path.exists(), f'Will not overwrite existing file: {path}'
assert run('gsettings', 'get', 'org.gnome.desktop.remote-desktop.rdp', 'enable') == 'false'
stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
backup = home / '.local/state/norco-rdp-backups' / stamp
backup.mkdir(parents=True, mode=0o700)
before = run('dconf', 'dump', '/org/gnome/desktop/remote-desktop/')
private_write(backup / 'settings.dconf', before + '\n')
services = ('car-base-controller', 'car-base-ros2', 'car-robot-description', 'car-web-controller', 'norco-vnc')
baseline = {s: run('systemctl', 'is-active', s, check=False) for s in services}
service_before = run('systemctl', '--user', 'is-active', 'gnome-remote-desktop', check=False)
enabled_before = run('systemctl', '--user', 'is-enabled', 'gnome-remote-desktop', check=False)
assert service_before == 'inactive' and enabled_before == 'disabled'
private_write(backup / 'before.json', json.dumps({'services': baseline,
    'rdp_active': service_before, 'rdp_enabled': enabled_before}, indent=2))

loader_source = '''#!/usr/bin/python3
"""Load only RDP credentials into the unlocked, per-login session collection."""
import json
from pathlib import Path
import gi
gi.require_version('Secret', '1')
from gi.repository import GLib, Secret
credentials = json.loads((Path.home() / '.config/norco-rdp/credentials.json').read_text())
schema = Secret.Schema.new('org.gnome.RemoteDesktop.RdpCredentials', Secret.SchemaFlags.NONE,
                           {'credentials': Secret.SchemaAttributeType.STRING})
variant = GLib.Variant('a{sv}', {
    'username': GLib.Variant('s', credentials['username']),
    'password': GLib.Variant('s', credentials['password'])})
assert Secret.password_store_sync(schema, {}, Secret.COLLECTION_SESSION,
    'NORCO GNOME RDP credentials', variant.print_(True), None)
stored = Secret.password_lookup_sync(schema, {}, None)
assert stored
parsed = GLib.Variant.parse(GLib.VariantType.new('a{sv}'), stored, None, None).unpack()
assert parsed['username'] == credentials['username'] and parsed['password'] == credentials['password']
'''

try:
    private_write(credentials, json.dumps({'username': data['username'], 'password': data['password']}) + '\n')
    private_write(loader, loader_source, 0o700)
    private_write(dropin, '[Service]\nExecStartPre=/usr/bin/python3 ' + str(loader) + '\n')
    tls_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    run('openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-sha256', '-nodes',
        '-days', '825', '-keyout', str(key), '-out', str(cert), '-subj', '/CN=norco.local',
        '-addext', 'subjectAltName=DNS:norco.local,IP:10.10.24.172,IP:192.168.66.1,IP:192.168.30.66')
    key.chmod(0o600)
    cert.chmod(0o644)
    run('/usr/bin/python3', str(loader))
    run('grdctl', 'rdp', 'set-tls-cert', str(cert))
    run('grdctl', 'rdp', 'set-tls-key', str(key))
    run('grdctl', 'rdp', 'disable-view-only')
    run('grdctl', 'rdp', 'enable')
    run('systemctl', '--user', 'daemon-reload')
    run('systemctl', '--user', 'enable', '--now', 'gnome-remote-desktop.service')
    for attempt in range(30):
        try:
            with socket.create_connection(('127.0.0.1', 3389), timeout=1):
                break
        except OSError:
            time.sleep(0.3)
    else:
        raise RuntimeError('RDP listener did not start: ' + run('journalctl', '--user', '-u',
                           'gnome-remote-desktop', '-n', '35', '--no-pager', check=False))
    assert run('systemctl', '--user', 'is-active', 'gnome-remote-desktop') == 'active'
    assert run('systemctl', '--user', 'is-enabled', 'gnome-remote-desktop') == 'enabled'
    after = {s: run('systemctl', 'is-active', s, check=False) for s in services}
    assert after == baseline, after
    result = {'host': socket.gethostname(), 'server': data['server'], 'username': data['username'],
        'backup': str(backup), 'credentials_file': str(credentials), 'loader': str(loader),
        'dropin': str(dropin), 'certificate': str(cert),
        'fingerprint': run('openssl', 'x509', '-in', str(cert), '-noout', '-fingerprint', '-sha256'),
        'rdp_status': run('grdctl', 'status'), 'services': after,
        'listeners': run('ss', '-lnt', 'sport = :3389')}
    private_write(backup / 'after.json', json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)
except Exception:
    run('systemctl', '--user', 'disable', '--now', 'gnome-remote-desktop.service', check=False)
    run('dconf', 'reset', '-f', '/org/gnome/desktop/remote-desktop/', check=False)
    run('dconf', 'load', '/org/gnome/desktop/remote-desktop/', input=before + '\n', check=False)
    print('RDP provisioning failed; original disabled settings restored. Backup: ' + str(backup), file=sys.stderr)
    raise
