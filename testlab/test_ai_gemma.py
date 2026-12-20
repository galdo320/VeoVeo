"""No downloads, camera images, external services or optional runtime required."""
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, call, patch

from nvr import ai_gemma as gemma


# Minimal JPEG headers to exercise input validation, not a real photograph.
FRAME = bytes.fromhex('ffd8 ffc0 000b 08 0020 0040 01 011100 ffda 0008 010100003f00 00 ffd9')


class GemmaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in gemma.FILES:
            (self.root / name).write_bytes(b'GGUF')
        files = {key: (spec[0], 4, spec[2]) for key, spec in gemma.FILES.items()}
        self.enterContext(patch.dict(gemma.FILES, files))

    def executable(self, body):
        helper = self.root / 'helper'
        helper.write_text(f'#!{sys.executable}\nimport sys, os, time, json\n' + body)
        helper.chmod(0o700)
        return str(helper)

    def test_offline_frames_only_with_fixed_arguments(self):
        helper = self.executable('''
args = sys.argv[1:]
def value(key):
    return args[args.index(key)+1]
assert 'LLAMA_ARG_MODEL_URL' not in os.environ
assert 'MTMD_DEBUG_GRAPH' not in os.environ
assert os.environ.get('HF_HUB_OFFLINE') == '1'
assert '--offline' in args
assert all('://' not in arg for arg in args)
assert value('-t') == value('-tb') == '1'
assert value('--device') == 'none'
assert value('-m').endswith('.gguf')
assert value('--mmproj').endswith('.gguf')
assert len(value('--image').split(',')) == 3
assert value('--image-max-tokens') == '70'
for i, name in enumerate(value('--image').split(',')):
    assert name.startswith(('/dev/fd/', '/proc/self/fd/'))
    with open(name,'rb') as stream:
        assert stream.read()[-3] == i
print(json.dumps({'summary':'A dog is walking.'}))
''')
        with patch.dict(os.environ, {'LLAMA_ARG_MODEL_URL': 'fixture', 'MTMD_DEBUG_GRAPH': '1'}):
            result = gemma.describe([FRAME[:-3]+bytes([i])+FRAME[-2:] for i in range(3)],
                                    self.root, executable=helper, language='en', timeout=5)
        self.assertEqual(result, 'A dog is walking.')
        self.assertEqual(sorted(f.name for f in self.root.iterdir()), sorted([*gemma.FILES, 'helper']))

    def test_model_replaced_or_missing(self):
        path = self.root / gemma.MODEL
        path.unlink()
        with self.assertRaisesRegex(gemma.GemmaError, '^model$'):
            gemma.describe(FRAME, self.root)
        path.symlink_to(self.root / gemma.PROJECTOR)
        with self.assertRaisesRegex(gemma.GemmaError, '^model$'):
            gemma.describe(FRAME, self.root)

    def test_launcher_uses_read_only_release_not_caller_or_environment(self):
        package = self.root / 'app-0.9.0' / 'nvr'
        package.mkdir(parents=True)
        for name in ('__init__.py', 'child.py', 'ai_gemma.py'):
            shutil.copyfile(Path(gemma.__file__).with_name(name), package / name)
        for folder in (package.parent, package):
            folder.chmod(0o555)
            self.addCleanup(folder.chmod, 0o700)
        helper = self.executable(f"""
assert os.path.samefile(os.getcwd(), {str(package.parent)!r})
assert 'PYTHONPATH' not in os.environ
print(json.dumps({{'summary':'Ready.'}}))
""")
        with patch.object(gemma, '__file__', str(package / 'ai_gemma.py')):
            self.assertEqual(gemma.describe(FRAME, self.root, executable=helper), 'Ready.')
        self.assertFalse((package / '__pycache__').exists())

    @unittest.skipUnless(sys.platform == 'linux', 'Linux parent-death signal')
    def test_supervisor_restart_does_not_leave_a_caption_process(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        # The helper signals readiness only after exec, then holds the pipe
        # open. Killing just its worker must also close the inherited pipe.
        helper = self.executable(f'os.write({write_fd}, b"R")\ntime.sleep(10)')
        worker = ("import time\nfrom nvr.ai_gemma import _run\n"
                  f"_run([{helper!r}], [{write_fd}], time.monotonic()+15, cancel=None, pause=None)")
        with os.fdopen(write_fd, 'wb') as pipe:
            proc = subprocess.Popen([sys.executable, '-B', '-c', worker],
                                    cwd=Path(gemma.__file__).resolve().parents[1],
                                    pass_fds=(pipe.fileno(),))
        with proc:
            try:
                self.assertTrue(select.select([read_fd], [], [], 5)[0])
                self.assertEqual(os.read(read_fd, 1), b'R')
            finally:
                proc.kill()
        self.assertTrue(select.select([read_fd], [], [], 3)[0])
        self.assertEqual(os.read(read_fd, 1), b'')

    def test_reject_unknown_and_large_inputs_before_launch(self):
        with patch.object(gemma.subprocess, 'Popen') as launch:
            for value in ([], [FRAME]*4, 'image.jpg', b'broken', [FRAME, None],
                          FRAME+(b'X'*(512*1024)), FRAME.replace(bytes.fromhex('0040'), bytes.fromhex('0800'))):
                with self.assertRaisesRegex(gemma.GemmaError, '^image$'):
                    gemma.describe(value, self.root)
            for opts in ({'timeout':0}, {'timeout':float('nan')}, {'timeout':400}, {'language':'custom'}):
                with self.assertRaisesRegex(gemma.GemmaError, '^argument$'):
                    gemma.describe(FRAME, self.root, **opts)
            launch.assert_not_called()

    def test_cancel_and_timeout_stop_real_child(self):
        helper = self.executable('time.sleep(10)')
        start = time.monotonic()
        with self.assertRaisesRegex(gemma.GemmaError, '^timeout$'):
            gemma.describe(FRAME, self.root, executable=helper, timeout=.10)
        with self.assertRaisesRegex(gemma.GemmaError, '^cancelled$'):
            gemma.describe(FRAME, self.root, executable=helper, cancel=lambda: time.monotonic()-start > .3)
        with patch.object(gemma.subprocess, 'Popen') as launch:
            with self.assertRaisesRegex(gemma.GemmaError, '^cancelled$'):
                gemma.describe(FRAME, self.root, executable=helper, cancel=lambda: True)
            launch.assert_not_called()
        self.assertLess(time.monotonic()-start, 3)

    def test_launch_waits_for_recording_recovery(self):
        with patch.object(gemma.C, 'spawn') as launch:
            with self.assertRaisesRegex(gemma.GemmaError, '^timeout$'):
                gemma._run([], [], time.monotonic() + .10, None, lambda: True)
            launch.assert_not_called()

    def test_pause_budget_is_separate_and_cumulative(self):
        # Advance a virtual clock through two separate pauses. A single
        # processing deadline keeps counting active time across both of them.
        for second, complete in ((30, True), (120, False)):
            clock, proc = Mock(), Mock()
            clock.monotonic.return_value = 0.
            def advance(dt):
                clock.monotonic.return_value += dt
            clock.sleep.side_effect = advance
            proc.poll.return_value = proc.returncode = 0
            def communicate(timeout):
                advance(timeout)
                if clock.monotonic() < 390:
                    raise subprocess.TimeoutExpired('test', timeout)
                return b'{"summary":"Resumed."}', None
            proc.communicate.side_effect = communicate
            def pause():
                now = clock.monotonic()
                return 50 <= now < 250 or 270 <= now < 270 + second
            with patch.object(gemma, 'time', clock), patch.object(gemma.C, 'spawn') as launch:
                launch.return_value.__enter__.return_value = proc
                if complete:
                    self.assertEqual(gemma._run([], [], 300, None, pause), 'Resumed.')
                else:
                    with self.assertRaisesRegex(gemma.GemmaError, '^timeout$'):
                        gemma._run([], [], 300, None, pause)
                launch.assert_called_once()
                signals = [call(signal.SIGSTOP), call(signal.SIGCONT), call(signal.SIGSTOP)]
                if complete:
                    signals.append(call(signal.SIGCONT))
                self.assertEqual(proc.send_signal.call_args_list, signals)

    def test_paused_child_still_cancels(self):
        helper = self.executable('import time; time.sleep(20)')
        start = time.monotonic()
        with patch.object(gemma.C, 'spawn', wraps=gemma.C.spawn) as launch:
            with self.assertRaisesRegex(gemma.GemmaError,'cancelled'):
                gemma.describe(FRAME, self.root, executable=helper, pause=lambda: launch.called,
                               cancel=lambda: time.monotonic()-start>.35)
            launch.assert_called_once()
        self.assertLess(time.monotonic()-start,3)

    def test_no_diagnostics_returned_on_child_failure(self):
        helper = self.executable("print('diagnostic', file=sys.stderr)\nprint('truncated')\nsys.exit(2)")
        with self.assertRaisesRegex(gemma.GemmaError, '^inference$'):
            gemma.describe(FRAME, self.root, executable=helper)
        with self.assertRaisesRegex(gemma.GemmaError, '^runtime$'):
            gemma.describe(FRAME, self.root, executable=str(self.root/'missing'))

    def test_untrusted_output_is_not_an_instruction_or_identity(self):
        for value in (None, {'identity':'fixture'}, {'summary':'A person', 'action':'command'},
                      {'summary':{}}, {'summary':' '}, {'summary':'<script>'},
                      {'summary':'Room 123'}, {'summary':'hidden\u202etext'},
                      {'summary':'line\nbreak'}, {'summary':'x'*180}):
            with self.assertRaisesRegex(gemma.GemmaError, '^output$'):
                gemma._caption(json.dumps(value).encode())
        for raw in (b'broken', b'{} '*3000, b'\xff', b'{}\n{}'):
            with self.assertRaisesRegex(gemma.GemmaError, '^output$'):
                gemma._caption(raw)
        self.assertEqual(gemma._caption(b' {"summary":"A person."}\n'), 'A person.')

    def test_background_mentions_do_not_override_motion_filter(self):
        helper = self.executable("print(json.dumps({'summary':'Un vehículo estacionado.'}))")
        for omit in (True, False):
            with self.assertRaisesRegex(gemma.GemmaError, '^output$'):
                gemma.describe(FRAME, self.root, executable=helper, omit_vehicles=omit)
        for phrase in ('Una persona al lado de un AUTO.', 'Una persona junto a una guagua.',
                       'A cat and a motorcycle.', 'Camioneta.', 'Automóvil gris.'):
            with self.assertRaisesRegex(gemma.GemmaError, '^output$'):
                gemma._subject_caption(phrase, True)
        for phrase in ('Un coche y un camión aparcado.', 'Un autobús detenido.',
                       'A parked truck.', 'Unos carros sin movimiento.', 'Coches blancos.',
                       'Un camión y un coche.', 'A car beside a truck.'):
            with self.assertRaisesRegex(gemma.GemmaError, '^output$'):
                gemma._subject_caption(phrase, False)
        self.assertEqual(gemma._subject_caption('Automóvil gris.', False), 'Automóvil gris.')
        self.assertEqual(gemma._subject_caption('Una persona camina.', True), 'Una persona camina.')
