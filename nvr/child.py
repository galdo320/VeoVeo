"""Linux worker launcher. Called via a fresh interpreter, never preexec_fn."""
import ctypes
import os
import signal
import sys


def main():
    parent = int(sys.argv[1])
    # Linux PR_SET_PDEATHSIG. Close the race if the parent exited before prctl.
    if ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL, 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'Could not attach child to service')
    if os.getppid() != parent:
        sys.exit(1)
    if os.environ.pop('VEOVEO_USE_WRITER', None) == '1':
        from . import writer_assets
        writer_assets.execute(sys.argv[2:])
        # Do not report a protected session if the verified executable
        # failed to start. The parent retries with the standard writer.
        sys.exit(126)
    os.execvp(sys.argv[2], sys.argv[2:])


if __name__ == '__main__':
    main()
