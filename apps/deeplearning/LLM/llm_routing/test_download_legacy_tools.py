import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).parent
SHA = 'a' * 40


class DownloadLegacyToolsTests(unittest.TestCase):
    def script(self):
        text = (ROOT/'util/download_legacy_db_tools.sh').read_text(encoding='utf-8')
        return text.split("<<'PY'\n", 1)[1].rsplit('\nPY',1)[0]

    def run_download(self, destination, *, fail=False):
        calls = []
        def curl(command, check):
            calls.append(command)
            output = Path(command[command.index('--output')+1])
            url = command[-1]
            if 'api.github.com/' in url:
                output.write_text(json.dumps({'sha':SHA}),encoding='utf-8')
            else:
                if fail:
                    raise subprocess.CalledProcessError(22,command)
                self.assertIn('/'+SHA+'/',url)
                name = url.split('/apps/deeplearning/LLM/llm_routing/',1)[1]
                output.write_bytes((ROOT/name).read_bytes())
        with patch.object(sys,'argv',['download','--dest',str(destination)]), \
             patch('shutil.which',return_value='curl'), patch('subprocess.run',side_effect=curl), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            exec(compile(self.script(),'<download_legacy_db_tools>','exec'),{'__name__':'__main__'})
        return calls

    def test_download_pins_revision_and_includes_standalone_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)/'tools'
            calls = self.run_download(destination)
            self.assertEqual(len(calls),18)  # resolve revision + 17 files
            info = json.loads((destination/'DOWNLOAD_INFO.json').read_text(encoding='utf-8'))
            self.assertEqual(info['commit'],SHA)
            self.assertEqual(len(list((destination/'util').glob('*.py'))),3)
            code = """import sys,types,runpy
sys.modules['fcntl']=types.SimpleNamespace(LOCK_EX=2,LOCK_SH=1,LOCK_NB=4,LOCK_UN=8,flock=lambda *a:None)
sys.path.insert(0,sys.argv[1])
for name in ('backup_legacy_db.py','restore_legacy_db.py','migrate_legacy_backup.py'):
    sys.argv=[name,'--help']
    try: runpy.run_path(sys.path[0]+'/util/'+name,run_name='__main__')
    except SystemExit as error:
        if error.code: raise
"""
            subprocess.run([sys.executable,'-c',code,str(destination)],check=True,capture_output=True)

    def test_existing_destination_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)/'tools'
            destination.mkdir()
            (destination/'keep').write_text('keep')
            with self.assertRaises(SystemExit) as error:
                self.run_download(destination)
            self.assertEqual(error.exception.code,1)
            self.assertEqual((destination/'keep').read_text(),'keep')

    def test_download_failure_does_not_publish_partial_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)/'tools'
            with self.assertRaises(SystemExit):
                self.run_download(destination,fail=True)
            self.assertFalse(destination.exists())
            self.assertEqual(list(Path(temporary).glob('.llm-tools-download-*')),[])


if __name__=='__main__':
    unittest.main()
