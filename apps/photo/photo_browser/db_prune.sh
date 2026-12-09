#!/usr/bin/env bash
# Run from any directory. The Python CLI performs all validation and deletion.
set -euo pipefail
ORIGINAL_ARGS=("$@")

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
CLI="$SCRIPT_DIR/cli.py"
DB=${DB:-${PHOTO_BROWSER_DB:-"$SCRIPT_DIR/db"}}
PLAN=${PLAN:-/var/tmp/photo-db-prune.sqlite}
PYTHON=${PYTHON:-python3}
ACTION=run
LIMIT=1000
LIMIT_SET=0
PLAN_SECONDS=''
APPLY_SECONDS=''
UNDER=media
RESUME=0
STOPPED=0
STOP_TIMEOUT=120
PROGRESS_INTERVAL=5
LOG_FILES=5
LOG_MIB=1
LOG_PATH=''
PROGRESS_DISPLAY=auto
TELEGRAM_SEND=1
MEMORY_BUDGET=''
VERIFY_ARGS=()
RESTART_SERVER=auto
START_TIMEOUT=120

usage() {
    cat <<'HELP'
사용법: bash db_prune.sh [run|plan|status|apply|cycle] [옵션]
  run                 계획 생성(기존 계획이면 재사용), 결과 표시, 확인 후 삭제 (기본)
  plan                검사·계획만 생성, 삭제하지 않음
  status              기존 계획 결과만 표시, 서버 실행 중에도 사용 가능
  apply               기존 계획 결과 표시, 확인 후 미처리 후보 삭제
  cycle               남은 삭제 우선 처리, 없으면 시간 한도 plan 후 apply. 같은 계획으로 반복 가능
  --plan-seconds N    plan 시간 한도, 초 (cycle 기본 3600)
  --apply-seconds N   apply 시간 한도, 초 (cycle 기본 600)
  --restart-server   정리 종료 후 이전 명령으로 서버 재실행 (cycle 기본)
  --no-restart-server  정리 후 서버를 실행하지 않음
  --server-start-timeout N  재시작 후 서버 준비 확인 대기 초 (기본 120)
  --db PATH           운영 DB 경로 (기본: 스크립트 옆 db, DB 환경변수 지원)
  --plan PATH         SQLite 계획 경로 (기본: /var/tmp/photo-db-prune.sqlite)
  --max-files N       이번 검사/삭제 한도 (기본: 1000)
  --all               이번 검사/삭제 개수 제한 해제
  --under PATH        검사할 DB 상대 경로 (기본: media)
  --resume            기존 계획의 검사를 이어서 진행 (run/plan만, 삭제 시작 전)
  --server-stopped    내장 서버 확인·정상 종료 허용 질문 생략
  --server-stop-timeout N  서버 종료 대기 초 (기본: 120)
  --memory-budget-mib N    캐시 상한 MiB (기본: 자동 가용 메모리 계산)
  --progress-interval N    진행 로그 출력 간격, 초 (기본: 5)
  --progress-display MODE auto: 상단 고정 표시, pretty: 명시적 활성화, plain: 일반 출력
  --progress-log PATH      로그 경로 (기본: 계획 폴더/photo-db-prune-DB식별자.progress.log)
  --progress-log-files N   1: 현재 상태만 유지, 5: 순환 로그 최대 5개 (기본: 5)
  --progress-log-mib N     순환 로그 하나의 최대 MiB (기본: 1)
  --no-telegram-send  telegram-send 종료 알림 비활성화
  --reverify-all      삭제 시 저장된 검증 결과 대신 파일 내용을 다시 검증
  -h, --help          도움말
환경변수: DB, PHOTO_BROWSER_DB, PLAN, PYTHON (Python 실행 파일 경로 하나)
삭제 전에는 출력된 plan_id를 직접 입력해야 합니다. 실제 사진은 삭제하지 않습니다.
HELP
}

fail() { printf '오류: %s\n' "$*" >&2; exit 1; }
if [[ $# -gt 0 ]]; then
    case "$1" in run|plan|status|apply|cycle) ACTION=$1; shift ;; esac
fi
while [[ $# -gt 0 ]]; do
    case "$1" in
        --memory-budget-mib|--db|--plan|--max-files|--under|--server-stop-timeout|--progress-interval|--progress-display|--progress-log|--progress-log-files|--progress-log-mib|--plan-seconds|--apply-seconds|--server-start-timeout)
            [[ $# -ge 2 && -n "$2" ]] || fail "$1 값이 필요합니다."
            case "$1" in
                --memory-budget-mib) MEMORY_BUDGET=$2 ;;
                --db) DB=$2 ;; --plan) PLAN=$2 ;;
                --max-files) LIMIT=$2; LIMIT_SET=1 ;; --under) UNDER=$2 ;;
                --plan-seconds) PLAN_SECONDS=$2 ;; --apply-seconds) APPLY_SECONDS=$2 ;;
                --server-stop-timeout) STOP_TIMEOUT=$2 ;;
                --server-start-timeout) START_TIMEOUT=$2 ;;
                --progress-interval) PROGRESS_INTERVAL=$2 ;;
                --progress-display) PROGRESS_DISPLAY=$2 ;;
                --progress-log) LOG_PATH=$2 ;;
                --progress-log-files) LOG_FILES=$2 ;;
                --progress-log-mib) LOG_MIB=$2 ;;
            esac
            shift 2 ;;
        --no-telegram-send) TELEGRAM_SEND=0; shift ;;
        --all) LIMIT=all; LIMIT_SET=1; shift ;;
        --resume) RESUME=1; shift ;;
        --server-stopped) STOPPED=1; shift ;;
        --reverify-all) VERIFY_ARGS=(--reverify-all); shift ;;
        --restart-server) RESTART_SERVER=1; shift ;;
        --no-restart-server) RESTART_SERVER=0; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "알 수 없는 인자: $1 (--help 참고)" ;;
    esac
done
if [[ "$ACTION" == cycle ]]; then
    [[ -n "$PLAN_SECONDS" ]] || PLAN_SECONDS=3600
    [[ -n "$APPLY_SECONDS" ]] || APPLY_SECONDS=600
    (( LIMIT_SET )) || LIMIT=all
fi
for seconds in "$PLAN_SECONDS" "$APPLY_SECONDS"; do
    [[ -z "$seconds" ]] || { [[ "$seconds" =~ ^[1-9][0-9]{0,4}$ ]] && (( seconds <= 86400 )); } || fail '시간 한도는 1~86400초 정수입니다.'
done
if [[ "$LIMIT" != all ]]; then
    [[ "$LIMIT" =~ ^[1-9][0-9]{0,9}$ ]] || fail '--max-files는 1~1000000000 정수입니다.'
    (( LIMIT <= 1000000000 )) || fail '--max-files는 1000000000 이하여야 합니다.'
fi
[[ "$STOP_TIMEOUT" =~ ^[1-9][0-9]{0,4}$ ]] || fail '--server-stop-timeout은 1~86400 정수입니다.'
(( STOP_TIMEOUT <= 86400 )) || fail '--server-stop-timeout은 86400 이하여야 합니다.'
[[ "$START_TIMEOUT" =~ ^[1-9][0-9]{0,4}$ ]] && (( START_TIMEOUT <= 86400 )) || fail '--server-start-timeout은 1~86400초입니다.'
if (( RESUME )) && [[ "$ACTION" != run && "$ACTION" != plan ]]; then
    fail '--resume은 run 또는 plan에서만 사용할 수 있습니다.'
fi
command -v "$PYTHON" >/dev/null || fail 'Python을 찾지 못했습니다. PYTHON 환경변수를 지정하세요.'
if [[ "$ACTION" != status && ( "$RESTART_SERVER" == 1 || ( "$RESTART_SERVER" == auto && "$ACTION" == cycle ) ) ]]; then
    # One supervisor covers plan AND apply. The child disables this wrapper so
    # service never restarts between the two offline phases.
    exec "$PYTHON" "$SCRIPT_DIR/prune_service.py" --db "$DB" --timeout "$START_TIMEOUT" \
        --bash "$BASH" --script "$SCRIPT_DIR/db_prune.sh" -- "${ORIGINAL_ARGS[@]}"
fi
LIMIT_ARGS=()
PLAN_TIME_ARGS=()
APPLY_TIME_ARGS=()
[[ -z "$PLAN_SECONDS" ]] || PLAN_TIME_ARGS=(--max-seconds "$PLAN_SECONDS")
[[ -z "$APPLY_SECONDS" ]] || APPLY_TIME_ARGS=(--max-seconds "$APPLY_SECONDS")
PROGRESS_ARGS=(--progress-interval "$PROGRESS_INTERVAL" --progress-display "$PROGRESS_DISPLAY" --progress-log-files "$LOG_FILES" --progress-log-mib "$LOG_MIB")
(( TELEGRAM_SEND )) || PROGRESS_ARGS+=(--no-telegram-send)
[[ -z "$MEMORY_BUDGET" ]] || PROGRESS_ARGS+=(--memory-budget-mib "$MEMORY_BUDGET")
[[ -z "$LOG_PATH" ]] || PROGRESS_ARGS+=(--progress-log "$LOG_PATH")
[[ "$LIMIT" == all ]] || LIMIT_ARGS=(--max-files "$LIMIT")
trap 'printf "\n중단했습니다. 같은 계획의 status로 진행 상황을 확인하세요.\n" >&2; exit 130' INT

# Partial plans/applies deliberately return 2; errors/interrupts must stop the flow.
CLI_STATUS=0
run_cli() {
    local rc=0
    "$PYTHON" "$CLI" "$@" || rc=$?
    if [[ $rc -ne 0 && $rc -ne 2 ]]; then exit "$rc"; fi
    CLI_STATUS=$rc
}
show_status() { run_cli db-prune-status --plan "$PLAN"; }
if [[ "$ACTION" == status ]]; then
    show_status
    exit "$CLI_STATUS"
fi

printf 'DB: %s\n계획: %s\n실행: %s · 이번 개수 한도: %s\n' "$DB" "$PLAN" "$ACTION" "$LIMIT"
if (( ! STOPPED )); then
    printf '대상 DB의 내장 서버를 확인하고 작업 중지·저장 후 정상 종료합니다. 허용하면 yes를 입력하세요. 다른 CLI 작업은 직접 종료하세요.\n'
    answer=''
    if ! read -r -p '서버 자동 종료 허용: ' answer || [[ "$answer" != yes ]]; then
        printf '취소했습니다. 변경하지 않았습니다.\n'; exit 0
    fi
fi

if [[ "$ACTION" == cycle ]]; then
    pending=0
    RESUME_ARGS=()
    if [[ -e "$PLAN" ]]; then
        status_json=$(show_status)
        pending=$(printf '%s\n' "$status_json" | "$PYTHON" -c 'import json,sys; c=json.load(sys.stdin)["counts"]; print(sum(c.get(k,{}).get("files",0) for k in ("pending","deleting")))')
        RESUME_ARGS=(--resume --continue-plan)
    fi
    if [[ "$pending" == 0 ]]; then
        printf '시간 분할 plan: 최대 %s초. 처리한 항목은 같은 계획에 저장합니다.\n' "$PLAN_SECONDS"
        run_cli --db "$DB" db-prune-plan --plan "$PLAN" --server-stopped --server-stop-timeout "$STOP_TIMEOUT" \
            --under "$UNDER" ${LIMIT_ARGS[@]+"${LIMIT_ARGS[@]}"} ${RESUME_ARGS[@]+"${RESUME_ARGS[@]}"} \
            "${PLAN_TIME_ARGS[@]}" "${PROGRESS_ARGS[@]}"
    else
        printf '미처리 후보 %s개가 있어 새 plan을 생략하고 apply부터 이어갑니다.\n' "$pending"
    fi
elif [[ "$ACTION" == plan || "$ACTION" == run ]]; then
    if [[ "$ACTION" == run && -e "$PLAN" && $RESUME -eq 0 ]]; then
        printf '기존 계획을 재사용합니다. 검사 추가는 --resume, 새 범위 검사는 새 --plan 경로를 사용하세요.\n'
    else
        RESUME_ARGS=()
        (( ! RESUME )) || RESUME_ARGS=(--resume)
        run_cli --db "$DB" db-prune-plan --plan "$PLAN" --server-stopped --server-stop-timeout "$STOP_TIMEOUT" \
            --under "$UNDER" ${LIMIT_ARGS[@]+"${LIMIT_ARGS[@]}"} ${RESUME_ARGS[@]+"${RESUME_ARGS[@]}"} "${PROGRESS_ARGS[@]}" ${PLAN_TIME_ARGS[@]+"${PLAN_TIME_ARGS[@]}"}
        if [[ "$ACTION" == plan ]]; then exit "$CLI_STATUS"; fi
    fi
fi

status_json=$(show_status)
printf '%s\n' "$status_json"
# Parse JSON as data; never execute the suggested shell command in a report.
plan_id=$(printf '%s\n' "$status_json" | "$PYTHON" -c '
import json, sys
from pathlib import Path
data = json.load(sys.stdin)
if Path(data["db"]).resolve() != Path(sys.argv[1]).expanduser().resolve():
    sys.exit("오류: 계획의 DB와 지정한 DB가 다릅니다. --db 경로를 확인하세요.")
print(data["plan_id"])
' "$DB")
pending=$(printf '%s\n' "$status_json" | "$PYTHON" -c '
import json, sys
c = json.load(sys.stdin)["counts"]
print(sum(c.get(k, {}).get("files", 0) for k in ("pending", "deleting")))
')
if [[ "$pending" == 0 ]]; then
    printf '이 계획에 미처리 삭제 후보가 없습니다. 시간 분할 작업은 같은 cycle 명령으로 계속할 수 있습니다.\n'
    exit 0
fi
printf '\n미처리 후보: %s개 (이번 처리 한도: %s). 위 counts와 보존 사유를 확인하세요.\n' "$pending" "$LIMIT"
printf '검증된 과거 JSON을 영구 삭제합니다. 원본·managed 사진과 현재 DB 청크는 유지합니다.\n'
printf '삭제하려면 계획 ID를 그대로 입력하세요: %s\n' "$plan_id"
answer=''
if ! read -r -p '삭제 확인 plan_id (Enter: 취소): ' answer || [[ "$answer" != "$plan_id" ]]; then
    printf '삭제를 취소했습니다. 검사 계획은 보존됩니다.\n'; exit 0
fi
run_cli --db "$DB" db-prune-apply --plan "$PLAN" --server-stopped --server-stop-timeout "$STOP_TIMEOUT" \
    --confirm "$plan_id" ${LIMIT_ARGS[@]+"${LIMIT_ARGS[@]}"} "${PROGRESS_ARGS[@]}" ${VERIFY_ARGS[@]+"${VERIFY_ARGS[@]}"} ${APPLY_TIME_ARGS[@]+"${APPLY_TIME_ARGS[@]}"}
apply_status=$CLI_STATUS
show_status
printf '현재 계획의 미처리 후보는 같은 명령 또는 apply로 이어서 처리할 수 있습니다.\n'
printf '미처리 후보를 모두 처리한 뒤 cycle을 재실행하면 같은 계획에 남은 범위의 검사를 추가합니다.\n'
exit "$apply_status"
