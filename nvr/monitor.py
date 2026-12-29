"""Display preferences and local recorder alarm transitions. All instants are UTC ms."""
from datetime import datetime
import threading
import time
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from . import common as C

SWITCHES = ('alert_offline', 'alert_recording', 'alert_repeated', 'alert_storage',
            'allow_fallback')


def zone(value):
    if not isinstance(value, str) or len(value) > 96 or not value or value.startswith(('posix/', 'right/')):
        raise ValueError('Choose an IANA time zone.')
    try:
        return ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError('Choose an IANA time zone.') from None


def preferences():
    values = C.clock.settings()
    override = C.setting('display_zone', '')
    if override:
        try:
            tz = zone(override)
            values.update(timezone=override, utc_offset_seconds=int(datetime.now(tz).utcoffset().total_seconds()))
        except ValueError:
            override = ''
    values.update(display_zone=override, host_zone=C.clock.NAME, home_name=C.setting('home_name', ''),
                  time_format=C.setting('time_format', '12'), alert_delay=int(C.setting('alert_delay', '30')))
    values.update({k: C.setting(k, '0' if k == 'allow_fallback' else '1') == '1' for k in SWITCHES})
    return values


def apply_settings(data):
    if 'home_name' in data:
        value = data['home_name']
        if (not isinstance(value, str) or len(value) > 48 or
                any(unicodedata.category(ch) in ('Cc', 'Cs', 'Zl', 'Zp') or
                    unicodedata.bidirectional(ch) in ('LRE', 'RLE', 'LRO', 'RLO', 'PDF', 'LRI', 'RLI', 'FSI', 'PDI')
                    for ch in value)):
            raise ValueError('Use a single line of up to 48 characters for the home name.')
        name = unicodedata.normalize('NFC', value.strip())
        if name and not any(unicodedata.category(ch)[0] in 'LNPS' for ch in name):
            raise ValueError('Enter a visible home name or leave the field empty.')
        C.set_setting('home_name', name)
    if 'time_format' in data:
        if data['time_format'] not in ('12', '24'):
            raise ValueError('Choose a 12 or 24 hour clock.')
        C.set_setting('time_format', data['time_format'])
    if 'display_zone' in data:
        value = data['display_zone']
        if value != '':
            zone(value)
        C.set_setting('display_zone', value)
    if 'alert_delay' in data:
        delay = data['alert_delay']
        if type(delay) is not int or not 5 <= delay <= 3600:
            raise ValueError('Use an alert delay of 5 to 3600 seconds.')
        C.set_setting('alert_delay', delay)
    for key in SWITCHES:
        if key in data:
            if type(data[key]) is not bool:
                raise ValueError('Choose an on or off setting.')
            C.set_setting(key, int(data[key]))


def start_of_day(prefs):
    if prefs['display_zone']:
        now = datetime.now(zone(prefs['display_zone']))
        return int(now.replace(hour=0, minute=0, second=0, microsecond=0, fold=0).timestamp() * 1000)
    return int(time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1)) * 1000)


def filename(cam, stamp):
    prefs = preferences()
    tz = zone(prefs['display_zone']) if prefs['display_zone'] else None
    date = datetime.fromtimestamp(stamp / 1000, tz)
    clock = '%I-%M-%S-%p' if prefs['time_format'] == '12' else '%H-%M-%S'
    return f'{cam}-{date.strftime("%Y-%m-%d_" + clock)}-{stamp}.mp4'


class AlarmMonitor:
    """The web service samples even with no browser open. No external notifications."""
    def __init__(self):
        self.pending = {}
        self.active = {}
        self.previous = {}

    def sample(self, cameras, volume, prefs, now):
        issues = {}
        def flag(kind, cam='', name='Storage'):
            if prefs.get('alert_' + kind):
                issues[kind, cam] = {'kind': kind, 'cam': cam, 'name': name}
        if not volume['available'] or volume.get('status') in ('low','blocked','stale'):
            flag('storage')
        samples = {}
        for c in cameras:
            cid = c['id']
            if not c.get('enabled', True):
                continue
            if c['status'] in ('offline', 'reconnecting'):
                flag('offline', cid, c['name'])
            if c['recording_enabled'] and not c['recording']:
                flag('recording', cid, c['name'])
            count = c['diagnostics'].get('reconnects', 0)
            history = self.previous.get(cid, [])
            history = [(ts,n) for ts,n in history if ts >= now-600000 and n <= count]
            if not history or history[-1][1] != count or now-history[-1][0] >= 15000:
                history.append((now, count))
            samples[cid] = history
            if count - history[0][1] >= 3:
                flag('repeated', cid, c['name'])
        self.previous = samples
        self.pending = {k:self.pending.get(k, now) for k in issues}
        active = {k:{**v, 'since_ms': self.pending[k]} for k,v in issues.items()
                  if now - self.pending[k] >= prefs['alert_delay'] * 1000}
        for key in active.keys() - self.active.keys():
            C.log(active[key]['name'], 'Recorder alert', key[0], 'warn')
        for key in self.active.keys() - active.keys():
            C.log(self.active[key]['name'], 'Recorder alert cleared', key[0])
        self.active = active


alarms = AlarmMonitor()


def start(camera_states, storage):
    def loop():
        while True:
            try:
                alarms.sample(camera_states(), storage.usage(), preferences(), C.now_ms())
            except Exception as err:
                C.log('web', 'Could not check system status', type(err).__name__, 'warn')
            time.sleep(5)
    threading.Thread(target=loop, name='alarm-monitor', daemon=True).start()
