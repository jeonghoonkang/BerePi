#!/usr/bin/env bash
# Download the legacy DB CLIs and their Python modules without cloning Git.
set -euo pipefail
command -v python3 >/dev/null 2>&1 || { echo 'Python 3.10 이상이 필요합니다.' >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo 'curl이 필요합니다.' >&2; exit 1; }
python3 - "$@" <<'PY'
import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


def main():
    parser = argparse.ArgumentParser(description='curl로 BerePi 구형 DB CLI 3개와 공통 모듈을 새 디렉터리에 다운로드합니다.')
    parser.add_argument('--dest', type=Path, default=Path.cwd()/'llm-memory-tools', help='새 설치 경로 (기존 디렉터리는 덮어쓰지 않음)')
    parser.add_argument('--ref', default='master', help='브랜치, 태그 또는 40자리 커밋 SHA (기본 master)')
    args = parser.parse_args()
    if sys.version_info < (3, 10):
        raise ValueError('Python 3.10 이상이 필요합니다.')
    if not re.fullmatch(r'[A-Za-z0-9._/-]+', args.ref) or args.ref.startswith('/'):
        raise ValueError('올바른 브랜치·태그·커밋을 입력하세요.')
    curl = shutil.which('curl')
    if not curl:
        raise ValueError('curl 실행 파일을 찾을 수 없습니다.')
    destination = args.dest.expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError('설치 경로가 이미 있습니다. --dest로 새로운 디렉터리를 지정하세요.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    common = [curl, '--fail', '--show-error', '--silent', '--location', '--retry', '3',
              '--connect-timeout', '15', '--max-time', '120']
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.llm-tools-download-') as temporary:
        temporary = Path(temporary)
        revision = args.ref.lower()
        if not re.fullmatch(r'[0-9a-f]{40}', revision):
            response = temporary/'revision.json'
            subprocess.run([*common, '--output', str(response),
                'https://api.github.com/repos/jeonghoonkang/BerePi/commits/'+quote(args.ref, safe='')], check=True)
            revision = json.loads(response.read_text(encoding='utf-8'))['sha']
        if not re.fullmatch(r'[0-9a-f]{40}', revision):
            raise ValueError('GitHub 커밋 정보를 확인할 수 없습니다.')
        folder = temporary/'tools'
        folder.mkdir(mode=0o700)
        files = ['util/backup_legacy_db.py', 'util/restore_legacy_db.py', 'util/migrate_legacy_backup.py',
                 'reliable_layer/__init__.py', 'reliable_layer/config.py', 'reliable_layer/errors.py',
                 'reliable_layer/adapter.py', 'reliable_layer/orchestrator.py', 'reliable_layer/progress.py',
                 'reliable_layer/prompt.py', 'reliable_layer/memory.py', 'reliable_layer/memory_layout.py',
                 'reliable_layer/memory_startup.py', 'reliable_layer/memory_versions.py',
                 'reliable_layer/memory_backups.py', 'reliable_layer/legacy_backup_tools.py', 'README.md']
        base = 'https://raw.githubusercontent.com/jeonghoonkang/BerePi/'+revision+'/apps/deeplearning/LLM/llm_routing/'
        for name in files:
            target = folder/name
            target.parent.mkdir(parents=True, exist_ok=True)
            print('다운로드: '+name, flush=True)
            subprocess.run([*common, '--output', str(target), base+name], check=True)
            if not target.stat().st_size:
                raise ValueError('빈 파일을 받았습니다: '+name)
            if target.suffix == '.py':
                ast.parse(target.read_text(encoding='utf-8'), filename=name)
        (folder/'DOWNLOAD_INFO.json').write_text(json.dumps({
            'repository':'https://github.com/jeonghoonkang/BerePi', 'requested_ref':args.ref,
            'commit':revision, 'downloaded_at':datetime.now(timezone.utc).isoformat(), 'files':files
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        if destination.exists() or destination.is_symlink():
            raise ValueError('다운로드 중 설치 경로가 생성되었습니다. 다른 경로로 다시 실행하세요.')
        folder.rename(destination)
    print('다운로드 완료: '+str(destination))
    print('커밋: '+revision)
    print('실행 예: python3 "'+str(destination/'util/backup_legacy_db.py')+'" --help')
    print('DB 명령은 Linux/macOS에서 관련 서버를 종료한 뒤 실행하세요.')


try:
    main()
except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
    print('다운로드 실패: '+str(exc), file=sys.stderr)
    raise SystemExit(1)
PY
