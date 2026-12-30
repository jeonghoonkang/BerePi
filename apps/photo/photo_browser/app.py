"""Local media browser and JSON media library; run with python app.py."""
import argparse
import faulthandler
import os
import sys
from datetime import datetime
from pathlib import Path

from flask import Flask, g, abort, jsonify, render_template, request, send_file

from library import EXTENSIONS, VIDEO_EXTENSIONS


def positive_limit(value):
    try:
        limit = int(value)
    except (ValueError, TypeError):
        raise argparse.ArgumentTypeError('스캔 한도는 1 이상의 정수여야 합니다.')
    if limit < 1:
        raise argparse.ArgumentTypeError('스캔 한도는 1 이상의 정수여야 합니다.')
    return limit


def create_app(root=None, start=None, db=None, limit=20000):
    limit = positive_limit(limit)
    app = Flask(__name__)
    from version_info import version_info
    app.config['PHOTO_BROWSER_VERSION'] = version_info()

    @app.context_processor
    def software_version():
        return {'software_version': app.config['PHOTO_BROWSER_VERSION']}

    boundary = Path(root or os.environ.get('PHOTO_BROWSER_ROOT', '/')).expanduser().resolve()
    initial = Path(start or os.environ.get('PHOTO_BROWSER_START', str(Path.home()))).expanduser().resolve()
    if not initial.is_relative_to(boundary):
        initial = boundary

    from library_api import register_library
    register_library(app, boundary, db or os.environ.get('PHOTO_BROWSER_DB', str(Path(__file__).parent / 'db')))
    from directory_history import DirectoryHistory
    directory_history = DirectoryHistory(app.extensions['photo_library'].db)
    app.extensions['directory_history'] = directory_history
    app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024
    app.config['PHOTO_BROWSER_START'] = str(initial)
    app.config['PHOTO_BROWSER_LIMIT'] = limit
    from uploads import InsufficientUploadSpace, register_uploads
    register_uploads(app)
    from client_preprep.api import register_preprep
    register_preprep(app)
    from server_network import ServerNetwork
    server_network = ServerNetwork()
    app.extensions['server_network'] = server_network
    from nominatim_monitor import register_nominatim_monitor
    register_nominatim_monitor(app)

    from runtime_log import Activity

    @app.before_request
    def record_command():
        if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'} and request.url_rule:
            g.command_activity = Activity(app.extensions['photo_library'].db, 'web',
                                          request.method + ' ' + request.url_rule.rule)

    @app.after_request
    def finish_command(response):
        activity = getattr(g, 'command_activity', None)
        if activity:
            activity.code = response.status_code
            activity.finish('error' if response.status_code >= 400 else 'normal')
        return response

    @app.get('/guide/<path:document>')
    def read_guide(document):
        documents = {'README.md', 'LICENSE', 'TXT_MIGRATIONS.md', 'backup_restore.md',
                     'intelligent_photo_gallery_design.md',
                     'spec.md', 'client_preprep/README.md', 'nominatim/README.md',
                     'auth.example.json', 'analysis_skill.example.json'}
        if document not in documents:
            abort(404)
        path = Path(__file__).resolve().parent / document
        if not path.is_file():
            abort(404)
        if path.suffix == '.json':
            return send_file(path, mimetype='text/plain')

        from markdown import markdown
        from markdown.extensions.toc import slugify_unicode
        from flask import make_response
        html = markdown(path.read_text(encoding='utf-8'),
                        extensions=['fenced_code', 'tables', 'toc', 'sane_lists'],
                        extension_configs={'toc': {'slugify': slugify_unicode}})
        response = make_response(render_template('guide.html', document=document, content=html))
        response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
        response.cache_control.no_cache = True
        return response

    @app.get('/api/server-network')
    def network_info():
        return jsonify(server_network.get())

    def checked(value):
        path = Path(value).expanduser().resolve()
        if not path.is_relative_to(boundary):
            abort(403, description=f'허용된 루트 디렉토리 밖입니다.\n허용된 루트 디렉토리: {boundary}')
        if not path.exists():
            abort(404, description='경로가 없습니다.')
        return path

    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(400)
    @app.errorhandler(409)
    @app.errorhandler(413)
    @app.errorhandler(503)
    @app.errorhandler(InsufficientUploadSpace)
    def error(exc):
        return jsonify(error=exc.description), exc.code

    @app.get('/')
    @app.get('/jobs')
    def index():
        return render_template('index.html', initial=str(initial), boundary=str(boundary),
                               db_path=str(app.extensions['photo_library'].db), scan_limit=limit, jobs_page=request.path == '/jobs', show_server_restart=True)

    @app.get('/api/directory-history')
    def get_directory_history():
        entries, invalid = directory_history.entries()
        visible = []
        for entry in entries:
            try:
                if Path(entry['path']).resolve().is_relative_to(boundary):
                    visible.append(entry)
            except (OSError, RuntimeError):
                continue
        return jsonify(items=visible, limit=directory_history.limit, total=len(visible), invalid_lines=invalid)

    @app.post('/api/directory-history')
    def save_directory_history():
        value = request.get_json(silent=True)
        if not isinstance(value, dict) or not isinstance(value.get('path'), str) or not value['path'].strip():
            abort(400, description='디렉토리 경로를 입력하세요.')
        recursive = value.get('recursive', False)
        if not isinstance(recursive, bool):
            abort(400, description='recursive는 boolean이어야 합니다.')
        path = checked(value['path'])
        if not path.is_dir():
            abort(400, description='디렉토리를 입력하세요.')
        return jsonify(item=directory_history.add(path, recursive)), 201

    @app.get('/api/browse')
    def browse():
        folder = checked(request.args.get('path', str(initial)))
        if not folder.is_dir():
            abort(400, description='디렉토리를 입력하세요.')
        recursive = request.args.get('recursive') == '1'
        directories, media, skipped = [], [], 0
        try:
            offset = int(request.args.get('offset', '0'))
            if offset < 0:
                raise ValueError
        except ValueError:
            abort(400, description='offset은 0 이상의 정수여야 합니다.')
        total, total_bytes = 0, 0
        try:
            children = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            abort(403, description='디렉토리를 읽을 권한이 없습니다.')
        for child in children:
            try:
                if child.is_dir() and child.resolve().is_relative_to(boundary):
                    directories.append(dict(name=child.name, path=str(child.resolve())))
            except OSError:
                skipped += 1
        def walk_error(_):
            nonlocal skipped
            skipped += 1
        if recursive:
            def walk():
                for base, dirs, names in os.walk(folder, onerror=walk_error, followlinks=False):
                    dirs[:] = sorted(d for d in dirs if not (Path(base) / d).is_symlink())
                    for name in sorted(names):
                        yield Path(base) / name
            candidates = walk()
        else:
            candidates = iter(children)
        # Count the entire collection while retaining only the requested batch.
        for child in candidates:
            if child.name.startswith('._') or child.suffix.lower() not in EXTENSIONS:
                continue
            try:
                resolved = child.resolve()
                if not resolved.is_relative_to(boundary) or not resolved.is_file():
                    continue
                info = resolved.stat()
                total_bytes += info.st_size
                if offset <= total < offset + limit:
                    media.append(dict(name=child.name, path=str(resolved), date=datetime.fromtimestamp(info.st_mtime).strftime('%Y-%m-%d'), modified=info.st_mtime, size=info.st_size, video=child.suffix.lower() in VIDEO_EXTENSIONS))
                total += 1
            except OSError:
                skipped += 1
        media.sort(key=lambda item: (-item['modified'], item['path']))
        return jsonify(path=str(folder), parent=str(folder.parent) if folder != boundary else None, directories=directories, media=media, skipped=skipped, truncated=offset + len(media) < total, limit=limit, offset=offset, next_offset=offset + len(media), total=total, total_bytes=total_bytes)

    @app.get('/media')
    def media():
        path = checked(request.args.get('path', ''))
        if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
            abort(404, description='지원하는 미디어 파일이 아닙니다.')
        try:
            from downloads import download_name
            return send_file(path, conditional=True, as_attachment=request.args.get('download') == '1',
                             download_name=download_name(path.name))
        except PermissionError:
            abort(403, description='파일을 읽을 권한이 없습니다.')

    return app


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    from version_info import version_info, version_label, version_logging, log_interval, DEFAULT_LOG_INTERVAL
    info = version_info()
    parser.add_argument('--version', action='version', version=version_label(info))
    parser.add_argument('--version-log-interval', type=log_interval, default=DEFAULT_LOG_INTERVAL,
                        help='터미널 버전 재출력 간격, 초 (기본 1800, 0이면 시작 시에만 출력)')
    parser.add_argument('--source-check-interval', type=log_interval, default=5,
                        help='원본 경로 점검 간격, 초 (기본 5, 0이면 자동 점검 안 함)')
    parser.add_argument('--source-log-interval', type=log_interval, default=60,
                        help='미해결 원본 경로 문제의 반복 기록 간격, 초 (기본 60)')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=7081)
    parser.add_argument('--https', action='store_true', help='내장 HTTPS 사용 (인증서·키 필수)')
    parser.add_argument('--certfile', help='HTTPS PEM 인증서/인증서 체인 파일')
    parser.add_argument('--keyfile', help='HTTPS PEM 개인 키 파일')
    parser.add_argument('--root', help='접근 가능한 최상위 폴더 (기본 /)')
    parser.add_argument('--directory', action='append', help='처음 표시할 폴더 (기본 홈). 여러 번 지정하면 각 폴더를 통합 소스로 등록하고 파일 수·용량을 출력')
    parser.add_argument('--db', help='JSON DB 디렉토리')
    parser.add_argument('--history', action='store_true', help='최근 서버·CLI 실행 명령 100개를 조회하고 종료 (서버·Docker 실행 없음)')
    from nominatim_docker import (DEFAULT_IMAGE, DEFAULT_PBF, DEFAULT_VOLUME, positive_int,
                                 nominatim_shutdown_signals)
    parser.add_argument('--nominatim-docker', action='store_true', help='Nominatim을 Docker로 시작하고 종료 관리')
    parser.add_argument('--nominatim-image', default=DEFAULT_IMAGE, help='Nominatim Docker 이미지')
    parser.add_argument('--nominatim-volume', default=DEFAULT_VOLUME, help='지도 DB를 보존할 Docker named volume')
    parser.add_argument('--nominatim-pbf-url', default=DEFAULT_PBF, help='최초 가져올 지도 HTTPS URL (기본 한국)')
    parser.add_argument('--nominatim-port', type=positive_int, default=8080, help='로컬 조회 포트 (기본 8080)')
    parser.add_argument('--nominatim-ready-timeout', type=positive_int, default=7200, help='최초 지도 가져오기 포함 대기 시간, 초 (기본 7200)')
    parser.add_argument('--limit', type=positive_limit, default=20000, help='기존 폴더 탐색에서 요청당 스캔할 최대 미디어 수 (기본 20000)')
    args = parser.parse_args(arguments)
    db = args.db or os.environ.get('PHOTO_BROWSER_DB', str(Path(__file__).parent / 'db'))
    if args.history:
        from command_history import print_commands
        return print_commands(db)
    # Capture restart settings before startup services mutate the environment.
    from server_restart import ServerRestart
    launch = ServerRestart()
    launch.capture(argv)
    faulthandler.enable(all_threads=True)
    from command_history import capture_command
    command = capture_command(arguments, __file__)
    print('실행 명령: ' + command['command_posix'], file=sys.stderr, flush=True)
    from runtime_log import execution
    with execution(db, 'server', 'serve', command=command):
        return serve(args, parser, nominatim_shutdown_signals, launch)


def serve(args, parser, nominatim_shutdown_signals, launch):
    from version_info import version_logging
    if args.nominatim_docker and args.port == args.nominatim_port:
        parser.error('Photo Browser 포트와 Nominatim 포트는 서로 다르게 지정하세요.')
    try:
        from server_tls import tls_context
        context = tls_context(args.certfile, args.keyfile, args.https)
        app = create_app(args.root, args.directory[0] if args.directory else None, args.db, limit=args.limit)
        controller = app.extensions['server_restart']
        controller.command, controller.cwd, controller.environment = launch.command, launch.cwd, launch.environment
        launch = controller
        if context is not None:
            app.config['SESSION_COOKIE_SECURE'] = True
        if args.directory and len(args.directory) > 1:
            from startup_sources import register_directories, print_directory_summary
            reports = register_directories(app.extensions['photo_library'], args.directory)
            print_directory_summary(app.extensions['photo_library'], reports)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    library = app.extensions['photo_library']
    config = library.config()
    try:
        maintenance = app.extensions['retention'].run()
        if maintenance['status'] not in ('off', 'waiting'):
            print('DB 보관 정책 실행 결과', maintenance, flush=True)
    except (OSError, ValueError) as exc:
        print('DB 자동 정리 보류', exc, flush=True)
    app.extensions['storage_usage'].startup(background=True)
    print('\n사진 브라우저 경로 설정', flush=True)
    print(f'허용된 루트 디렉토리: {library.boundary}', flush=True)
    print(f"시작 디렉토리: {app.config['PHOTO_BROWSER_START']}", flush=True)
    print(f'JSON DB 디렉토리: {library.db}', flush=True)
    print(f'로그인 암호 설정 파일: {library.db / "auth.json"}', flush=True)
    print(f"관리 디렉토리: {config['managed_root']}", flush=True)
    for source in config.get('sources', []):
        print(f"소스 [{source['source_id']}]: {source['root']}", flush=True)
        destination = Path(config['managed_root']) / source.get('category', 'family') / source.get('owner_id', 'default')
        print(f"관리 출력 [{source['source_id']}]: {destination}", flush=True)
    if not config.get('sources'):
        print('소스: 등록된 소스 없음', flush=True)
    print(f'기존 폴더 탐색 스캔 한도: {args.limit:,}개\n', flush=True)
    print(f'웹 연결 방식: {"HTTPS (TLS 1.2 이상)" if context is not None else "HTTP"}', flush=True)
    try:
        with launch.ownership(app), app.extensions['storage_usage'].running(), \
                version_logging(app.config['PHOTO_BROWSER_VERSION'], args.version_log_interval), \
                app.extensions['source_health'].running(args.source_check_interval, args.source_log_interval), \
                nominatim_shutdown_signals(args.nominatim_docker), \
                app.extensions['nominatim_monitor'].running(args.nominatim_docker, image=args.nominatim_image,
                                     pbf_url=args.nominatim_pbf_url, volume=args.nominatim_volume,
                                     port=args.nominatim_port, timeout=args.nominatim_ready_timeout):
            launch.serve(app, host=args.host, port=args.port, ssl_context=context)
        launch.replace_process()
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())
