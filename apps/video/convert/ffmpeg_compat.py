"""Choose FFmpeg options by running the actual encoding and muxing pipeline."""
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import subprocess
import tempfile
import wave

SEGMENT = 30
FFMPEG = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-progress', 'pipe:1']
VIDEO = ['-c:v', 'libx264', '-threads', '2', '-preset', 'fast', '-crf', '18',
         '-vf', f'trim=end={SEGMENT},pad=ceil(iw/2)*2:ceil(ih/2)*2', '-pix_fmt', 'yuv420p']
SYNC = (('-fps_mode', 'passthrough'), ('-vsync', '0'))
TIME_BASE = ('-enc_time_base', '1:90000')
FASTSTART = ('-movflags', '+faststart')


@dataclass(frozen=True)
class Profile:
    version: str
    timing: tuple
    mux: tuple

    @property
    def video(self):
        return [*VIDEO, *self.timing]

    @property
    def summary(self):
        options = ' '.join((*self.timing, *self.mux))
        return f'FFmpeg {self.version} · {options}'

    def encode(self, source, offset, output):
        return FFMPEG + ['-ss', str(offset), '-i', str(source), '-map', '0:V:0',
                         *self.video, str(output)]

    def join(self, manifest, source, output):
        return FFMPEG + ['-f', 'concat', '-safe', '0', '-i', str(manifest), '-i', str(source),
                         '-map', '0:v:0', '-map', '1:a:0?', '-c:v', 'copy', '-c:a', 'aac',
                         '-b:a', '192k', *self.mux, str(output)]


def run(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors='replace',
                                stdin=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f'{args[0]} 실행 검사 실패: {error}') from error
    return result


def select(candidates, build, stage):
    errors = []
    for options in candidates:
        args = build(options)
        output = Path(args[-1])
        result = run(args)
        if result.returncode == 0 and output.is_file() and output.stat().st_size:
            if 'frame=' not in result.stdout:
                raise ValueError('FFmpeg에서 -progress 프레임 정보를 받지 못했습니다.')
            return options
        # A failed trial can leave an incomplete MP4 in the private test directory.
        output.unlink(missing_ok=True)
        errors.append(result.stderr.strip()[-500:] or 'MP4 생성 실패')
    raise ValueError(f'FFmpeg {stage} 검사 실패. ' + '\n'.join(dict.fromkeys(errors)))


@lru_cache(maxsize=1)
def detect():
    version = run(['ffmpeg', '-version']).stdout.split()
    if len(version) < 3:
        raise ValueError('FFmpeg 실행 파일과 버전 출력을 확인하세요.')
    version = version[2]
    with tempfile.TemporaryDirectory(prefix='berepi-ffmpeg-') as tmp:
        folder = Path(tmp)
        source = folder / 'frames.y4m'
        # Four frames and 160 ms of silence, without requiring the lavfi input device.
        source.write_bytes(b'YUV4MPEG2 W32 H32 F25:1 Ip A1:1 C420jpeg\n' +
                           (b'FRAME\n' + bytes([128]) * 1536) * 4)
        audio = folder / 'audio.wav'
        with wave.open(str(audio), 'wb') as stream:
            stream.setparams((1, 2, 48000, 0, 'NONE', ''))
            stream.writeframes(bytes(7680 * 2))
        part = folder / 'part.mp4'
        timing = select((sync + base for base in (TIME_BASE, ()) for sync in SYNC),
                        lambda opts: Profile(version, opts, ()).encode(source, 0, part),
                        'H.264 인코딩(libx264, trim, pad)')
        manifest = folder / 'parts.txt'
        manifest.write_text("file 'part.mp4'\n")
        final = folder / 'test.mp4'
        mux = select((strict + flags for flags in (FASTSTART, ()) for strict in ((), ('-strict', '-2'))),
                     lambda opts: Profile(version, timing, opts).join(manifest, audio, final),
                     'AAC 및 MP4 병합(concat)')
        check = run(['ffprobe', '-v', 'error', '-show_entries',
                     'format=duration:stream=codec_name,nb_frames', '-of', 'json', str(final)])
        if check.returncode:
            raise ValueError('ffprobe 검사 실패. ' + check.stderr.strip()[-500:])
        info = json.loads(check.stdout)
        streams = info.get('streams', [])
        if (not any(s.get('codec_name') == 'h264' and s.get('nb_frames') == '4' for s in streams)
                or not any(s.get('codec_name') == 'aac' for s in streams)
                or float(info.get('format', {}).get('duration', 0)) <= 0):
            raise ValueError('FFmpeg 테스트 MP4의 프레임 수, 오디오 또는 재생 시간이 올바르지 않습니다.')
        return Profile(version, timing, mux)
