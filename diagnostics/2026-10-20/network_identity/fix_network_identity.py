#!/usr/bin/env python3
"""Run as root on the NORCO host; pin the two specified NICs with rollback."""
import datetime
import json
import pathlib
import shutil
import subprocess


def run(*args, check=True):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=25)
    if check and result.returncode:
        raise RuntimeError(f'{args!r}: {result.stdout}')
    return result.stdout.strip()


def interfaces():
    return {p.joinpath('address').read_text().strip(): p.name
            for p in pathlib.Path('/sys/class/net').iterdir()}


usb_mac = '00:e0:4c:68:08:77'
pci_mac = '10:0c:29:01:b1:35'
usb_uuid = '74a517eb-20fe-3893-81fb-3359e0d887bd'
pci_uuid = 'a412d18d-4592-3655-b6e3-c0baeef308b6'
assert run('hostname') == 'norco'
initial = interfaces()
assert initial[usb_mac] == 'eth2' and initial[pci_mac] == 'eth1', initial
assert 'dev eth0' in run('ip', 'route', 'get', '192.168.30.11')
assert '192.168.30.66/24' in run('ip', '-4', 'address', 'show', 'eth0')
services = ('car-base-controller.service', 'car-base-ros2.service',
            'car-robot-description.service', 'car-web-controller.service')
service_before = {s: run('systemctl', 'is-active', s, check=False) for s in services}
paths = [pathlib.Path('/etc/udev/rules.d/70-persistent-net.rules'),
         pathlib.Path('/etc/NetworkManager/system-connections/Wired connection 2.nmconnection'),
         pathlib.Path('/etc/NetworkManager/system-connections/Wired connection 3.nmconnection')]
stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
backup = pathlib.Path('/var/backups/norco-network') / stamp
backup.mkdir(parents=True, mode=0o700)
backup.chmod(0o700)
for path in paths:
    shutil.copy2(path, backup / path.name)
(backup / 'before.json').write_text(json.dumps({
    'interfaces': initial,
    'addresses': json.loads(run('ip', '-j', 'address')),
    'routes': json.loads(run('ip', '-j', 'route')),
    'services': service_before,
}, indent=2))
print(f'BACKUP={backup}', flush=True)


def rename_by_mac(targets):
    for mac in (usb_mac, pci_mac):
        name = interfaces()[mac]
        run('nmcli', 'device', 'set', name, 'managed', 'no')
        run('ip', 'link', 'set', 'dev', name, 'down')
    for mac, temp in ((usb_mac, 'carfixusb0'), (pci_mac, 'carfixpci0')):
        name = interfaces()[mac]
        if name != temp:
            run('ip', 'link', 'set', 'dev', name, 'name', temp)
    for mac, target in targets.items():
        run('ip', 'link', 'set', 'dev', interfaces()[mac], 'name', target)


def activate(mac, uuid):
    name = interfaces()[mac]
    run('nmcli', 'device', 'set', name, 'managed', 'yes')
    print(run('nmcli', '--wait', '15', 'connection', 'up', 'uuid', uuid,
              'ifname', name), flush=True)


try:
    text = paths[0].read_text()
    for old in ('eth1', 'eth2'):
        line = f'SUBSYSTEM=="net", ACTION=="add", DRIVERS=="?*", KERNEL=="{old}", NAME="{old}"'
        assert text.count(line) == 1, f'Unexpected existing rule for {old}'
        text = text.replace(line + '\n', '')
    text = ('# NORCO: bind USB and PCIe NIC names to hardware MAC addresses.\n'
            f'SUBSYSTEM=="net", ACTION=="add", ATTR{{address}}=="{usb_mac}", NAME:="eth1"\n'
            f'SUBSYSTEM=="net", ACTION=="add", ATTR{{address}}=="{pci_mac}", NAME:="eth2"\n'
            + text)
    paths[0].write_text(text)
    paths[0].chmod(0o644)
    run('udevadm', 'control', '--reload-rules')
    for mac in (usb_mac, pci_mac):
        run('nmcli', 'device', 'set', interfaces()[mac], 'managed', 'no')
    for uuid, name, mac in ((usb_uuid, 'eth1', usb_mac), (pci_uuid, 'eth2', pci_mac)):
        run('nmcli', 'connection', 'modify', 'uuid', uuid,
            'connection.interface-name', name,
            '802-3-ethernet.mac-address', mac)
    rename_by_mac({usb_mac: 'eth1', pci_mac: 'eth2'})
    activate(usb_mac, usb_uuid)
    activate(pci_mac, pci_uuid)
    assert interfaces()[usb_mac] == 'eth1'
    assert interfaces()[pci_mac] == 'eth2'
    assert '192.168.20.55/24' in run('ip', '-4', 'address', 'show', 'eth1')
    assert '192.168.1.50/24' in run('ip', '-4', 'address', 'show', 'eth2')
    assert '192.168.30.66/24' in run('ip', '-4', 'address', 'show', 'eth0')
    assert 'dev p2p0' in run('ip', '-4', 'route', 'show', 'default')
    service_after = {s: run('systemctl', 'is-active', s, check=False) for s in services}
    assert service_after == service_before, service_after
    result = {'backup': str(backup), 'interfaces': interfaces(),
              'addresses': json.loads(run('ip', '-j', 'address')),
              'routes': json.loads(run('ip', '-j', 'route')),
              'services': service_after}
    (backup / 'after.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2), flush=True)
    print('SUCCESS: USB=eth1/192.168.20.55; PCIe=eth2/192.168.1.50', flush=True)
except Exception:
    print('FAILED: restoring original names and profiles', flush=True)
    for mac in (usb_mac, pci_mac):
        run('nmcli', 'device', 'set', interfaces()[mac], 'managed', 'no', check=False)
    for path in paths:
        shutil.copy2(backup / path.name, path)
    run('udevadm', 'control', '--reload-rules')
    run('nmcli', 'connection', 'reload')
    rename_by_mac({usb_mac: initial[usb_mac], pci_mac: initial[pci_mac]})
    activate(pci_mac, usb_uuid)
    activate(usb_mac, pci_uuid)
    raise
