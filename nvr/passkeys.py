"""Short-lived WebAuthn ceremonies for the Synology owner's HTTPS origin."""
import base64
from collections import OrderedDict
import json
import os
import re
import secrets
import sqlite3
import subprocess
import time

from . import common as C, first_run, tailnet


# In-memory only. Registration requires a fresh password check and the same
# signed-in session at completion. Login discloses no user or credential IDs.
pending = OrderedDict()
MAX_KEYS = 10
FLOW = '__Host-vvChallenge'
TTL = 120


def helper(payload):
    path, pin = tailnet.node.helper()
    if not tailnet.verified(path, pin):
        raise ValueError('Component unavailable')
    output = subprocess.run([str(path), '--passkeys'], input=json.dumps(payload).encode(),
                            cwd=path.parent, timeout=6, check=True, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin'}).stdout
    return json.loads(output)


def record():
    data = C.setting(first_run.PASSKEYS)
    if not data:
        return {'handle': base64.b64encode(os.urandom(32)).decode(), 'keys': []}
    return json.loads(data)


def save(data):
    C.set_setting(first_run.PASSKEYS, json.dumps(data, separators=(',', ':')))


def _identity(h, owner):
    session = h._session(verify=True)
    if session and session['user'] == owner:
        return session


def _public(key):
    return {k: key[k] for k in ('name', 'ref', 'created', 'host')}


def serve(h):
    """Called only on the private TLS ingress. Never trust forwarded headers."""
    from . import api
    def fail(status=400, code='verification'):
        return h.send_json({'ok': False, 'code': code}, status)

    def reject():
        h.close_connection = True
        return fail(403)

    host = tailnet.node.secure_host() if h.via_tls else None
    if (not host or h.headers.get('Host') != host or h.headers.get('Origin') != 'https://' + host
            or h.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin'
            or h.headers.get('Content-Type', '').partition(';')[0].strip() != 'application/json'
            or not re.fullmatch(r'[0-9]{1,5}', h.headers.get('Content-Length', ''))
            or not 0 < int(h.headers['Content-Length']) <= 32768):
        return reject()
    data = h.body_json()
    op = data.get('action')
    if op not in ('list', 'remove', 'register', 'login', 'register-finish', 'login-finish'):
        return fail()
    if not api._login_slots.acquire(blocking=False):
        return fail(429, 'busy')
    try:
        with api._account_lock:
            owner = first_run.administrator()
            epoch = api._session_epoch
            session = None
            if not op.startswith('login'):
                session = _identity(h, owner)
                if not session:
                    return fail(403, 'session')
            state = record()
            if op == 'list':
                return h.send_json({'keys': [_public(k) for k in state['keys']]})
            snapshot = C.setting(first_run.PASSKEYS)
            current = [k['credential'] for k in state['keys'] if k['host'] == host]
            payload = dict(op=op, user=owner, host=host, handle=state['handle'], keys=current)
            if op.endswith('-finish'):
                match = re.search(r'(?:^|;\s*)' + FLOW + r'=([A-Za-z0-9_-]{43})(?:$|;)', h.headers.get('Cookie', ''))
                flow = pending.pop(match[1], None) if match else None
                if (not flow or flow['until'] <= time.monotonic() or flow['action'] + '-finish' != op
                        or flow['session'] is not session or flow['epoch'] != epoch or flow['host'] != host
                        or not isinstance(data.get('credential'), dict)):
                    return fail(400, 'expired')
                payload.update(session=flow['ceremony'], response=data['credential'])
                if op == 'register-finish':
                    payload['handle'] = flow['handle']
                    if state['keys'] and state['handle'] != flow['handle']:
                        return fail()
                    state['handle'] = flow['handle']
        if op in ('remove', 'register'):
            password = data.get('current')
            row = C.db().execute('SELECT * FROM users WHERE name=?', (owner,)).fetchone()
            start = time.monotonic()
            valid = (row and isinstance(password, str) and 0 < len(password) <= 256 and
                     C.check_password(password, row['hash'], row['salt']))
            time.sleep(max(0, 0.35 - (time.monotonic() - start)))
            if not valid:
                return fail(400, 'current')
            if op == 'register':
                name = data.get('name')
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48 or not name.isprintable():
                    return fail(400, 'name')
                if len(state['keys']) >= MAX_KEYS:
                    return fail(409, 'limit')
        result = None if op == 'remove' else helper(payload)
        with api._account_lock:
            if (epoch != api._session_epoch or host != tailnet.node.secure_host()
                    or snapshot != C.setting(first_run.PASSKEYS)
                    or (session and _identity(h, owner) is not session)):
                return fail(409, 'expired')
            if op == 'remove':
                items = [k for k in state['keys'] if k['ref'] != data.get('ref')]
                if len(items) == len(state['keys']) or api._active_changes:
                    return fail(409)
                state['keys'] = items
                with C.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    save(state)
                    db.execute('DELETE FROM sessions')
                return h.account_changed('Passkey removed')
            if op in ('register', 'login'):
                now = time.monotonic()
                while pending and (next(iter(pending.values()))['until'] <= now or len(pending) >= 64):
                    pending.popitem(last=False)
                key = secrets.token_urlsafe(32)
                pending[key] = dict(session=session, host=host, until=now+TTL, epoch=epoch, action=op,
                                    ceremony=result['session'], handle=state['handle'],
                                    name=name.strip() if op == 'register' else '')
                return h.send_json(result['options'], headers={
                    'Set-Cookie': f'{FLOW}={key}; Path=/; Max-Age={TTL}; HttpOnly; Secure; SameSite=Strict'})
            identity = result['id']
            if op == 'register-finish':
                if len(state['keys']) >= MAX_KEYS or any(k['id'] == identity for k in current):
                    return fail(409, 'limit')
                state['keys'].append(dict(credential=result, created=C.now_ms(), name=flow['name'],
                                          host=host, ref=secrets.token_urlsafe(18)))
                save(state)
                C.log('web', 'Passkey registered')
                return h.send_json({'ok': True})
            for stored in current:
                if stored['id'] == identity:
                    stored.update(result)
                    save(state)
                    return h.sign_in(owner)
            return fail()
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError, subprocess.SubprocessError):
        return fail()
    finally:
        api._login_slots.release()
