"""Desktop launcher contracts, with no Docker, browser, or network access."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "Start VeoVeo.command"
WIN = ROOT / "Start VeoVeo.cmd"


class DesktopLaunchers(unittest.TestCase):
    def test_windows_runner_preserves_launcher(self):
        from testlab.windows_smoke import CAPTURE, OPEN, staged_launcher
        copy = staged_launcher()
        self.assertNotIn(OPEN, copy)
        self.assertEqual(copy.count(CAPTURE), 1)
        self.assertEqual(copy.replace(CAPTURE, OPEN), WIN.read_bytes())

    def test_windows_command_structure(self):
        text = WIN.read_text(encoding="ascii")
        self.assertLess(len(text), 8191)
        self.assertIn('pushd "%~dp0"', text)
        self.assertIn("DisableDelayedExpansion", text)
        # Each continued line is a quoted PowerShell expression. This checks
        # the command file structure without simulating Windows on macOS.
        lines = text.split(' -Command ^\n', 1)[1].split('\nif errorlevel', 1)[0].splitlines()
        for line in lines[:-1]:
            self.assertRegex(line, r'^ "[^"]+" \^$')
        self.assertRegex(lines[-1], r'^ "[^"]+"$')
        self.assertIn('Invoke-VeoCompose start', text)
        self.assertIn('Start-Process -FilePath $url', text)
        self.assertIn("if (!$ready)", text)
        self.assertIn("npipe://", text)
        self.assertNotIn("ExecutionPolicy", text)

    def test_both_launchers(self):
        for launcher in (MAC, WIN):
            text = launcher.read_text().replace('docker.exe ', 'docker ').replace('\\', '/')
            for token in ('docker compose -p veoveo -f compose.yaml up -d --build',
                          'compose version', '127.0.0.1', '8099', 'VEOVEO_PORT', 'VEOVEO_BIND',
                          'VEO_LAN_IP', 'setup/VeoVeo-Setup.txt', 'com.docker.compose.project.working_dir',
                          'volume ls', 'port web 8099', '<title>VeoVeo</title>', 'https://docs.docker.com/desktop/'):
                self.assertIn(token, text)
            self.assertNotRegex(text.lower(), r'\b(sudo|prune|down|rm|bypass|force-recreate)\b')
        compose = (ROOT / "compose.yaml").read_text()
        self.assertIn("${VEOVEO_BIND:-127.0.0.1}:${VEOVEO_PORT:-8099}:8099/tcp", compose)
        self.assertIn("${VEO_LAN_IP:-127.0.0.1}:8189:", compose)


@unittest.skipUnless(os.name == 'posix' and Path('/bin/bash').exists(), 'Needs Bash')
class MacLauncher(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "VeoVeo & Videos (A)"
        self.project.mkdir()
        self.commands = self.root / 'commands'
        self.commands.touch()
        self.script = self.project / MAC.name
        shutil.copy2(MAC, self.script)
        (self.project / 'compose.yaml').write_text('test fixture')
        (self.project / '.env').write_text('VEOVEO_TZ=UTC\n')
        self.dummy('docker', r"""
case "$1 $2" in
  'compose version') [ "$CASE" != missing ] ;;
  'context inspect') echo unix:///test ;;
  'info --format') [ "$CASE" != stopped ] || exit 1; echo linux ;;
  'ps -aq') if [ "$CASE" = existing ] || [ "$CASE" = conflict ]; then echo old; fi ;;
  'volume ls') if [ "$CASE" = orphan ]; then echo preserved; fi ;;
  'inspect --format') if [ "$CASE" = conflict ]; then echo /other; else pwd -P; fi ;;
  'compose -p')
    [ "$3 $4 $5" = 'veoveo -f compose.yaml' ] || exit 55
    case "$6 $7" in
      'config --quiet') exit 0 ;;
      'config --environment')
        printf 'PRIVATE=hidden-test\nVEOVEO_PORT=%s\nVEOVEO_BIND=%s\n' "$TEST_PORT" "$TEST_BIND"
        ;;
      'up -d')
        [ "$8" = --build ] && [ "$CASE" != build ] || exit 2
        mkdir setup; echo sample-secret > setup/VeoVeo-Setup.txt; touch ready ;;
      'start ') touch ready ;;
      'port web') echo "127.0.0.1:${TEST_PORT:-8099}" ;;
      *) exit 56 ;;
    esac ;;
  *) exit 57 ;;
esac
""")
        self.dummy('curl', r"""
if [ "$CASE" = busy ] || [ "$CASE" = wrong ]; then
    if [ "$CASE" = wrong ] && [ ! -f ready ]; then exit 7; fi
    echo 'Different application'
else
    [ -f ready ] || exit 7
    echo '<title>VeoVeo</title>'
fi
""")
        self.dummy('sleep', 'exit 0')
        self.dummy('open', 'exit 0')

    def dummy(self, cmd, body):
        path = self.root / cmd
        path.write_text('#!/bin/sh\nprintf "%s %s\\\\n" "' + cmd + '" "$*" >> "$COMMANDS"\n' + body)
        path.chmod(0o700)

    def launch(self, case='', success=False, **env):
        self.commands.write_text('')
        proc = subprocess.run([str(self.script)], cwd=self.root, stdin=subprocess.DEVNULL,
            env={'HOME': str(self.root), 'PATH': str(self.root)+':/usr/bin:/bin',
                 'COMMANDS': str(self.commands), 'CASE': case, **env},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=12)
        self.assertEqual(proc.returncode == 0, success, proc.stdout)
        cmds = self.commands.read_text()
        self.assertNotIn('sample-secret', proc.stdout)
        self.assertNotIn('hidden-test', proc.stdout)
        self.assertEqual((self.project / '.env').read_text(), 'VEOVEO_TZ=UTC\n')
        if not success:
            self.assertNotIn('open ', cmds)
        return cmds

    def test_new_and_reopen(self):
        new = self.launch(success=True)
        self.assertIn('up -d --build', new)
        self.assertIn('open -R ', new)
        self.assertIn('open http://127.0.0.1:8099/', new)
        setup = self.project / 'setup/VeoVeo-Setup.txt'
        setup.unlink()  # Simulate the server consuming this lab's one-time code.
        old = self.launch('existing', success=True)
        self.assertIn('compose.yaml start', old)
        self.assertNotIn('--build', old)
        self.assertNotIn('open -R', old)
        self.assertFalse(setup.exists())

    def test_alternate_port(self):
        self.assertIn('open http://127.0.0.1:8899/', self.launch(success=True, TEST_PORT='8899'))

    def test_preflight_protects_unrelated_installations(self):
        for case in ('missing', 'stopped', 'conflict', 'orphan', 'busy'):
            with self.subTest(case=case):
                self.assertNotIn('up -d', self.launch(case))
        for env in ({'TEST_PORT':'70000'}, {'TEST_PORT':'bad'}, {'TEST_BIND':'other'}, {'DOCKER_HOST':'remote'}):
            self.assertNotIn('up -d', self.launch(**env))

    def test_build_error_and_unexpected_page(self):
        self.assertIn('up -d', self.launch('build'))
        self.assertIn('up -d', self.launch('wrong'))

    def test_incomplete_extract(self):
        (self.project / 'compose.yaml').unlink()
        self.assertFalse(self.launch())


if __name__ == '__main__':
    unittest.main()
