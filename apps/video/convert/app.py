import argparse
import fcntl
import os
import secrets
from pathlib import Path
import shutil
import time
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request
from waitress import serve

from converter import Converter, EXTENSIONS
from ffmpeg_compat import detect
from recycle import Recycle
from ssh_terminal import Terminals


def network_password(directory):
    path = directory / 'network-password'
    if not path.exists():
        with open(path, 'x', opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
            f.write(secrets.token_urlsafe(24) + '\n')
    password = path.read_text().strip()
    if len(password) < 16 or not password.isascii():
        raise ValueError('network-password에는 ASCII 문자 16개 이상이 필요합니다.')
    return password


def create_app(engine, password=None, proxy_origin=None):
    recycle = Recycle(engine)
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 65536
    terminals = app.extensions['terminals'] = Terminals(engine.state.with_name('ssh_known_hosts'))

    @app.before_request
    def authorize():
        if proxy_origin and (request.remote_addr != '127.0.0.1' or not request.is_secure
                             or request.host_url.rstrip('/') != proxy_origin):
            abort(403)
        local = (not proxy_origin and request.remote_addr == '127.0.0.1' and
                 urlsplit('//' + request.host).hostname in ('localhost', '127.0.0.1'))
        if not local:
            if not password:
                abort(403)
            auth = request.authorization
            if (not auth or auth.type != 'basic' or auth.username != 'berepi'
                    or not secrets.compare_digest((auth.password or '').encode(), password.encode())):
                return jsonify(error='로그인이 필요합니다.'), 401, {
                    'WWW-Authenticate': 'Basic realm="BerePi Video"'}

        if request.path.startswith('/ssh/'):
            if not local and not request.is_secure:
                return jsonify(error='외부 SSH 터미널은 HTTPS 또는 SSH 터널에서만 사용할 수 있습니다.'), 403
            if request.headers.get('Origin') != request.host_url.rstrip('/'):
                abort(403)
        if request.method == 'POST' and (not request.is_json or
                request.headers.get('Origin', request.host_url.rstrip('/')) != request.host_url.rstrip('/')):
            abort(403)

    @app.errorhandler(ValueError)
    @app.errorhandler(OSError)
    def invalid(error):
        return jsonify(error=str(error)), 400

    @app.after_request
    def protect(response):
        response.headers['X-Frame-Options'] = 'DENY'
        if request.path.startswith('/ssh/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.post('/ssh/<action>')
    def terminal(action):
        return jsonify(terminals.handle(action, request.get_json()))

    @app.get('/')
    def index():
        return app.send_static_file('index.html')

    @app.get('/state')
    def state():
        with engine.lock:
            return jsonify(root=str(engine.root), now=time.time(), ffmpeg=app.config.get('FFMPEG'), **engine.data)

    @app.get('/browse')
    def browse():
        path = engine.path(request.args.get('path', '.'))
        if path.is_file():
            path = path.parent
        entries = []
        for child in path.iterdir():
            if child.name.startswith('.') or (child.is_symlink() and not engine.browse_link(child)):
                continue
            folder = child.is_dir()
            if folder or (child.is_file() and child.suffix.lower() in EXTENSIONS):
                entries.append(dict(name=child.name, folder=folder, path=str(child)))
        parent = engine.browse_parent(path)
        return jsonify(path=str(path), parent=str(parent) if parent else None,
                       entries=sorted(entries, key=lambda item: (not item['folder'], item['name'].lower())))

    @app.get('/videos')
    def videos():
        with engine.lock:
            path = request.args.get('path', '.')
            if request.args.get('defaultOutput'):
                source = engine.path(path)
                path = str((source.parent if source.is_file() else source) / 'mp4')
            return jsonify(recycle.listing(path))

    @app.get('/results')
    def results():
        with engine.lock:
            return jsonify(recycle.comparisons())

    @app.post('/trash-original')
    def trash_original():
        with engine.lock:
            recycle.move_original(request.get_json().get('id'))
            return jsonify(ok=True)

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
    parser.add_argument('--config', type=Path, help='허용할 디렉터리 링크 설정 파일 (기본 symlinks.json)')
    parser.add_argument('--host', choices=['127.0.0.1', '0.0.0.0'], default='127.0.0.1')
    parser.add_argument('--port', type=int, default=5070)
    parser.add_argument('--proxy-origin', help='같은 서버의 HTTPS 프록시에서 사용하는 외부 주소')
    parser.add_argument('--cert', help='HTTPS PEM 인증서 체인')
    parser.add_argument('--key', help='HTTPS PEM 개인 키')
    args = parser.parse_args()
    if args.proxy_origin:
        origin = urlsplit(args.proxy_origin)
        if (args.host != '127.0.0.1' or args.cert or args.key or origin.scheme != 'https'
                or not origin.hostname or origin.username or origin.path or origin.query or origin.fragment):
            parser.error('프록시 모드는 127.0.0.1 및 https://호스트:포트 형식의 외부 주소가 필요합니다.')
    if bool(args.cert) != bool(args.key):
        parser.error('--cert와 --key를 함께 지정하세요.')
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
        try:
            print('FFmpeg 호환성 검사 중…', flush=True)
            profile = detect()
            print(profile.summary, flush=True)
            engine = Converter(args.root, state_dir / 'state.json', args.config)
        except ValueError as error:
            parser.error(str(error))
        for link, target in engine.links.items():
            print(f'허용 링크 {link} → {target}')
        # Isolate proxy credentials from any previously used over plain HTTP.
        auth_dir = state_dir
        if args.proxy_origin:
            auth_dir = state_dir / 'proxy'
            auth_dir.mkdir(mode=0o700, exist_ok=True)
        password = network_password(auth_dir) if args.host == '0.0.0.0' or args.proxy_origin else None
        if password:
            print('외부 로그인 계정 berepi · 비밀번호 파일', auth_dir / 'network-password')
        app = create_app(engine, password, args.proxy_origin)
        app.config['FFMPEG'] = profile.summary
        scheme = 'https' if args.cert else 'http'
        print(args.proxy_origin or f'{scheme}://{args.host}:{args.port}', flush=True)
        try:
            if args.cert:
                from cheroot.wsgi import Server
                from cheroot.ssl.builtin import BuiltinSSLAdapter
                server = Server((args.host, args.port), app)
                server.ssl_adapter = BuiltinSSLAdapter(args.cert, args.key)
                try:
                    server.start()
                except KeyboardInterrupt:
                    pass
                finally:
                    server.stop()
            else:
                proxy = {}
                if args.proxy_origin:
                    proxy = dict(trusted_proxy='127.0.0.1', trusted_proxy_headers={'x-forwarded-proto'})
                serve(app, host=args.host, port=args.port, max_request_body_size=65536, **proxy)
        finally:
            app.extensions['terminals'].shutdown()
            engine.pause()
            if engine.worker:
                engine.worker.join()
