"""Test the reviewed installer in a fake filesystem with fake services and HTTP."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import urllib.parse
import urllib.request
from unittest.mock import patch

folder=Path(__file__).resolve().parent
template=(folder/'install_candidate.py').read_text()
names=['config/web_motion.json','car_base/point_goal.py','car_base/web_server.py','car_base/api_contract.py',
       'web/app.js','web/index.html','web/console.js','web/style.css','docs/api_v1.md','docs/openapi_v1.json']
sha=lambda b:hashlib.sha256(b).hexdigest()

def case(fail):
    with tempfile.TemporaryDirectory(prefix='teleop_deploy_test_') as tmp:
        root=Path(tmp)/'production';stage=Path(tmp)/'candidate';app=stage/'app'
        (root/'config').mkdir(parents=True);stage.mkdir(parents=True)
        (root/'config/web_network.json').write_text(json.dumps({'hotspot_address':'one','wired_address':'two'}))
        (stage/'acceptance.json').write_text(json.dumps({'total':44,'production_modified':False,'real_hardware_used':False}))
        old={};new={}
        for name in names:
            a=('old:'+name).encode();b=('new:'+name).encode()
            for parent,data in [(root,a),(app,b)]:
                path=parent/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            old[name]=sha(a);new[name]=sha(b)
        manifest={'candidate':str(stage),'expected':old,'files':new}
        operations=[]
        class Client:
            def __init__(self,path):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def call(self,op):return {'state':'DISABLED','owner':None,'feedback_age_s':.01,
                                       'physical_target_rpm':[0,0],'physical_feedback_rpm':[0,0],'process_id':7}
        class Response:
            status=200
            def __init__(self,path):self.path=path
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return self.path.read_bytes()
        class Opener:
            def open(self,url,timeout):
                if fail:raise OSError('simulated HTTP failure')
                name=urllib.parse.urlsplit(url).path.lstrip('/') or 'index.html'
                return Response(root/'web'/name)
        def output(args,**kwargs):return '[]' if args[:2]==['ip','-j'] else '7\n'
        def run(args,**kwargs):operations.append(args);return subprocess.CompletedProcess(args,0,'','')
        ipc=types.ModuleType('car_base.ipc');ipc.Client=Client
        package=types.ModuleType('car_base');package.__path__=[]
        source=template.replace('__MANIFEST__',repr(manifest)).replace("Path('/home/norco/car_controller')",'Path('+repr(str(root))+')')
        out=io.StringIO()
        with patch.dict(sys.modules,{'car_base':package,'car_base.ipc':ipc}),\
             patch.object(subprocess,'check_output',side_effect=output),\
             patch.object(subprocess,'run',side_effect=run),\
             patch.object(urllib.request,'build_opener',return_value=Opener()),\
             patch.object(os,'chown'),redirect_stdout(out):
            try:exec(compile(source,'installer_under_test','exec'),{})
            except OSError:assert fail
            else:assert not fail
        expected=old if fail else new
        for name in names:assert sha((root/name).read_bytes())==expected[name],name
        assert all('car-web-controller.service' in op for op in operations),operations
        backup=list((root/'logs/source_backups').iterdir());assert len(backup)==1
        assert (backup[0]/('failure.txt' if fail else 'acceptance.json')).exists()
        if not fail:assert json.loads(out.getvalue())['services_restarted']==['car-web-controller.service']

case(False);case(True)
print(json.dumps({'success_case':'passed','http_failure_rollback':'passed','real_robot_contacted':False}))
