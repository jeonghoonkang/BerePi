"""Human-readable prune completion summary and bounded telegram-send delivery."""
import subprocess
import sys


STATUS_LABELS = {'ready': '검사 완료 · 삭제 대기', 'completed': '삭제 완료',
                 'counted': '개수 집계 완료', 'partial': '부분 검사 완료',
                 'partial_refresh': '부분 갱신 완료 · 재개 필요', 'partial_apply': '부분 삭제 완료', 'failed': '실패', 'interrupted': '중단'}


def completion_text(activity, values):
    result = values.get('result') or {}
    state = result.get('completion') or {}
    reason = values['reason']
    status = result.get('status', state.get('status', reason))
    if reason in {'error', 'ctrl_c', 'sigterm'}:
        status = 'failed' if reason == 'error' else 'interrupted'
    summary = state.get('result_summary') or result
    slice_info = summary.get('last_apply_slice' if activity['name'] == 'db-prune-apply' else 'last_plan_slice') or {}
    hours, remainder = divmod(round(values['duration_seconds']), 3600)
    minutes, seconds = divmod(remainder, 60)
    days, day_hours = divmod(hours, 24)
    day_duration = f'{days}일 {day_hours}시간 {minutes}분 {seconds}초 · ' if days else ''
    lines = [f"DB prune 종료 요약 · {activity['name']}",
             f"상태: {STATUS_LABELS.get(status, status)} ({status}) · 종료 코드 {values['code']}",
             f"시작: {state.get('started_at', '기록 없음')}",
             f"종료: {state.get('finished_at', '기록 없음')}",
             f"소요 시간: {hours}시간 {minutes}분 {seconds}초 ({day_duration}{values['duration_seconds'] / 60:.2f}분)",
             f"진행 로그: {result.get('progress_log', state.get('log_file', '생성 전 중단'))}"]
    if state.get('plan') and not result.get('read_only'):
        lines.append(f"계획 파일: {state['plan']}")
    diagnostics = state.get('reference_diagnostics') or {}
    if diagnostics.get('report'):
        lines.append('변경 진단 보고서: ' + diagnostics['report'])
    if state.get('total') is not None:
        lines.append(f"이번 처리: {state['processed']:,}/{state['total']:,}개 ({state.get('progress_percent', 0):.2f}%)")
    if 'cumulative_json_files' in state:
        lines.append(f"누적 처리: {state['cumulative_json_files']:,}개 · 남은 {state['remaining_json_files']:,}개")
    for key, label in (('total_json_files', '전체 JSON'), ('remaining_json_files', '남은 JSON')):
        if key in summary: lines.append(f"{label}: {summary[key]:,}개")
    from prune_capacity import capacity_lines
    lines.extend(capacity_lines(summary))
    labels = {'pending': '삭제 대기', 'kept': '보존', 'kept_after_change': '변경 확인 후 보존',
              'deleted': '삭제', 'deleting': '삭제 진행 중', 'already_missing': '이미 없음',
              'recovered_deleted': '삭제 복구 확인'}
    for key, counts in sorted(summary.get('counts', {}).items()):
        lines.append(f"{labels.get(key, key)}: {counts['files']:,}개")
    for key, count in sorted(summary.get('reasons', {}).items()):
        label = summary.get('reason_labels', {}).get(key, key)
        lines.append(f"사유 {key}: {count:,}개 · {label}")
    if status in {'ready', 'partial'}:
        lines.append('계획 생성 결과입니다. 실제 JSON 삭제는 수행하지 않았습니다.')
    if slice_info.get('stop_reason') == 'time_limit':
        lines.append('시간 한도에 도달해 진행 상황을 저장했습니다. 같은 계획으로 이어서 실행할 수 있습니다.')
    if summary.get('slice_discovery_complete') is False:
        lines.append('전체 디렉토리 검사는 아직 남아 있습니다. 미처리 삭제 후보를 처리한 뒤 cycle로 계속하세요.')
    if values.get('error') or state.get('error'):
        lines.append('오류: ' + str(values.get('error') or state['error'])[:1000])
    return '\n'.join(lines)


def send_telegram(text):
    # stdin avoids shell interpretation and command-line length/option parsing.
    # Discard child output: config/token details must not enter process logs.
    try:
        subprocess.run(['telegram-send', '--stdin'], input=text[:3500], text=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=15, check=True)
    except FileNotFoundError:
        print('telegram-send를 찾을 수 없습니다. 설치 후 같은 실행 사용자로 telegram-send --configure를 실행하세요.', file=sys.stderr)
        raise
    except subprocess.TimeoutExpired:
        print('telegram-send 전송 대기 시간(15초)을 초과했습니다.', file=sys.stderr)
        raise
    except subprocess.CalledProcessError:
        print('telegram-send 전송에 실패했습니다. 해당 사용자의 설정과 네트워크 연결을 확인하세요.', file=sys.stderr)
        raise


class PruneCompletion:
    def __init__(self, telegram_send=True, api_notify=None):
        self.telegram_send, self.api_notify = telegram_send, api_notify

    def __call__(self, activity, values):
        text = completion_text(activity, values)
        # runtime_log invokes us after the progress terminal has been restored.
        print('\n' + text, file=sys.stderr, flush=True)
        if self.api_notify is not None:
            self.api_notify(activity, values)
        elif self.telegram_send:
            send_telegram(text)
            print('Telegram 종료 알림: 전송 완료', file=sys.stderr, flush=True)
