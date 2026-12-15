"""A preview installation can update without disturbing a stable installation."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from nvr import release_feed as feed, updater

REPO='Example/Recorder'


def release(version, preview=True, draft=False):
    return dict(tag_name='v'+version, prerelease=preview, draft=draft,
                assets=[dict(name=name,state='uploaded') for name in feed.asset_names(version)])


class PreviewChannel(unittest.TestCase):
    def test_numeric_order_and_stable_upgrade(self):
        data = [release('0.9.4'), release('0.7.0', False), release('0.10.0',False), release('1.1.0',draft=True)]
        with patch.dict(os.environ,VEO_CHANNEL='preview'), patch.object(feed,'_fetch',return_value=json.dumps(data).encode()) as fetch:
            self.assertEqual(feed.check(REPO)['version'],'0.10.0')
            self.assertIn('?per_page=30',fetch.call_args.args[0])

    def test_no_fallback_to_incomplete_or_obsolete_release(self):
        invalid = release('0.8.2')
        invalid['assets'].pop()
        with patch.dict(os.environ,VEO_CHANNEL='preview'):
            for data, code in [([release('0.7.0',False)],'no_release'),([invalid,release('0.8.1')],'invalid_release')]:
                with patch.object(feed,'_fetch',return_value=json.dumps(data).encode()), self.assertRaisesRegex(feed.FeedError,code):
                    feed.check(REPO)

    def test_stable_rejects_prereleases(self):
        with patch.dict(os.environ,VEO_CHANNEL='stable'), patch.object(feed,'_fetch',return_value=json.dumps(release('0.9.1')).encode()), self.assertRaises(feed.FeedError):
            feed.check(REPO)

    def test_local_publisher_pinned_on_boot_without_network(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,VEO_CHANNEL='preview', VEO_PUBLISHER=REPO, VEO_KEY_SHA256='4'*64), patch.object(feed,'_fetch') as fetch:
            a=updater.Coordinator(folder)
            self.assertEqual(a.handle({'action':'status'})['repo'], REPO)
            os.environ['VEO_KEY_SHA256']='5'*64
            self.assertEqual(updater.Coordinator(folder).state['fingerprint'],'4'*64)
            fetch.assert_not_called()
