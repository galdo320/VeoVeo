"""Administrator-only password recovery from DSM Container Manager.

The command runs interactively inside the web container. There is no HTTP
reset route or token. Only the dedicated package user or the container's
administrator can talk to the local socket on the web-only private mount.
"""
import getpass
import json
import os
from pathlib import Path
import socket
import socketserver
import stat
import struct
import sys
import threading
import warnings

CONSOLE = Path('/private/setup/console.sock')
LIMIT = 4096


def start(path, handler):
    """Use the package's private directories, outside all web roots."""
    path.parent.mkdir(mode=0o700, exist_ok=True)
    parent = path.parent.lstat()
    if parent.st_mode != stat.S_IFDIR | 0o700 or parent.st_uid != os.geteuid():
        raise PermissionError('Private directory unavailable')
    try:
        old = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(old.st_mode) or old.st_uid != os.geteuid():
            raise PermissionError('Unexpected private socket')
        path.unlink()
    server = PrivateServer(str(path), handler)
    try:
        os.chmod(path, 0o600)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    except Exception:
        server.server_close()
        raise
    return server


class PrivateServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        # Do not include request data or nested exceptions in logs.
        pass


def peer_allowed(conn, *, server_uid=None):
    if not hasattr(socket, 'SO_PEERCRED'):
        return False
    pid, uid, _ = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return pid > 0 and (uid == server_uid if server_uid is not None else uid in (0, os.geteuid()))


class Console(socketserver.StreamRequestHandler):
    timeout = 10

    def handle(self):
        if not peer_allowed(self.request):
            return
        raw = self.rfile.readline(LIMIT + 1)
        if not raw.endswith(b'\n') or len(raw) > LIMIT:
            return
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {'password', 'confirm'}:
            return
        from . import api, common as C
        try:
            result = api.console_reset(data)
            self.wfile.write(json.dumps(result).encode() + b'\n')
        finally:
            C.close_db()


def prompt(path):
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise PermissionError('Interactive terminal required')
    print('VeoVeo · DSM / Container Manager')
    print('Reset the VeoVeo administrator password. All viewers will be signed out.')
    print('Se cerrarán las sesiones y se anularán las passkeys y el archivo de recuperación.')
    print('Cameras, recordings and DSM credentials are unchanged.')
    if input('Type RESET to continue / Escribe RESET para continuar: ') != 'RESET':
        return False
    with warnings.catch_warnings():
        # Never accept the fallback to an echoed password.
        warnings.simplefilter('error', getpass.GetPassWarning)
        first = getpass.getpass('New VeoVeo password / Nueva contraseña (12–256): ')
        second = getpass.getpass('Confirm / Confirmar: ')
    if first != second or len(first.strip()) < 12 or len(first) > 256 or not first.isprintable():
        print('Password invalid or mismatch / Contraseña inválida o distinta.')
        return False
    data = json.dumps({'password': first, 'confirm': second}, ensure_ascii=False).encode()
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(15)
        conn.connect(str(path))
        if not peer_allowed(conn, server_uid=path.parent.lstat().st_uid):
            return False
        conn.sendall(data + b'\n')
        with conn.makefile('rb') as reader:
            result = json.loads(reader.readline(512))
    if result.get('ok') is not True:
        print('No change / Sin cambios. Check the password and recorder status.')
        return False
    print('VeoVeo user / Usuario:', result['user'])
    print('Sign in again and save a new recovery file.')
    print('Vuelve a entrar y descarga un nuevo archivo de recuperación.')
    return True


if __name__ == '__main__':
    try:
        if len(sys.argv) == 1 and prompt(CONSOLE):
            sys.exit(0)
    except (OSError, ValueError, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print('Recovery not confirmed. Use a private interactive terminal in the DSM web container.')
    sys.exit(1)
