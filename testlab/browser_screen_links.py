"""POSTs must keep the recorder's Origin, including on WebKit in the Mac app."""
from pathlib import Path
import os
import tempfile
import threading
from unittest.mock import patch
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

from nvr import api


class Probe(api.Handler):
    def do_GET(self):
        if self.path == '/':
            return self.send_file(self.server.landing)
        if self.path == '/core.js':
            return self.static(self.path)
        self.send_json({}, 404)

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        self.send_json({'ok': True, 'origin': self.headers.get('Origin')})


def main():
    with tempfile.TemporaryDirectory() as d, patch.object(api.native, 'BUNDLED', True), \
            patch.object(api, 'WEB_DIR', str(Path(__file__).resolve().parents[1] / 'web')), \
            api._LoopbackServer(('127.0.0.1', 0), Probe) as server:
        landing = Path(d) / 'trial.html'
        landing.write_text('<div id="app"></div><dialog id="modal"></dialog><script src="/core.js"></script>')
        server.landing = str(landing)
        base = 'http://127.0.0.1:%d' % server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for headers in ({}, {'Origin': 'null'}, {'Origin': base + '0'}):
                req = urllib.request.Request(base + '/api/test', data=b'{}', headers=headers)
                try:
                    urllib.request.urlopen(req, timeout=3).close()
                except urllib.error.HTTPError as err:
                    assert err.code == 403
                    err.close()
                else:
                    raise AssertionError('Untrusted Origin accepted')
            with sync_playwright() as pw:
                engine = 'WebKit' if os.getenv('VEOVEO_TEST_WEBKIT') else 'Chromium'
                browser = pw.webkit.launch() if engine == 'WebKit' else pw.chromium.launch(channel='chrome')
                page = browser.new_page()
                page.goto(base)
                result = page.evaluate("""async () => {
                    try {
                        return await api('cameras/example/webrtc', {action:'renew', viewer:'example'});
                    } catch (err) {return {ok:false, error:err.message}}
                }""")
                browser.close()
                assert result == {'ok': True, 'origin': base}, (engine, result)
                print(engine, 'viewer renewal preserved the local Origin, unknown origins refused')
        finally:
            server.shutdown()
            thread.join(timeout=3)


if __name__ == '__main__':
    main()
