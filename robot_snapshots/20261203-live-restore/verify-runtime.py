"""Read-only archive verification before extracting onto a recovery disk."""
import argparse
import hashlib
from collections import Counter
import io
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import sqlite3
import subprocess
import tarfile

def verify(archive, output):
    digest=hashlib.file_digest(archive.open('rb'),'sha256').hexdigest()
    entries={}
    external=set()
    findings=[]
    databases={}
    sensitive=re.compile(
        rb'-----BEGIN (?:OPENSSH |RSA |EC |ENCRYPTED )?PRIVATE KEY-----'
        rb'|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}'
        rb'|(?:^|\n)\s*(?:psk|private-key-password)\s*=\s*\S+', re.M)
    process=subprocess.Popen(['zstd','-dc','--',str(archive)],stdout=subprocess.PIPE)
    try:
        with tarfile.open(fileobj=process.stdout,mode='r|') as tar:
            for record in tar:
                path=PurePosixPath(record.name)
                if path.is_absolute() or '..' in path.parts:
                    raise ValueError(f'Unsafe archive path: {path}')
                if not (record.isfile() or record.isdir() or record.issym() or record.islnk()):
                    raise ValueError(f'Unexpected archive entry: {path}')
                entries[str(path)]=(record.size,record.linkname)
                if path.name in ('web_auth.json','id_ed25519','id_rsa') or path.suffix=='.nmconnection':
                    findings.append(str(path))
                if not record.isfile():continue
                if str(path).startswith('sqlite/') or record.size<=2_000_000:
                    data=tar.extractfile(record).read()
                    if b'\x00' not in data[:4096] and sensitive.search(data):findings.append(str(path))
                    if str(path).startswith('sqlite/') and path.suffix=='.sqlite3':
                        with sqlite3.connect(':memory:') as db:
                            db.deserialize(data)
                            assert db.execute('pragma integrity_check').fetchall()==[('ok',)]
                            tables=[r[0] for r in db.execute("select name from sqlite_master where type='table'")]
                            databases[str(path)]={name:db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                                                  for name in ('maps','versions','waypoints','tasks','jobs','job_events') if name in tables}
    finally:
        process.stdout.close()
        if process.wait()!=0:raise ValueError('Archive failed decompression')
    required=[
        'home/norco/car_controller/web/index.html','home/norco/car_controller/config/base_controller.json',
        'home/norco/algorithm_ws/install/setup.bash','home/norco/algorithm_ws/scripts/platform/component.sh',
        'home/norco/algorithm_ws/data/maps','home/norco/h7_mapping_ws/maps',
        'opt/ros/humble/setup.bash','etc/systemd/system/car-web-controller.service',
        'etc/systemd/system/h7-platform.service','inventory/dpkg-packages.tsv',
        'sqlite/map_workspace/workspace.sqlite3','sqlite/h7_gateway/jobs.sqlite3']
    assert all(path in entries for path in required),[path for path in required if path not in entries]
    for name,(_,link) in entries.items():
        if not link or not name.startswith('home/norco/algorithm_ws/install/'):continue
        normalized=posixpath.normpath(link if link.startswith('/') else '/'+posixpath.dirname(name)+'/'+link)
        if normalized.lstrip('/') not in entries:external.add(normalized)
    result={'archive':archive.name,'sha256':digest,'bytes':archive.stat().st_size,'entries':len(entries),
            'database_counts':databases,'external_install_links':sorted(external),'credential_pattern_hits':sorted(set(findings))}
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({**result,'external_install_links':len(external)},ensure_ascii=False,indent=2))
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    verify(args.archive,args.output)
