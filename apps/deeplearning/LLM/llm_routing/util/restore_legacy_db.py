#!/usr/bin/env python3
"""Restore a legacy ZIP to the original flat schema in a dedicated data directory."""
import argparse
from contextlib import redirect_stdout
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from reliable_layer.legacy_backup_tools import restore_legacy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup',type=Path,required=True,help='Legacy backup ZIP, including old migration ZIP downloads')
    parser.add_argument('--source',type=Path,required=True,help='Target old SQLite path inside a dedicated data-only directory')
    parser.add_argument('--server-stopped',action='store_true',required=True,help='Confirm all writers to this data are stopped')
    parser.add_argument('--yes',action='store_true',required=True,help='Confirm replacing the target legacy store after automatic backup')
    args = parser.parse_args()
    try:
        with redirect_stdout(sys.stderr):
            result = restore_legacy(args.backup,args.source)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    except Exception as exc:
        print(f'구형 규격 복원 실패: {exc}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
