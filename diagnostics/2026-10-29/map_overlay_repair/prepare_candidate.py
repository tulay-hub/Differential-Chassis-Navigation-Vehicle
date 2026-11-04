"""Create the review bundle locally; never installs or restarts services."""
import difflib
import hashlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import sys
import tarfile

FOLDER=Path(__file__).resolve().parent
ROOT=FOLDER.parents[2]
sys.path.insert(0,str(ROOT))
from car_base.api_contract import openapi_document

def sha(data):return hashlib.sha256(data).hexdigest()

def main():
    files=json.loads((FOLDER/'project_files.json').read_text())
    before=json.loads((FOLDER/'before_manifest.json').read_text())
    nav=(FOLDER/'candidate/navigation.yaml').read_bytes()
    manifest={'project_files':{f:sha((ROOT/f).read_bytes()) for f in files},
        'baseline':{f:before.get(f) for f in files},
        'navigation':{'source_sha256':json.loads((FOLDER/'navigation_config_before.json').read_text())['sha256'],'candidate_sha256':sha(nav)},
        'raw_encoder_boot':{'unit':'car-raw-encoder-odom.service','wanted_by':'multi-user.target',
            'unit_sha256':json.loads((FOLDER/'raw_encoder_unit_before.json').read_text())['sha256'],
            'start_if_inactive_without_publishers':True},
        'motion_commands_sent':False,'requires_explicit_deployment_confirmation':True}
    (FOLDER/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    with tarfile.open(FOLDER/'candidate.tar.gz','w:gz') as archive:
        values={'manifest.json':(FOLDER/'manifest.json').read_bytes(),'external/navigation.yaml':nav,
                **{'project/'+f:(ROOT/f).read_bytes() for f in files}}
        for name,data in values.items():
            info=tarfile.TarInfo(name);info.size=len(data);info.mode=0o644
            archive.addfile(info,io.BytesIO(data))
    diff=[]
    for name in files:
        path=FOLDER/'before'/name
        diff.extend(difflib.unified_diff(path.read_text().splitlines(True) if path.exists() else [],
                    (ROOT/name).read_text().splitlines(True),fromfile='before/'+name,tofile='candidate/'+name))
    (FOLDER/'candidate.diff').write_text(''.join(diff))
    assert json.loads((ROOT/'docs/openapi_v1.json').read_text())==openapi_document()
    class IDs(HTMLParser):
        def __init__(self):super().__init__();self.ids=[]
        def handle_starttag(self,tag,attrs):self.ids.extend(v for k,v in attrs if k=='id')
    parser=IDs();parser.feed((ROOT/'web/index.html').read_text())
    assert len(parser.ids)==len(set(parser.ids))
    result={'project_files':len(files),'external_files':1,'raw_encoder_boot_link_changes':1,'bundle_sha256':sha((FOLDER/'candidate.tar.gz').read_bytes()),
            'unique_html_ids':len(parser.ids),'openapi_matches_source':True,'installed':False}
    (FOLDER/'package_result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
