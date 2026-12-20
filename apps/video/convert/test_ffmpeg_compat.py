import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from converter import Converter
from ffmpeg_compat import detect


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        detect.cache_clear()
        self.addCleanup(detect.cache_clear)

    @staticmethod
    def probe(args):
        # The same advertised version can expose different build options.
        if '-version' in args:
            return subprocess.CompletedProcess(args, 0, 'ffmpeg version custom', '')
        if args[0] == 'ffprobe':
            output = dict(streams=[dict(codec_name='h264', nb_frames='4'),
                                   dict(codec_name='aac')], format=dict(duration='0.16'))
            return subprocess.CompletedProcess(args, 0, json.dumps(output), '')
        return None

    def test_old_build_and_cache(self):
        def run(args):
            probe = self.probe(args)
            if probe:
                return probe
            output = Path(args[-1])
            self.assertFalse(output.exists())
            output.write_bytes(b'trial')
            if '-fps_mode' in args or '-enc_time_base' in args or '-movflags' in args:
                return subprocess.CompletedProcess(args, 1, '', 'option not found')
            if 'aac' in args and '-strict' not in args:
                return subprocess.CompletedProcess(args, 1, '', 'experimental encoder')
            return subprocess.CompletedProcess(args, 0, 'frame=4\n', '')

        with patch('ffmpeg_compat.run', side_effect=run) as mock:
            profile = detect()
            count = mock.call_count
            self.assertIs(detect(), profile)
            self.assertEqual(mock.call_count, count)
        self.assertEqual(profile.timing, ('-vsync', '0'))
        self.assertEqual(profile.mux, ('-strict', '-2'))
        self.assertNotIn('-fps_mode', profile.encode('input', 0, 'output'))
        self.assertNotIn('-movflags', profile.join('manifest', 'source', 'output'))

    def test_missing_encoder(self):
        def run(args):
            return self.probe(args) or subprocess.CompletedProcess(args, 1, '', 'Unknown encoder libx264')
        with patch('ffmpeg_compat.run', side_effect=run):
            with self.assertRaisesRegex(ValueError, 'Unknown encoder libx264'):
                detect()

    def test_progress_units(self):
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            engine = Converter(Path(tmp), Path(tmp) / 'state.json')
            progress = []
            frames = engine.command([sys.executable, '-c',
                "print('frame=4\\nout_time_ms=1500000\\nout_time_us=2000000\\nout_time_ms=2000000')"],
                progress.append)
            self.assertEqual(frames, 4)
            self.assertEqual(progress, [1.5, 2.0])
