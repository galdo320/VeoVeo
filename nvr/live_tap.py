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


def tap_output(fd, audio=False):
    # A camera and its microphone can have unrelated clocks. Even small
    # differences accumulate behind the TS interleaver. Stamp only this
    # lossy live output, before the FIFO, against a shared local origin.
    # Keep decoding order and the composition offset of B pictures.
    tick = f"max(if(gt(N,0),PREV_OUTDTS+1,0),(time(0)-{int(time.time())})/TB)"
    stamp = f"setts=ts='{tick}'"
    video = stamp + f":pts='{tick}+if(eq(DTS,PTS),0,max(0,PTS-DTS))'"
    # In stream-copy mode FFmpeg 5 can give setts a time base of 1/fps.
    # PREV_OUTDTS+1 would then force a full frame on every packet. A burst
    # or a camera slightly faster than nominal would permanently advance
    # video relative to audio. Pin only this output to the MPEG-TS clock.
    # Emit PAT and PMT immediately before each video frame. Repeat the H.264
    # parameter sets at IDRs for readers joining an already running camera.
    return ['-time_base:v', '1:90000',
            '-bsf:v', 'h264_mp4toannexb,dump_extra=freq=keyframe,' + video,
            *(['-bsf:a', stamp] if audio else []),
            '-max_interleave_delta', '70000',
            '-f', 'fifo', '-fifo_format', 'mpegts', '-queue_size', '48',
            '-drop_pkts_on_overflow', '1', '-restart_with_keyframe', '1',
            '-attempt_recovery', '1', '-recover_any_error', '1', '-recovery_wait_time', '1',
            '-format_opts', 'flush_packets=1:mpegts_flags=+pat_pmt_at_frames:pes_payload_size=0:max_interleave_delta=60000',
            'pipe:' + str(fd)]


TS = 188
MAX_PENDING = 1024 * 1024
MAX_READERS = 3  # Publishers are shared. Allow overlap while reconnecting.
READ_SIZE = 65536
MAX_GOP = MAX_PENDING - READ_SIZE  # Leave room for live data during a join.
MAX_GOP_AGE = 2.5
MAX_GOP_IDLE = .5


def _join_point(data):
    # Fixed FFmpeg TS layout: first video PID 256, PMT PID 4096. Start
    # at the tables for the latest random-access video PES. Use rfind to
    # avoid a Python loop over every packet when there are no viewers.
    i = len(data)
    while (i := data.rfind(b'\x47\x41\x00', 2*TS, i)) >= 0:
        if (i % TS == 0 and data[i+3] & 32 and data[i+4]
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
        self.gop = bytearray()
        self.gop_start = self.gop_end = 0
        self.unsafe_until = 0

    def discontinuity(self):
        # An RTP gap can be reported just before or after the affected PES
        # reaches the FIFO. Only the tap thread mutates its replay buffer.
        # Established readers keep receiving the original bytes.
        self.unsafe_until = time.monotonic() + .5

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
            return
        if self.gop and time.monotonic() >= self.unsafe_until:
            self.send(client, self.gop)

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
        start = _join_point(self.tables + data)
        self.tables = (self.tables + data[-2*TS:])[-2*TS:]
        # Prime a new publisher from the last keyframe so the browser need
        # only wait for the next one. Keep original timestamps and discard
        # an oversized GOP in full. Existing readers always get live data.
        if time.monotonic() < self.unsafe_until:
            self.gop.clear()
            start = None
        if start:
            self.gop_start = self.gop_end = time.monotonic()
            self.gop = bytearray(start) if len(start) <= MAX_GOP else bytearray()
        elif self.gop:
            if len(self.gop) + len(data) > MAX_GOP:
                self.gop.clear()
            else:
                self.gop.extend(data)
                self.gop_end = time.monotonic()
        for client, pending in list(self.clients.items()):
            if pending is not None:
                self.send(client, data)
            elif start:
                self.send(client, start)

    def run(self):
        try:
            while not self.stopping.is_set():
                events = self.poll.select(.1)
                now = time.monotonic()
                if now < self.unsafe_until or now - self.gop_end > MAX_GOP_IDLE or now - self.gop_start > MAX_GOP_AGE:
                    self.gop.clear()
                for key, flags in events:
                    obj = key.fileobj
                    if obj == self.read_fd:
                        chunk = os.read(obj, READ_SIZE)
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
            self.gop.clear()
            self.listener.close()
            for client in list(self.clients):
                self.drop(client)
            while not self.stopping.is_set():
                try:
                    if not os.read(self.read_fd, READ_SIZE):
                        return
                except BlockingIOError:
                    self.stopping.wait(.01)
                except OSError:
                    return
        finally:
            self.gop.clear()
