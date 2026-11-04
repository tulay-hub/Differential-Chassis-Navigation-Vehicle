"""Exercise the actual installer against an isolated fake filesystem and HTTP server."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import urllib.parse
import urllib.request
from unittest.mock import patch

folder = Path(__file__).resolve().parent
source = (folder / 'install_candidate.py').read_text()
names = ['web/app.js', 'web/console.js', 'web/navigation.js', 'web/map_manager.js', 'web/index.html']
sha = lambda data: hashlib.sha256(data).hexdigest()

def run_case(should_fail):
    with tempfile.TemporaryDirectory(prefix='overlay_deploy_test_') as tmp:
        base = Path(tmp)
        root, stage = base / 'production', base / 'candidate'
        (root / 'config').mkdir(parents=True)
        (root / 'config/web_network.json').write_text(json.dumps({'hotspot_address': 'one', 'wired_address': 'two'}))
        old, new = {}, {}
        for name in names:
            a, b = ('old:' + name).encode(), ('new:' + name).encode()
            for parent, data in [(root, a), (stage, b)]:
                path = parent / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            old[name], new[name] = sha(a), sha(b)
        manifest = {'candidate': str(stage), 'expected': old, 'files': new}

        class Client:
            def __init__(self, path): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def call(self, name):
                return {'state': 'DISABLED', 'owner': None, 'physical_target_rpm': [0, 0],
                        'physical_feedback_rpm': [0, 0], 'process_id': 7}

        class Response:
            status = 200
            def __init__(self, path): self.path = path
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return self.path.read_bytes()

        class Opener:
            def open(self, url, timeout):
                if should_fail:
                    raise OSError('simulated HTTP failure')
                path = urllib.parse.urlsplit(url).path.lstrip('/') or 'index.html'
                return Response(root / 'web' / path)

        def command(args, **kwargs):
            return '[]' if args[:2] == ['ip', '-j'] else '7\n'

        ipc = types.ModuleType('car_base.ipc')
        ipc.Client = Client
        package = types.ModuleType('car_base')
        package.__path__ = []
        script = source.replace('__MANIFEST__', repr(manifest)).replace("Path('/home/norco/car_controller')", 'Path(' + repr(str(root)) + ')')
        output = io.StringIO()
        with patch.dict(sys.modules, {'car_base': package, 'car_base.ipc': ipc}), \
             patch.object(subprocess, 'check_output', side_effect=command), \
             patch.object(urllib.request, 'build_opener', return_value=Opener()), \
             redirect_stdout(output):
            try:
                exec(compile(script, 'installer_under_test', 'exec'), {})
            except OSError:
                assert should_fail
            else:
                assert not should_fail
        expected = old if should_fail else new
        for name in names:
            assert sha((root / name).read_bytes()) == expected[name], name
        backups = list((root / 'logs/source_backups').iterdir())
        assert len(backups) == 1
        assert (backups[0] / ('failure.txt' if should_fail else 'acceptance.json')).exists()
        if not should_fail:
            result = json.loads(output.getvalue())
            assert result['status'] == 'deployed' and result['services_restarted'] == []

run_case(False)
run_case(True)
print(json.dumps({'success_case': 'passed', 'http_failure_rollback': 'passed', 'real_robot_contacted': False}))
