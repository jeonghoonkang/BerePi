import argparse
import fcntl
from pathlib import Path
import shutil
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request

from converter import Converter, EXTENSIONS
from recycle import Recycle


def create_app(engine):
    recycle = Recycle(engine)
    app = Flask(__name__)

    @app.before_request
    def local_only():
        if urlsplit('//' + request.host).hostname not in ('localhost', '127.0.0.1'):
            abort(403)
        if request.method == 'POST' and (not request.is_json or
                request.headers.get('Origin', request.host_url.rstrip('/')) != request.host_url.rstrip('/')):
            abort(403)

    @app.errorhandler(ValueError)
    @app.errorhandler(OSError)
    def invalid(error):
        return jsonify(error=str(error)), 400

    @app.get('/')
    def index():
        return app.send_static_file('index.html')

    @app.get('/state')
    def state():
        with engine.lock:
            return jsonify(root=str(engine.root), **engine.data)

    @app.get('/browse')
    def browse():
        path = engine.path(request.args.get('path', '.'))
        if path.is_file():
            path = path.parent
        entries = []
        for child in path.iterdir():
            if child.name.startswith('.') or child.is_symlink():
                continue
            folder = child.is_dir()
            if folder or (child.is_file() and child.suffix.lower() in EXTENSIONS):
                entries.append(dict(name=child.name, folder=folder, path=str(child)))
        return jsonify(path=str(path), parent=str(path.parent) if path != engine.root else None,
                       entries=sorted(entries, key=lambda item: (not item['folder'], item['name'].lower())))

    @app.get('/videos')
    def videos():
        with engine.lock:
            path = request.args.get('path', '.')
            if request.args.get('defaultOutput'):
                source = engine.path(path)
                path = str((source.parent if source.is_file() else source) / 'mp4')
            return jsonify(recycle.listing(path))

    @app.post('/trash')
    @app.post('/restore')
    def recycle_video():
        with engine.lock:
            recycle.change(request.get_json(), request.path == '/restore')
            return jsonify(ok=True)

    @app.post('/start')
    def start():
        body = request.get_json()
        engine.start(body.get('source'), body.get('output'))
        return jsonify(ok=True)

    @app.post('/pause')
    def pause():
        engine.pause()
        return jsonify(ok=True)

    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=Path.home())
    parser.add_argument('--port', type=int, default=5070)
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error('시작 폴더를 찾을 수 없습니다.')
    if not all(shutil.which(name) for name in ('ffmpeg', 'ffprobe')):
        try:
            import static_ffmpeg
        except ImportError:
            parser.error('FFmpeg와 ffprobe를 설치하거나 ./run.sh를 사용하세요.')
        static_ffmpeg.add_paths()
    state_dir = Path.home() / '.berepi-video'
    state_dir.mkdir(exist_ok=True, mode=0o700)
    with (state_dir / 'lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error('이미 변환 서버가 실행 중입니다.')
        engine = Converter(args.root, state_dir / 'state.json')
        try:
            create_app(engine).run(host='127.0.0.1', port=args.port, threaded=True, use_reloader=False)
        finally:
            engine.pause()
            if engine.worker:
                engine.worker.join()
