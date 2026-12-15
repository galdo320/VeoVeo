"""Pass the recorder's current H.264 packets to local WebRTC publishers.

The optional FFmpeg output has its own lossy FIFO. A dedicated thread drains
its pipe even when there is no client. No browser can open the private socket.
"""
import os
import selectors
import socket
import stat
import threading
import time

from . import common as C


def tap_path(cid):
    if not C.SAFE_ID.fullmatch(cid):
        raise ValueError('Invalid camera ID')
    return os.path.join(C.live_dir(cid, 'picture'), 'feed.sock')


def tap_output(fd):
    # Emit PAT and PMT immediately before each video frame. Repeat the H.264
    # parameter sets at IDRs for readers joining an already running camera.
    return ['-bsf:v', 'h264_mp4toannexb,dump_extra=freq=keyframe',
            '-f', 'fifo', '-fifo_format', 'mpegts', '-queue_size', '48',
            '-drop_pkts_on_overflow', '1', '-restart_with_keyframe', '1',
            '-attempt_recovery', '1', '-recover_any_error', '1', '-recovery_wait_time', '1',
            '-format_opts', 'flush_packets=1:mpegts_flags=+pat_pmt_at_frames:pes_payload_size=0:max_interleave_delta=150000',
            'pipe:' + str(fd)]


TS = 188
MAX_PENDING = 1024 * 1024
MAX_READERS = 3  # Publishers are shared. Allow overlap while reconnecting.


def _join_point(data):
    # Fixed FFmpeg TS layout: first video PID 256, PMT PID 4096. Start
    # at the tables just before a random-access video PES, never a P-frame.
    for i in range(2 * TS, len(data), TS):
        if (data[i:i+3] == b'\x47\x41\x00' and data[i+3] & 32 and data[i+4]
                and data[i+5] & 64 and data[i-2*TS:i-2*TS+3] == b'\x47\x40\x00'
                and data[i-TS:i-TS+3] == b'\x47\x50\x00'):
            return data[i-2*TS:]
    return None


class LiveTap:
    @classmethod
    def open(cls, cid):
        tap = cls()
        try:
            tap.path = tap_path(cid)
            folder = os.path.dirname(tap.path)
            os.makedirs(folder, exist_ok=True)
            if os.path.islink(folder) or os.path.islink(os.path.dirname(folder)):
                return None
            # Recorder ownership is exclusive. Recover only a leftover
            # socket, never replace an unrelated file or symlink.
            if os.path.lexists(tap.path):
                if not stat.S_ISSOCK(os.lstat(tap.path).st_mode):
                    return None
                os.unlink(tap.path)
            tap.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            tap.listener.bind(tap.path)
            tap.identity = os.lstat(tap.path)
            os.chmod(tap.path, 0o600)
            tap.listener.listen(MAX_READERS)
            tap.listener.setblocking(False)
            tap.read_fd, tap.write_fd = os.pipe()
            os.set_blocking(tap.read_fd, False)
            tap.poll = selectors.DefaultSelector()
            tap.poll.register(tap.read_fd, selectors.EVENT_READ)
            tap.poll.register(tap.listener, selectors.EVENT_READ)
            tap.thread = threading.Thread(target=tap.run, name='tap-' + cid, daemon=True)
            tap.thread.start()
            return tap
        except (OSError, ValueError, RuntimeError):
            tap.close()
            return None

    def __init__(self):
        self.path = self.identity = self.listener = self.poll = self.thread = None
        self.read_fd = self.write_fd = None
        self.stopping = threading.Event()
        self.clients = {}
        self.tail = self.tables = b''

    def handed_off(self):
        if self.write_fd is not None:
            os.close(self.write_fd)
            self.write_fd = None

    def close(self):
        self.stopping.set()
        self.handed_off()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1)
        for client in list(self.clients):
            self.drop(client)
        if self.poll:
            self.poll.close()
        if self.read_fd is not None:
            os.close(self.read_fd)
            self.read_fd = None
        if self.listener:
            self.listener.close()
        try:
            if self.identity and os.path.samestat(self.identity, os.lstat(self.path)):
                os.unlink(self.path)
        except OSError:
            pass

    def drop(self, client):
        self.clients.pop(client, None)
        self.poll.unregister(client)
        client.close()

    def accept(self):
        try:
            client, _ = self.listener.accept()
        except BlockingIOError:
            return
        if len(self.clients) >= MAX_READERS:
            client.close()
            return
        try:
            client.setblocking(False)
            self.poll.register(client, selectors.EVENT_READ)
            self.clients[client] = None
        except OSError:
            client.close()

    def send(self, client, data=b''):
        pending = self.clients[client]
        if pending:
            buf, deadline = pending
            if len(buf) + len(data) > MAX_PENDING or time.monotonic() > deadline:
                self.drop(client)
                return
            buf.extend(data)
        else:
            buf, deadline = bytearray(data), time.monotonic() + .4
        try:
            del buf[:client.send(buf)]
        except BlockingIOError:
            pass
        except OSError:
            self.drop(client)
            return
        if bool(buf) != bool(pending):
            self.poll.modify(client, selectors.EVENT_READ | (selectors.EVENT_WRITE if buf else 0))
        self.clients[client] = (buf, deadline) if buf else ()

    def forward(self, chunk):
        data = self.tail + chunk
        end = len(data) // TS * TS
        self.tail = data[end:]
        if not end:
            return
        data = data[:end]
        start = _join_point(self.tables + data) if None in self.clients.values() else None
        self.tables = (self.tables + data[-2*TS:])[-2*TS:]
        for client, pending in list(self.clients.items()):
            if pending is not None:
                self.send(client, data)
            elif start:
                self.send(client, start)

    def run(self):
        try:
            while not self.stopping.is_set():
                for key, flags in self.poll.select(.1):
                    obj = key.fileobj
                    if obj == self.read_fd:
                        chunk = os.read(obj, 65536)
                        if not chunk:
                            return
                        self.forward(chunk)
                    elif obj is self.listener:
                        self.accept()
                    elif obj in self.clients:
                        if flags & selectors.EVENT_READ:
                            self.drop(obj)  # EOF or unexpected upstream data.
                        elif self.clients[obj]:
                            self.send(obj)
        except OSError:
            # Keep the pipe drained even if the local socket fails.
            self.listener.close()
            for client in list(self.clients):
                self.drop(client)
            while not self.stopping.is_set():
                try:
                    if not os.read(self.read_fd, 65536):
                        return
                except BlockingIOError:
                    self.stopping.wait(.01)
                except OSError:
                    return
