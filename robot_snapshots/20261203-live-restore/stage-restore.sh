#!/usr/bin/env bash
# By default, validate and show the recovery plan; do not write to a host root.
set -euo pipefail
bundle=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
archive="$bundle/h7-deployed-runtime.tar.zst"
cd -- "$bundle"
sha256sum -c SHA256SUMS
if [[ $# == 0 ]]; then
    printf '%s\n' 'Verified archive. To extract into a new staging directory:'
    printf '%s\n' '  bash stage-restore.sh --extract-to /absolute/path/to/new-dir'
    printf '%s\n' 'See RESTORE.md for database placement, service and hardware checks.'
    exit 0
fi
[[ $# == 2 && "$1" == --extract-to && "$2" == /* && "$2" != / ]] || exit 2
dest="$2"
# mkdir must create the last path exclusively, to avoid overwriting any files.
mkdir -m 700 -- "$dest"
tar --zstd -xpf "$archive" --no-same-owner -C "$dest"
python3 - "$dest" <<'PY'
from pathlib import Path
import sqlite3,sys
from contextlib import closing
root=Path(sys.argv[1])
checks=('home/norco/car_controller/web/index.html','home/norco/algorithm_ws/install/setup.bash',
        'opt/ros/humble/setup.bash','etc/systemd/system/h7-platform.service')
assert all((root/path).is_file() for path in checks)
for source in (root/'sqlite').glob('*/*.sqlite3'):
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db:
        assert db.execute('pragma integrity_check').fetchall()==[('ok',)],source
        print('SQLite OK',source.relative_to(root))
PY
printf 'Staged at %s. Follow RESTORE.md before installing services.\n' "$dest"
