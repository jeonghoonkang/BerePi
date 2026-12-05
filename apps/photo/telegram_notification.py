"""Send a CLI completion summary using the Telegram Bot API."""
import json
from datetime import timedelta
from urllib.request import Request, urlopen


class TelegramNotification:
    def __init__(self, token, chat_id):
        self.token = token
        self.chat_id = chat_id

    def __call__(self, activity, values):
        result = values.get('result', {})
        status = {
            'normal': '완료', 'partial': '부분 완료', 'error': '실패',
            'ctrl_c': '사용자 중단', 'sigterm': '종료 신호로 중단',
        }[values['reason']]
        elapsed = timedelta(seconds=round(values['duration_seconds']))
        lines = [f"사진 브라우저 {activity['name']} · {status}",
                 f"소요 시간 {elapsed} · 종료 코드 {values['code']}",
                 f"실행 ID {activity['id']}"]
        if 'status' in result:
            lines.append(f"결과 상태 {result['status']}")
        for key, label in (
            ('total_json_files', '전체 JSON'),
            ('already_planned_json_files', '기존 검사'),
            ('remaining_json_files', '남은 JSON'),
        ):
            if key in result:
                lines.append(f'{label} {result[key]:,}개')
        for state, counts in sorted(result.get('counts', {}).items()):
            lines.append(f"{state} {counts['files']:,}개")
        payload = json.dumps({'chat_id': self.chat_id, 'text': '\n'.join(lines)[:4096]}).encode()
        request = Request(f'https://api.telegram.org/bot{self.token}/sendMessage', data=payload,
                          headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=10) as response:
            if not json.load(response).get('ok'):
                raise RuntimeError('Telegram rejected the message')
