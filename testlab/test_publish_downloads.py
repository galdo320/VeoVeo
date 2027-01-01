"""Release pages must be simple for people and invisible to the signed updater."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nvr import release_feed
from tools import publish_downloads as downloads


class Downloads(unittest.TestCase):
    def setUp(self):
        self.files = downloads.installers()
        self.hashes = {name: sha256(name.encode()).hexdigest() for _, name, _, _ in self.files}
        self.commit = 'a' * 40
        self.draft = {
            'draft': True, 'prerelease': True, 'tag_name': downloads.TAG, 'id': 123,
            'target_commitish': self.commit, 'name': downloads.TITLE, 'body': downloads.page(),
            'assets': [dict(name=alias, label=downloads.asset_label(name, downloads.VERSION),
                            state='uploaded', digest='sha256:' + self.hashes[name])
                       for _, name, alias, _ in self.files],
        }

    def test_three_platforms_sorted_and_clickable(self):
        self.assertEqual([row[0] for row in self.files], ['Synology', 'Mac', 'Windows'])
        page = downloads.page()
        self.assertEqual(page.count('/releases/download/'), 3)
        for _, original, alias, _ in self.files:
            self.assertIn('/' + downloads.TAG + '/' + alias + ')', page)
            self.assertTrue(alias.startswith('VeoVeo-' + downloads.VERSION + '-'))
            self.assertIn('[' + downloads.asset_label(original, downloads.VERSION) + ']', page)
        self.assertNotIn('Nas' + 'Cam', page)
        self.assertIn('Settings → Updates', page)
        self.assertIn('not been notarized', page)

    def test_homepage_and_installation_links_follow_the_release(self):
        root = downloads.gate.ROOT
        homepage = (root / 'README.md').read_text(encoding='utf-8')
        self.assertNotRegex(homepage, r'\b\d+\.\d+\.\d+\b')
        self.assertIn(f']({downloads.URL}/releases)', homepage)
        self.assertNotIn('/releases/download/', homepage)
        pages = {
            name: (root / name).read_text(encoding='utf-8')
            for name in ('docs/INSTALL.md', 'docs/DESKTOP.md', 'docs/SYNOLOGY-PACKAGE.md', 'macos/README.md')
        }
        expected = {}
        for platform, name, alias, _ in self.files:
            label = downloads.asset_label(name, downloads.VERSION).split(' - ', 1)[1]
            self.assertIn(label, homepage)
            expected[platform] = f'{downloads.URL}/releases/download/{downloads.TAG}/{alias}'
            self.assertIn(expected[platform], pages['docs/INSTALL.md'])
        for guide, platform in (('docs/SYNOLOGY-PACKAGE.md', 'Synology'),
                                ('docs/DESKTOP.md', 'Windows'), ('macos/README.md', 'Mac')):
            self.assertIn(expected[platform], pages[guide])
        for page in pages.values():
            for link in re.findall(r'\]\((https://[^)]+/releases/download/[^)]+)\)', page):
                if '-downloads/' in link:
                    self.assertIn(link, expected.values())
                else:
                    self.assertTrue(link.startswith(f'{downloads.URL}/releases/download/{downloads.SOURCE}/'))

    def test_installer_tag_cannot_replace_a_recorder_update(self):
        live = dict(self.draft, draft=False)
        for preview in (True, False):
            self.assertIsNone(release_feed._candidate(live, preview))
        self.assertEqual(release_feed._candidate(dict(live, tag_name=downloads.SOURCE), True),
                         downloads.VERSION)

    def test_published_source_may_have_additional_technical_files(self):
        source = dict(self.draft, tag_name=downloads.SOURCE, draft=False)
        source['assets'] = [dict(row, name=src) for row, (_, src, _, _) in zip(
            self.draft['assets'], self.files)] + [{'name': 'SHA256SUMS.txt'}]
        downloads.check_files(source, self.hashes, aliases=False)
        source['assets'][1]['digest'] = 'sha256:' + '0' * 64
        with self.assertRaises(downloads.gate.Blocked):
            downloads.check_files(source, self.hashes, aliases=False)

    def test_rejects_ambiguous_or_mismatched_downloads(self):
        downloads.check_page(self.draft, self.commit, self.hashes, draft=True)
        for mutate in (
            lambda d: d.update(draft=False), lambda d: d.update(prerelease=False),
            lambda d: d.update(target_commitish='b' * 40), lambda d: d.update(body='Changed'),
            lambda d: d['assets'].pop(), lambda d: d['assets'].append({'name': 'extra'}),
            lambda d: d['assets'].append(d['assets'][0]),
            lambda d: d['assets'][0].update(label='Wrong'),
            lambda d: d['assets'][0].update(state='new'),
            lambda d: d['assets'][1].update(digest='sha256:' + '0' * 64),
        ):
            entry = deepcopy(self.draft)
            mutate(entry)
            with self.assertRaises(downloads.gate.Blocked):
                downloads.check_page(entry, self.commit, self.hashes, draft=True)

    def test_only_reviewed_draft_can_be_published(self):
        invalid = deepcopy(self.draft)
        invalid['assets'].append({'name': 'extra'})
        with patch.object(downloads, 'check_source', return_value=self.commit), \
             patch.object(downloads, 'api', side_effect=[{'id': 2}, [], [invalid]]), \
             patch.object(downloads.gate, '_run', return_value=b'') as run:
            with self.assertRaises(downloads.gate.Blocked):
                downloads.publish(Path('.'), self.hashes)
            self.assertFalse(any('PATCH' in call.args for call in run.call_args_list))

    def test_never_reuses_a_tag(self):
        with patch.object(downloads, 'check_source', return_value=self.commit), \
             patch.object(downloads, 'api', return_value={'id': 2}), \
             patch.object(downloads.gate, '_run', return_value=b'existing') as run:
            with self.assertRaises(downloads.gate.Blocked):
                downloads.publish(Path('.'), self.hashes)
            self.assertEqual(len(run.call_args_list), 1)

    def test_publishes_exactly_three_files_without_changing_stable(self):
        published = dict(self.draft, draft=False)
        responses = [{'id': 2}, [], [self.draft], {'sha': self.commit}, {'id': 2}]
        with patch.object(downloads, 'check_source', return_value=self.commit), \
             patch.object(downloads, 'api', side_effect=responses), \
             patch.object(downloads.gate, '_run', side_effect=[b'', b'', json.dumps(published).encode()]) as run, \
             patch('builtins.print'):
            downloads.publish(Path('.'), self.hashes)
            create = run.call_args_list[1].args
            self.assertIn('--draft', create)
            self.assertIn('--latest=false', create)
            self.assertIn('--prerelease', create)
            self.assertEqual(create[create.index('--target') + 1], self.commit)
            self.assertEqual([s.split('#')[0] for s in create if '#' in s], [r[2] for r in self.files])
            self.assertIn('make_latest=false', run.call_args_list[2].args)

    def test_offline_inspection_checks_original_archives_and_pinned_key(self):
        with TemporaryDirectory() as tmp:
            assets, stage = Path(tmp) / 'assets', Path(tmp) / 'stage'
            assets.mkdir()
            stage.mkdir()
            for _, src, _, _ in self.files:
                (assets / src).write_bytes(src.encode())
            key = f'VeoVeo-App-{downloads.VERSION}.pub.pem'
            (assets / key).write_bytes(b'wrong key')
            with patch.object(downloads.gate, 'check_assets') as scan, \
                 patch.object(downloads.gate, '_run') as run:
                with self.assertRaises(downloads.gate.Blocked):
                    downloads.prepare(assets, stage)
                self.assertEqual([p.name for p in scan.call_args.args[0][1:]], list(self.hashes))
                run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
