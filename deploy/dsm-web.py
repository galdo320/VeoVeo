"""Keep the recovery file private to the web process on DSM."""
import os
from pathlib import Path
import stat


def prepare(root):
    target = Path(root) / 'setup'
    try:
        target.mkdir(mode=0o700)
    except FileExistsError:
        pass
    # Package storage is private. The authenticated web application
    # exports a recovery file, so it never needs the DSM user's identity.
    current = target.lstat()
    if (not stat.S_ISDIR(current.st_mode) or current.st_uid != os.geteuid()
            or stat.S_IMODE(current.st_mode) != 0o700):
        raise PermissionError('Check the existing private setup directory.')


if __name__ == '__main__':
    prepare('/private')
    os.execvp('python3', ['python3', '-B', '-m', 'nvr.supervisor', 'web'])
