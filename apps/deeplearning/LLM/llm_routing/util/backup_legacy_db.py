#!/usr/bin/env python3
"""Back up flat legacy SQLite shards/assets without changing their schema."""
import argparse
from contextlib import redirect_stdout
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from reliable_layer.legacy_backup_tools import backup_legacy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True,help='Original old SQLite path, e.g. explicit_memory.sqlite3')
    parser.add_argument('--output',type=Path,required=True,help='New output ZIP path; existing files are never overwritten')
    parser.add_argument('--server-stopped',action='store_true',required=True,help='Confirm old/new routers using these files are stopped')
    args = parser.parse_args()
    try:
        with redirect_stdout(sys.stderr):
            result = backup_legacy(args.source,args.output)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    except Exception as exc:
        print(f'구형 DB 백업 실패: {exc}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
