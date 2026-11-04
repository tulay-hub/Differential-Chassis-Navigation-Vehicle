"""Stage in /tmp and execute read-only preflight, deliberately without --apply."""
import json
from pathlib import Path
import shlex
import subprocess

FOLDER=Path(__file__).resolve().parent

def main():
    result=json.loads((FOLDER/'package_result.json').read_text())
    stage='/tmp/h7_map_overlay_candidate_'+result['bundle_sha256'][:12]
    common=['-i','/home/tulay/.ssh/id_ed25519_car_norco','-o','HostKeyAlias=192.168.66.1',
            '-o','IdentitiesOnly=yes','-o','BatchMode=yes','-o','ConnectTimeout=6']
    ssh=['ssh','-S','none',*common,'norco@norco.local']
    subprocess.run([*ssh,'mkdir -m 700 -p '+shlex.quote(stage)],check=True)
    subprocess.run(['scp',*common,str(FOLDER/'candidate.tar.gz'),str(FOLDER/'deploy_candidate.py'),
                    'norco@norco.local:'+stage+'/'],check=True)
    command='python3 -B '+shlex.quote(stage+'/deploy_candidate.py')+' --bundle '+shlex.quote(stage+'/candidate.tar.gz')+' --sha256 '+result['bundle_sha256']
    run=subprocess.run([*ssh,command],capture_output=True,text=True,timeout=100)
    (FOLDER/'deployment_precheck.log').write_text(run.stdout+run.stderr)
    (FOLDER/'deployment_stage.json').write_text(json.dumps({'remote_stage':stage,'bundle_sha256':result['bundle_sha256'],
        'precheck_exit_code':run.returncode,'applied':False},indent=2)+'\n')
    print('precheck_exit_code',run.returncode)
    print(run.stdout[-6500:]);print(run.stderr[-2000:])
    if run.returncode:raise SystemExit(run.returncode)

if __name__=='__main__':main()
