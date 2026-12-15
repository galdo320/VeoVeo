"""Use the host clock and its read-only timezone for recording and display."""
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, TZPATH

HOST_ZONE = Path('/run/nas-localtime')


def identify(data, zone, preferred):
    """Match a TZif file to an IANA name without guessing from UTC offset alone."""
    # A bind mount need not retain the host symlink's zone name. Compare file
    # contents first. DSM and Debian can ship different tzdata revisions.
    for root in map(Path, TZPATH):
        try:
            table = (root / 'zone.tab').read_text()
        except OSError:
            continue
        names = [line.split('\t')[2] for line in table.splitlines() if line and not line.startswith('#')]
        # Several islands can share the identical TZif file. Use the deployment
        # preference before choosing a representative for equivalent data.
        for name in dict.fromkeys([preferred, 'UTC', 'America/Puerto_Rico', *names]):
            if not name or name.startswith('/') or '..' in name:
                continue
            try:
                if (root / name).read_bytes() == data:
                    return name
            except OSError:
                continue
    # Only use the configured fallback if it actually matches the host's
    # current and surrounding seasonal rules and abbreviations.
    try:
        default = ZoneInfo(preferred)
    except (ZoneInfoNotFoundError, ValueError):
        return ''
    year = datetime.now(zone).year
    for y in range(year - 1, year + 2):
        for month in range(1, 13):
            d = datetime(y, month, 15, 12)
            if (zone.utcoffset(d), zone.tzname(d)) != (default.utcoffset(d), default.tzname(d)):
                return ''
    return preferred


def configure(path=HOST_ZONE):
    """Initialize before worker threads and FFmpeg children are started."""
    fallback = os.environ.get('TZ', '')
    try:
        data = path.read_bytes()
        zone = ZoneInfo.from_file(BytesIO(data))
    except (OSError, ValueError, EOFError):
        # Development without Docker can inherit the local OS zone.
        return fallback, 'environment' if fallback else 'system'
    os.environ['TZ'] = ':' + str(path.resolve())
    time.tzset()
    return identify(data, zone, fallback), 'host'


NAME, SOURCE = configure()


def settings():
    return {'timezone': NAME, 'clock_source': SOURCE,
            'utc_offset_seconds': time.localtime().tm_gmtoff}
