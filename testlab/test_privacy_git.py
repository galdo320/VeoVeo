"""Offline Git integration tests. All refs and hooks live in disposable repos."""
from hashlib import sha256
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MARKER = 'synthetic-private-marker'
PUBLIC = 'viewer-test'
NOREPLY = PUBLIC + '@users.noreply.github.com'
LOCAL = PUBLIC + '@' + 'fixture.invalid'


class GitPrivacyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.repo = self.work / 'source'
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'GITHUB_'))}
        self.env.update(HOME=str(self.work), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file')
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', PUBLIC)
        self.git('config', 'user.email', NOREPLY)
        self.git('init', '-q', '--bare', '-b', 'main', '../mirror')
        self.git('remote', 'add', 'fixture', '../mirror')
        (self.repo / 'tools').mkdir()
        shutil.copy(ROOT / 'tools/privacy_git.py', self.repo / 'tools')
        shutil.copytree(ROOT / '.githooks', self.repo / '.githooks')
        # Test the transport and redaction independently of the rule library.
        (self.repo / 'tools/privacy_guard.py').write_text(
            "def inspect_text(path, data):\n"
            "    if " + repr(MARKER.encode()) + " in data:\n"
            "        raise ValueError(data)\n"
            "inspect_source = inspect_text\n")
        self.stage('clean')
        self.git('commit', '-qm', 'initial')

    def stage(self, text, name='note.txt'):
        (self.repo / name).write_text(text)
        self.git('add', name)

    def command(self, *args, ok=True, data=b'', **env):
        result = subprocess.run(args, cwd=self.repo, env={**self.env, **env}, input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr.decode())
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'VeoVeo stopped:', result.stderr)
            self.assertNotIn(MARKER.encode(), result.stderr + result.stdout)
            self.assertNotIn(LOCAL.encode(), result.stderr + result.stdout)
        self.stderr = result.stderr
        return result.stdout.strip()

    def git(self, *args, **kwargs):
        return self.command('git', *args, **kwargs)

    def guard(self, action, **kwargs):
        return self.command(sys.executable, '-IB', 'tools/privacy_git.py', action, **kwargs)

    def test_hooks_staged_index_and_real_push(self):
        self.guard('install')
        self.guard('install')
        self.assertEqual(self.git('config', '--local', 'user.useConfigOnly'), b'true')
        self.stage(MARKER)
        (self.repo / 'note.txt').write_text('clean working tree')
        self.git('commit', '-qm', 'bad staged bytes', ok=False)
        self.stage('clean replacement')
        self.git('commit', '-qm', 'bad metadata', GIT_AUTHOR_EMAIL=LOCAL, ok=False)
        self.git('commit', '-qm', 'bad committer', GIT_COMMITTER_NAME='Personal Name', ok=False)
        self.git('commit', '-qm', 'safe')
        self.git('tag', '-a', 'v1', '-m', 'safe tag')
        self.git('push', '-q', 'fixture', 'main', 'v1')
        public_tip = self.git('--git-dir=../mirror', 'rev-parse', 'main')
        self.assertEqual(public_tip, self.git('rev-parse', 'HEAD'))
        self.git('commit', '--allow-empty', '-qm', MARKER)
        self.git('commit', '--allow-empty', '-qm', 'clean tip')
        self.git('push', '-q', 'fixture', 'main', ok=False)
        self.assertEqual(self.git('--git-dir=../mirror', 'rev-parse', 'main'), public_tip)

    def test_raw_metadata_on_previous_commit(self):
        self.git('commit', '--allow-empty', '-qm', 'old', GIT_AUTHOR_EMAIL=LOCAL)
        self.git('commit', '--allow-empty', '-qm', 'clean')
        self.guard('history', ok=False)
        self.guard('install')
        self.git('push', '-q', 'fixture', 'main', ok=False)

    def test_merge_parent_and_coauthor_names(self):
        self.guard('install')
        self.git('commit', '--allow-empty', '-qm', 'test\n\nCo-authored-by: ' + PUBLIC + ' <' + NOREPLY + '>')
        self.guard('history')
        side = self.git('commit-tree', 'HEAD^{tree}', '-p', 'HEAD', '-m',
                        'test\n\nCo-authored-by: Personal Name <' + NOREPLY + '>')
        merge = self.git('commit-tree', 'HEAD^{tree}', '-p', 'HEAD', '-p', side.decode(), '-m', 'merge')
        self.git('push', '-q', 'fixture', merge.decode() + ':refs/heads/topic', ok=False)

    def test_content_removed_before_tip_and_renamed_blobs(self):
        self.stage(MARKER)
        self.git('commit', '-qm', 'old')
        self.stage('clean')
        self.git('commit', '-qm', 'new')
        self.guard('history', ok=False)
        self.guard('install')
        self.stage('clean', MARKER)
        self.guard('staged', ok=False)

    def test_tag_messages_taggers_and_hidden_refs(self):
        self.guard('install')
        self.git('tag', '-a', 'message', '-m', MARKER)
        self.git('tag', '-a', 'identity', '-m', 'clean', GIT_COMMITTER_EMAIL=LOCAL)
        self.git('tag', 'blob', 'HEAD:note.txt')
        self.guard('history', ok=False, GITHUB_ACTIONS='true', GITHUB_EVENT_NAME='push',
                   GITHUB_REF='refs/tags/message')
        for tag in ('message', 'identity', 'blob'):
            self.git('push', '-q', 'fixture', 'main', tag, ok=False)
        self.assertFalse(self.git('--git-dir=../mirror', 'for-each-ref'))
        tip = self.git('rev-parse', 'HEAD')
        for remote in (b'refs/notes/private', b'refs/heads/' + MARKER.encode()):
            self.guard('push', data=b'HEAD ' + tip + b' ' + remote + b' ' + b'0'*40 + b'\n', ok=False)
        self.guard('push', data=MARKER.encode() + b'\n', ok=False)
        self.guard('push', data=b'(delete) ' + b'0'*40 + b' refs/tags/old ' + tip + b'\n')

    def test_will_not_replace_existing_hooks(self):
        hooks = self.repo / '.git/hooks'
        hooks.mkdir(exist_ok=True)
        (hooks / 'pre-push').write_text('local hook')
        self.guard('install', ok=False)
        self.assertEqual((hooks / 'pre-push').read_text(), 'local hook')
        self.assertFalse((hooks / 'pre-commit').exists())
        self.git('config', '--local', 'core.hooksPath', 'custom-hooks')
        self.guard('install', ok=False)
        self.assertEqual(self.git('config', 'core.hooksPath'), b'custom-hooks')

    def test_missing_inspector_stops_the_push(self):
        self.guard('install')
        (self.repo / 'tools/privacy_guard.py').unlink()
        self.git('push', '-q', 'fixture', 'main', ok=False)

    def test_actual_inspector_on_temporary_git_repo(self):
        shutil.copy(ROOT / 'tools/privacy_guard.py', self.repo / 'tools')
        (self.repo / 'tools/privacy_reviewed.json').write_text('{}')
        self.guard('install')
        self.guard('history')
        sample = 'ghp_' + 'X' * 36
        self.stage(sample)
        self.git('commit', '-qm', 'bad token', ok=False)
        self.assertIn(b'key or access token', self.stderr)
        self.assertIn(sha256(sample.encode()).hexdigest()[:12].encode(), self.stderr)
        self.assertNotIn(sample.encode(), self.stderr)
        self.stage('clean')
        self.git('commit', '--allow-empty', '-qm', 'ghp_' + 'Y' * 36)
        self.git('push', '-q', 'fixture', 'main', ok=False)
        self.assertNotIn(b'Y' * 36, self.stderr)
