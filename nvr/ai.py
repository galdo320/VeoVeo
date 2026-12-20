"""Optional local event analysis. Only the dashboard owns the worker lifecycle."""
import base64
import json
import math
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import unicodedata

from . import ai_assets as assets, common as C, protection

LABELS = {'person': ('person',), 'vehicle': ('car','truck','bus','bicycle','motorcycle'),
          'animal': ('cat','dog','bird','horse','sheep','cow','bear')}
SUPPORTED = frozenset(label for group in LABELS.values() for label in group)
SCHEMA = """
CREATE TABLE IF NOT EXISTS event_ai (
  event_id INTEGER PRIMARY KEY, labels TEXT, matches TEXT, description TEXT,
  person INTEGER, vehicle INTEGER, animal INTEGER);
CREATE TRIGGER IF NOT EXISTS remove_event_ai AFTER DELETE ON events
BEGIN DELETE FROM event_ai WHERE event_id=OLD.id; END;
"""
FLAGS = ('enabled','faces','gemma')


def settings():
    return {k:C.setting('ai_'+k, '0') == '1' for k in FLAGS}


def people():
    # Keep biometric records outside the updater's database snapshots.
    try:
        blob = (assets.root() / 'people.bin').read_bytes()
    except FileNotFoundError:
        return {}
    return json.loads(C.decrypt(blob))


def save_people(records):
    folder = assets.root()
    folder.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        f = Path(temp) / 'people.bin'
        f.write_bytes(C.encrypt(json.dumps(records, separators=(',',':'))))
        f.chmod(0o600)
        f.replace(folder / 'people.bin')


def include_results(rows):
    names = None
    result = []
    for r in rows:
        duration = max(0, (r['end_ms'] or r['start_ms']) - r['start_ms'])
        event = {'id':r['id'], 'cam':r['cam'], 'camera':r['name'], 'start_ms':r['start_ms'],
                 'dur':round(duration / 1000, 1), 'clip_ms':min(900000, duration + protection.POST_ROLL_MS),
                 'thumb':bool(r['thumb']), 'protected_until_ms':r['protected_until_ms']}
        if r['labels'] is not None:
            matches = json.loads(r['matches'])
            if matches and names is None:
                try:
                    names = {k:v['name'] for k,v in people().items()}
                except (ValueError, OSError, KeyError):
                    names = {}
            event['ai'] = {'labels':json.loads(r['labels']),
                           'people':[names[k] for k in matches if k in names],
                           'description':r['description']}
        result.append(event)
    return result


def label_filter(label):
    if label in LABELS:
        return ' AND a.' + label + '=1'
    return {'match':" AND a.matches <> '[]'", 'described':" AND a.description <> ''",
            'all':'', '':''}.get(label, ' AND 0')


def launch(mode, **kw):
    env = {**os.environ, 'OPENBLAS_NUM_THREADS':'1', 'OMP_NUM_THREADS':'1', 'MKL_NUM_THREADS':'1'}
    return C.spawn([sys.executable, '-B', '-m', 'nvr.ai_worker', mode], env=env,
                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kw)


def enroll_image(image):
    if not isinstance(image, str) or len(image) > 880000:
        raise ValueError('invalid')
    jpeg = base64.b64decode(image, validate=True)
    if not 12 <= len(jpeg) <= 640 * 1024:
        raise ValueError('invalid')
    with launch('enroll', stdin=subprocess.PIPE) as proc:
        try:
            output = proc.communicate(jpeg, timeout=30)[0]
        except subprocess.TimeoutExpired:
            proc.kill()
            raise ValueError('unavailable') from None
    if proc.returncode:
        raise ValueError('unavailable')
    value = json.loads(output)
    if isinstance(value, str):
        raise ValueError(value)
    if (not isinstance(value, list) or len(value) != 128 or
            not .999 <= math.hypot(*value) <= 1.001):
        raise ValueError('quality')
    return value


class Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.progress = dict(analyzed=0, last_ms=0, status='off')

    def observe(self, proc):
        try:
            with proc.stdout:
                for line in iter(lambda: proc.stdout.readline(1024), b''):
                    if proc is not self.proc:
                        break
                    sample = json.loads(line)
                    if sample['status'] in ('waiting','running','paused','error'):
                        assets.report_invalid(sample.pop('invalid',None))
                        self.progress = sample
        except (OSError, KeyError, ValueError):
            pass
        if self.proc is proc:
            self.progress = dict(self.progress, status='error')

    def start(self):
        if not settings()['enabled']:
            return
        self.progress = dict(analyzed=0, last_ms=0, status='waiting')
        ready = threading.Event()

        def owner():
            # Linux parent-death signalling follows the launching thread.
            # A short-lived HTTP request must not own the worker.
            try:
                proc = launch('run', stdin=subprocess.DEVNULL, start_new_session=True)
                self.proc = proc
            except OSError:
                self.progress['status'] = 'error'
                return
            finally:
                ready.set()
            self.observe(proc)
            proc.wait()

        threading.Thread(target=owner, name='analysis', daemon=True).start()
        ready.wait()

    def stop(self):
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            except ProcessLookupError:
                pass
        self.progress = dict(analyzed=0, last_ms=0, status='off')

    def status(self, local):
        return dict(**settings(), **self.progress, local=local,
                    people=[dict(id=k,name=v['name']) for k,v in people().items()] if local else [],
                    vision_status=assets.status('vision'), gemma_status=assets.status('gemma'))

    def _person(self, data):
        records = people()
        if data['action'] == 'enroll':
            if data.get('consent') is not True:
                raise ValueError('consent')
            if not settings()['faces']:
                raise ValueError('unavailable')
            name = data.get('name')
            if not isinstance(name, str):
                raise ValueError('invalid')
            name = unicodedata.normalize('NFC', name.strip())
            if not 1 <= len(name) <= 40 or not name.isprintable() or len(records) >= 32:
                raise ValueError('invalid')
            if any(v['name'].casefold() == name.casefold() for v in records.values()):
                raise ValueError('duplicate')
            vector = enroll_image(data.get('image'))
            if any(sum(a*b for a,b in zip(vector, v['vector'])) >= .55 for v in records.values()):
                raise ValueError('duplicate')
            records[secrets.token_hex(16)] = dict(name=name, vector=vector)
        else:
            key = data.get('id')
            if not isinstance(key, str) or key not in records:
                raise ValueError('invalid')
            del records[key]
        self.stop()
        try:
            save_people(records)
            if data['action'] == 'forget':
                db = C.db()
                for row in db.execute("SELECT event_id,matches FROM event_ai WHERE instr(matches,?)>0", (key,)).fetchall():
                    keep = [k for k in json.loads(row['matches']) if k != key]
                    db.execute('UPDATE event_ai SET matches=? WHERE event_id=?',(json.dumps(keep),row['event_id']))
        finally:
            self.start()

    def change(self, data):
        if not self.lock.acquire(False):
            raise ValueError('busy')
        try:
            action = data.get('action')
            if action == 'download' and data.get('component') in ('vision','gemma'):
                if assets.status(data['component']) == 'ready':
                    raise ValueError('invalid')
                assets.download(data['component'])
            elif action == 'settings':
                if (set(data) != set(FLAGS) | {'action'} or any(type(data[k]) is not bool for k in FLAGS)
                        or (not data['enabled'] and (data['gemma'] or data['faces']))):
                    raise ValueError('invalid')
                if ((data['enabled'] and assets.status('vision') != 'ready')
                        or (data['gemma'] and assets.status('gemma') != 'ready')):
                    raise ValueError('unavailable')
                self.stop()
                db = C.db()
                db.execute('BEGIN IMMEDIATE')
                try:
                    for key in FLAGS:
                        C.set_setting('ai_'+key, int(data[key]))
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
                finally:
                    self.start()
            elif action in ('enroll','forget'):
                self._person(data)
            else:
                raise ValueError('invalid')
            return self.status(True)
        finally:
            self.lock.release()


service = Service()
