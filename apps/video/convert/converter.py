"""Local, resumable FFmpeg jobs. Only fully encoded segments become checkpoints."""
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import threading
import time

from results import Results

EXTENSIONS = {'.mkv', '.avi', '.flv', '.wmv', '.mov', '.mts', '.m2ts', '.rvmb',
              '.rmvb', '.skm', '.webm', '.mpg', '.mpeg', '.ts', '.3gp', '.m4v'}
WEBDAV_LINK = Path('/home/tinyos/webdav')
WEBDAV_TARGET = Path('/var/www/html/webdav')
SEGMENT = 30
VIDEO = ['-c:v', 'libx264', '-threads', '2', '-preset', 'fast', '-crf', '18',
         '-vf', f'trim=end={SEGMENT},pad=ceil(iw/2)*2:ceil(ih/2)*2', '-pix_fmt', 'yuv420p',
         '-fps_mode', 'passthrough', '-enc_time_base', '1:90000']
FFMPEG = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-progress', 'pipe:1']


def fingerprint(path):
    stat = path.stat()
    return [str(path), stat.st_size, stat.st_mtime_ns, stat.st_ino]


class Converter:
    def __init__(self, root, state):
        self.root = root.resolve()
        self.roots = (self.root,)
        # Only the known home-directory alias may extend the configured scope.
        if self.root == WEBDAV_LINK.parent and WEBDAV_LINK.is_symlink():
            try:
                if WEBDAV_LINK.resolve(strict=True) == WEBDAV_TARGET and WEBDAV_TARGET.is_dir():
                    self.roots += (WEBDAV_TARGET,)
            except (OSError, RuntimeError):
                pass  # A broken or inaccessible link must not prevent startup.
        self.state = state
        self.results = Results(state.with_name("results.sqlite3"))
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.process = self.worker = None
        self.data = json.loads(state.read_text()) if state.exists() else dict(history=[], inputs=[])
        if self.data['history'] and self.data['history'][0]['status'] == 'running':
            self.data['history'][0]['status'] = 'paused'
            self.save()

    def save(self):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=self.state.parent, delete=False) as f:
            json.dump(self.data, f, ensure_ascii=False)
        os.replace(f.name, self.state)

    def path(self, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('경로를 입력하세요.')
        try:
            path = (self.root / value).resolve()
        except RuntimeError as error:
            raise ValueError('심볼릭 링크 순환을 확인하세요.') from error
        if not any(path.is_relative_to(root) for root in self.roots):
            raise ValueError('시작 폴더 범위를 벗어났습니다.')
        return path

    def browse_link(self, child):
        if child != WEBDAV_LINK or WEBDAV_TARGET not in self.roots:
            return False
        try:
            return self.path(str(child)) == WEBDAV_TARGET and child.is_dir()
        except (OSError, ValueError):
            return False

    def start(self, source, output):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError('이미 변환 중입니다.')
            src = self.path(source)
            if not src.is_dir() and not (src.is_file() and src.suffix.lower() in EXTENSIONS):
                raise ValueError('지원하는 영상 파일이나 폴더를 선택하세요.')
            dest = self.path(output) if output else self.path((src if src.is_dir() else src.parent).as_posix() + '/mp4')
            if src.is_file() and dest.suffix.lower() == '.mp4' and not dest.is_dir():
                if dest == src:
                    raise ValueError('원본과 다른 출력을 선택하세요.')
            elif dest.exists() and not dest.is_dir():
                raise ValueError('저장할 폴더를 선택하세요.')
            job = dict(source=str(src), output=str(dest), status='running', phase='파일 검색 중',
                       started=time.time(), percent=0, done=0, skipped=0, failed=0, errors=[])
            self.data['inputs'] = [str(src)] + [x for x in self.data['inputs'] if x != str(src)][:9]
            self.data['history'] = [job] + self.data['history'][:9]
            self.save()
            self.stop.clear()
            self.worker = threading.Thread(target=self.run, args=(job, src, dest))
            self.worker.start()

    def pause(self):
        with self.lock:
            self.stop.set()
            if self.process and self.process.poll() is None:
                self.process.terminate()

    def check(self):
        if self.stop.is_set():
            raise InterruptedError

    def command(self, args, progress=None):
        with tempfile.TemporaryFile() as errors:
            with self.lock:
                self.check()
                self.process = p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=errors,
                                                    text=True, start_new_session=True)
            try:
                with p:
                    if progress:
                        frames = 0
                        for line in p.stdout:
                            if line.startswith('frame='):
                                frames = int(line.split('=')[1])
                            if line.startswith('out_time_us='):
                                value = line.strip().split('=')[1]
                                if value.isdigit():
                                    progress(int(value) / 1e6)
                    else:
                        result = p.stdout.read()
            finally:
                with self.lock:
                    self.process = None
            self.check()
            if p.returncode:
                errors.seek(0)
                raise ValueError(errors.read().decode(errors='replace')[-600:] or 'FFmpeg 실행 실패')
            return frames if progress else result

    def run(self, job, src, dest):
        status = 'failed'
        try:
            files = []
            for path in src.rglob('*') if src.is_dir() else [src]:
                self.check()
                if path.suffix.lower() in EXTENSIONS and not path.is_symlink() and path.is_file():
                    files.append(path)
            if not files:
                raise ValueError('변환할 영상이 없습니다.')
            job['total'] = len(files)
            for index, path in enumerate(sorted(files)):
                self.check()
                relative = path.relative_to(src) if src.is_dir() else Path(path.name)
                custom = src.is_file() and dest.suffix.lower() == '.mp4' and not dest.is_dir()
                target = dest if custom else (dest / relative).with_suffix('.mp4')
                job.update(file=str(path), target=str(target), current=0, eta=None, totalEta=None)
                try:
                    self.path(str(target.parent))
                    if target.exists() or target.is_symlink():
                        job['skipped'] += 1
                    else:
                        self.convert(job, path, target, index)
                        job['done'] += 1
                except InterruptedError:
                    raise
                except (ValueError, OSError) as e:
                    job['failed'] += 1
                    job['errors'] = (job['errors'] + [f'{path.name} · {e}'])[-10:]
                job['percent'] = 100 * (index + 1) / len(files)
                self.save()
            status = 'failed' if job['failed'] else 'complete'
        except InterruptedError:
            status = 'paused'
        except Exception as e:
            job['errors'].append(str(e))
        finally:
            job.update(status=status, eta=None, totalEta=None, ended=time.time())
            self.save()

    def convert(self, job, path, target, index):
        job.update(phase='영상 분석 중', resumed=0)
        identity = fingerprint(path)
        duration = float(self.command(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                       '-of', 'csv=p=0', str(path)]))
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError('재생 시간을 확인할 수 없습니다.')
        key = hashlib.sha256(json.dumps([identity, VIDEO, SEGMENT]).encode()).hexdigest()[:24]
        work = target.parent / ('.convert-' + key)
        work.mkdir(mode=0o700, parents=True, exist_ok=True)
        if work.is_symlink():
            raise ValueError('잘못된 임시 폴더입니다.')
        parts = []
        started = time.monotonic()

        def report(seconds, final=False):
            # Reserve the last 10% for audio and MP4 muxing.
            fraction = min(1, seconds / duration)
            fraction = .9 + .1 * fraction if final else .9 * fraction
            elapsed = time.monotonic() - started
            processed = fraction - .9 * job['resumed'] / duration
            eta = None
            if processed > 0 and elapsed > .3:
                eta = time.time() + elapsed * (1 - fraction) / processed
            overall = (index + fraction) / job['total']
            total_eta = None
            if eta and overall:
                total_eta = job['started'] + (time.time() - job['started']) / overall
            job.update(current=100 * fraction, percent=100 * overall, eta=eta, totalEta=total_eta)

        def encode(args, final=False):
            job['command'] = shlex.join(args)
            self.save()
            return self.command(args, lambda t: report(t if final else offset + min(t, SEGMENT), final))

        with tempfile.TemporaryDirectory(dir=work) as tmp:
            temp = Path(tmp) / 'output.mp4'
            for offset in range(0, math.ceil(duration), SEGMENT):
                self.check()
                part = work / f'{offset}.mp4'
                if part.is_file() and not part.is_symlink():
                    job['resumed'] += min(SEGMENT, duration - offset)
                else:
                    job['phase'] = '영상 변환 중'
                    frames = encode(FFMPEG + ['-ss', str(offset), '-i', str(path),
                                              '-map', '0:V:0', *VIDEO, str(temp)])
                    if not frames:
                        # A container may end with an audio-only tail.
                        temp.unlink()
                        break
                    temp.rename(part)
                parts.append(part)
                report(offset + SEGMENT)
            if not parts:
                raise ValueError('영상 프레임이 없습니다.')
            manifest = Path(tmp) / 'parts.txt'
            manifest.write_text(''.join(f"file '../{p.name}'\nduration {SEGMENT}\n" for p in parts[:-1])
                                + f"file '../{parts[-1].name}'\n")
            job['phase'] = '오디오 처리 및 MP4 저장 중'
            frames = encode(FFMPEG + ['-f', 'concat', '-safe', '0', '-i', str(manifest), '-i', str(path),
                             '-map', '0:v:0', '-map', '1:a:0?', '-c:v', 'copy', '-c:a', 'aac',
                             '-b:a', '192k', '-movflags', '+faststart', str(temp)], True)
            self.check()
            if not frames:
                raise ValueError('MP4에 영상 프레임이 없습니다.')
            if fingerprint(path) != identity:
                raise ValueError('변환 중 원본이 변경되었습니다.')
            converted = [str(target), *fingerprint(temp)[1:]]
            os.link(temp, target)  # Atomic publication without replacing an existing file.
            self.results.record(identity, converted)
        for part in parts:
            part.unlink()
        work.rmdir()
