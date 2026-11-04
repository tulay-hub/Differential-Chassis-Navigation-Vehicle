from pathlib import Path
import subprocess,urllib.request,tarfile,hashlib,json,time
root=Path('/home/norco/algorithm_ws');repos={}
for name,tag,commit,url in [('navigation2','1.1.20','a097086719c88f781aa59788eca29ac6ca5e56db','https://github.com/ros-navigation/navigation2.git'),('slam_toolbox','2.6.10','8293d21fe5c816d0405e0cc1f3eb46c70659c267','https://github.com/SteveMacenski/slam_toolbox.git')]:
 dest=root/'src'/name
 dest.mkdir(exist_ok=True);run=lambda a:subprocess.run(a,cwd=dest,check=True,timeout=180)
 run(['git','init'])
 remotes=subprocess.check_output(['git','remote'],cwd=dest,text=True).split()
 if 'origin' not in remotes:run(['git','remote','add','origin',url])
 run(['git','config','core.autocrlf','false'])
 print('Fetching commit metadata',name,flush=True)
 run(['git','-c','http.version=HTTP/1.1','fetch','--depth','1','--filter=blob:none','origin',commit])
 endpoint='https://codeload.github.com/'+url.split('github.com/')[1].removesuffix('.git')+'/tar.gz/'+commit
 archive=root/'artifacts'/(name+'-'+tag+'.tar.gz')
 print('Downloading official source archive',name,flush=True)
 with urllib.request.urlopen(endpoint,timeout=90) as response,archive.open('wb') as stream:
  while True:
   block=response.read(1024*256)
   if not block:break
   stream.write(block)
 with tarfile.open(archive,'r:gz') as tar:
  for member in tar.getmembers():
   parts=Path(member.name).parts
   if len(parts)<=1:continue
   member.name=str(Path(*parts[1:]));target=(dest/member.name).resolve()
   if not target.is_relative_to(dest.resolve()):raise SystemExit('Unsafe archive member')
   tar.extract(member,dest)
 run(['git','read-tree','--reset','FETCH_HEAD']);run(['git','add','--all'])
 tree=subprocess.check_output(['git','write-tree'],cwd=dest,text=True).strip()
 expected=subprocess.check_output(['git','rev-parse','FETCH_HEAD^{tree}'],cwd=dest,text=True).strip()
 if tree!=expected:raise SystemExit('Archive tree mismatch '+name+' '+tree+' != '+expected)
 run(['git','update-ref','refs/heads/codex/h7-humble-baseline',commit]);run(['git','symbolic-ref','HEAD','refs/heads/codex/h7-humble-baseline'])
 status=subprocess.check_output(['git','status','--porcelain'],cwd=dest,text=True)
 if status.strip():raise SystemExit('Working tree is not pristine: '+name)
 repos[name]={'url':url,'tag':tag,'commit':commit,'tree':tree,'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'working_tree_clean':True}
 print('Verified source tree',name,tree,flush=True)
 (root/'sources.lock.json').write_text(json.dumps(repos,indent=2))
(root/'logs/fetch_sources.complete').touch();print('SOURCE_FETCH_COMPLETE',flush=True)
