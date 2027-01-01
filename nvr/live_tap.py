"""Pass the recorder's current H.264 packets to local WebRTC publishers.

The optional FFmpeg output has its own lossy FIFO. A dedicated thread drains
its pipe even when there is no client. No browser can open the private socket.
"""
from collections import deque
import os
import selectors
import socket
import stat
import struct
import threading
import time

from . import common as C, frame_time


def tap_path(cid):
    if not C.SAFE_ID.fullmatch(cid):
        raise ValueError('Invalid camera ID')
    return os.path.join(C.live_dir(cid, 'picture'), 'feed.sock')


def recovery_path(cid):
    return os.path.join(os.path.dirname(tap_path(cid)), 'heal.sock')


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
    # Mark the end of short video packets so the local demuxer needn't wait
    # for another frame. Large pictures still use an unspecified PES size.
    # This only affects the preview FIFO, never the MP4 muxer.
    return ['-time_base:v', '1:90000',
            '-bsf:v', 'h264_mp4toannexb,dump_extra=freq=keyframe,' + video,
            *(['-bsf:a', stamp] if audio else []),
            '-max_interleave_delta', '10000',
            '-f', 'fifo', '-fifo_format', 'mpegts', '-queue_size', '48',
            '-drop_pkts_on_overflow', '1', '-restart_with_keyframe', '1',
            '-attempt_recovery', '1', '-recover_any_error', '1', '-recovery_wait_time', '1',
            '-format_opts', 'flush_packets=1:mpegts_flags=+pat_pmt_at_frames:pes_payload_size=0:omit_video_pes_length=0:max_interleave_delta=10000',
            'pipe:' + str(fd)]


TS = 188
MAX_PENDING = 1024 * 1024
MAX_READERS = 3  # Publishers are shared. Allow overlap while reconnecting.
READ_SIZE = 65536
MAX_REPAIR_GOP = MAX_PENDING - READ_SIZE
# At 6 Mbit/s, two seconds of video alone can exceed the normal reader
# queue. A new publisher needs the entire clean group to open immediately.
# Reserve room for live bytes while the socket drains. No time limit changes.
MAX_JOIN_PENDING = 2 * MAX_PENDING
MAX_GOP = MAX_JOIN_PENDING - 4 * READ_SIZE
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


def _join_pts(group):
    """Read the first video PTS in a join buffer from our fixed TS muxer."""
    if (len(group) < 3 * TS or group[:3] != b'\x47\x40\x00' or
            group[TS:TS+3] != b'\x47\x50\x00'):
        return None
    # PAT and PMT precede the random-access packet. Its adaptation field
    # usually includes a PCR and can vary in length. Never read past it
    # into a following packet or search untrusted slice data for a PES.
    packet = group[2*TS:3*TS]
    if (packet[:3] != b'\x47\x41\x00' or packet[3] & 0xf0 != 0x30 or
            not packet[4] or not packet[5] & 0x40):
        return None
    pes = packet[5 + packet[4]:]
    if (len(pes) < 14 or pes[:4] != b'\x00\x00\x01\xe0' or pes[6] & 0xc0 != 0x80 or
            not pes[7] & 0x80 or not 5 <= pes[8] <= len(pes)-9):
        return None
    a, b, c, d, e = pes[9:14]
    if a >> 4 != pes[7] >> 6 or not (a & c & e & 1):
        return None
    return ((a & 14) << 29) | (b << 22) | ((c & 254) << 14) | (d << 7) | (e >> 1)


def _reference_span(previous, group, elapsed):
    # The decoder normalizes to the primer's PTS. If the new group
    # arrived in a late burst, wall time between socket reads includes
    # time absent from the stream. Match the actual distance between the two PTSs.
    # Keep the full age of this group and the existing expiry checks.
    a, b = _join_pts(previous), _join_pts(group)
    if a is not None and b is not None:
        span = ((b - a) % (1 << 33)) / 90000
        if 0 < span <= MAX_GOP_AGE and abs(span - elapsed) <= MAX_GOP_IDLE:
            return span
    return elapsed


def _primer(group):
    # Only used by the optional decoder. We need one picture for error
    # concealment, not two seconds of delta frames. This muxer repeats
    # PAT and PMT immediately before every video PES. Match all three
    # headers on TS boundaries (never cut on bytes in the H.264 payload).
    i = 3*TS
    while (i := group.find(b'\x47\x40\x00', i)) >= 0:
        if (i % TS == 0 and group[i+TS:i+TS+3] == b'\x47\x50\x00'
                and group[i+2*TS:i+2*TS+3] == b'\x47\x41\x00'):
            return group[:i]
        i += 1
    return group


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
            tap.open_recovery(cid)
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
        self.joining = set()
        self.tail = self.tables = b''
        self.gop = bytearray()
        self.gop_start = self.gop_end = 0
        self.unsafe_until = 0
        self.recovery = self.recovery_id = self.recovery_reader = None
        self.damaged = self.previous = b''
        self.previous_start = 0
        self.arrivals = deque(maxlen=128)
        self.stamp_prefix = None

    def open_recovery(self, cid):
        # Optional, separate local reader. A regular publisher must never
        # start with a group that crossed a known RTP discontinuity.
        try:
            self.recovery_path = recovery_path(cid)
            if os.path.lexists(self.recovery_path):
                if not stat.S_ISSOCK(os.lstat(self.recovery_path).st_mode):
                    return
                os.unlink(self.recovery_path)
            self.recovery = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.recovery.bind(self.recovery_path)
            self.recovery_id = os.lstat(self.recovery_path)
            os.chmod(self.recovery_path, 0o600)
            self.recovery.listen(1)
            self.recovery.setblocking(False)
            self.poll.register(self.recovery, selectors.EVENT_READ)
        except (OSError, ValueError):
            self.close_recovery()

    def close_recovery(self):
        if self.recovery:
            self.recovery.close()
            self.recovery = None
        try:
            if self.recovery_id and os.path.samestat(self.recovery_id, os.lstat(self.recovery_path)):
                os.unlink(self.recovery_path)
        except OSError:
            pass
        self.recovery_id = None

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
        self.close_recovery()
        try:
            if self.identity and os.path.samestat(self.identity, os.lstat(self.path)):
                os.unlink(self.path)
        except OSError:
            pass

    def drop(self, client):
        self.joining.discard(client)
        if client is self.recovery_reader:
            self.recovery_reader = None
        self.clients.pop(client, None)
        self.poll.unregister(client)
        client.close()

    def accept(self, recovery=False):
        try:
            client, _ = (self.recovery if recovery else self.listener).accept()
        except BlockingIOError:
            return
        except OSError:
            if not recovery:
                raise
            # A problem on the optional socket must not stop the main tap.
            self.poll.unregister(self.recovery)
            self.close_recovery()
            return
        if (self.recovery_reader is not None if recovery else
                len(self.clients) - int(self.recovery_reader is not None) >= MAX_READERS):
            client.close()
            return
        try:
            client.setblocking(False)
            self.poll.register(client, selectors.EVENT_READ)
            self.clients[client] = None
        except OSError:
            client.close()
            return
        if recovery:
            self.recovery_reader = client
            now = time.monotonic()
            group = self.gop or self.damaged
            if (not group or len(group) > MAX_REPAIR_GOP or now - self.gop_end > MAX_GOP_IDLE
                    or now - self.gop_start > MAX_GOP_AGE):
                self.drop(client)
                return
            # Give the software decoder one reference for concealment.
            # The age prefix lets it skip the *display* of all previous frames.
            prev = self.previous if now - self.previous_start <= 2*MAX_GOP_AGE else b''
            age = now - self.gop_start
            if prev:
                age += _reference_span(prev, group, self.gop_start - self.previous_start)
            self.send(client, struct.pack('!I', round(age*1000)) + _primer(prev) + group)
        elif self.gop:
            now = time.monotonic()
            if (now >= self.unsafe_until and now - self.gop_end <= MAX_GOP_IDLE
                    and now - self.gop_start <= MAX_GOP_AGE):
                if len(self.gop) > MAX_REPAIR_GOP:
                    self.joining.add(client)
                self.send(client, self.gop)

    def send(self, client, data=b''):
        pending = self.clients[client]
        recovery = client is self.recovery_reader
        late = False
        if pending:
            buf, deadline, draining = pending
            limit = MAX_PENDING * (2 if recovery else 1)
            if client in self.joining:
                limit = MAX_JOIN_PENDING
            # The poller can wake late with a writable publisher. Only a
            # successful nonblocking write earns a short drain window.
            # Bound it relative to the original deadline, once per queue.
            age = time.monotonic() - deadline
            late = age > 0
            if len(buf) + len(data) > limit or (late and (recovery or draining or age > .25)):
                self.drop(client)
                return
            buf.extend(data)
        else:
            buf = bytearray(data)
            draining = False
            deadline = time.monotonic() + (1.2 if recovery else .4)
        try:
            sent = client.send(buf)
        except BlockingIOError:
            sent = 0
        except OSError:
            self.drop(client)
            return
        if late and not sent:
            self.drop(client)
            return
        if pending and not recovery and not draining and sent:
            draining = True
            deadline += .25
        del buf[:sent]
        if not buf:
            self.joining.discard(client)
        if bool(buf) != bool(pending):
            self.poll.modify(client, selectors.EVENT_READ | (selectors.EVENT_WRITE if buf else 0))
        self.clients[client] = (buf, deadline, draining) if buf else ()

    def remember_picture(self, start, data, now, unsafe):
        # The join buffer is discarded for a high-bitrate or long group.
        # Match the first slice independently. Even split reads only need
        # a bounded prefix, discarded as soon as the digest is available.
        if unsafe:
            self.stamp_prefix = None
            return
        limit = frame_time.PREFIX_BYTES
        if start:
            when, wall = now, C.now_ms()
            head = start[:limit]
        elif self.stamp_prefix:
            when, wall, head = self.stamp_prefix
            if now - when > MAX_GOP_IDLE:
                self.stamp_prefix = None
                return
            head += data[:limit-len(head)]
        else:
            return
        if len(head) < limit:
            self.stamp_prefix = (when, wall, head)
            return
        self.stamp_prefix = None
        key = frame_time.picture_id(head)
        if key:
            self.arrivals.append((key, wall))

    def quarantine(self):
        # Keep the repair decoder's old byte limit, including its one
        # reference picture. A damaged group is never a startup source.
        self.damaged = self.gop if len(self.gop) <= MAX_REPAIR_GOP else b''
        self.gop = bytearray()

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
        now = time.monotonic()
        unsafe = now < self.unsafe_until
        if start or self.stamp_prefix:
            self.remember_picture(start, data, now, unsafe)
        if start:
            previous = self.gop or self.damaged
            self.previous = previous if len(previous) <= MAX_REPAIR_GOP else b''
            self.previous_start = self.gop_start
            self.gop_start = self.gop_end = now
            group = bytearray(start) if len(start) <= MAX_GOP else bytearray()
            self.gop, self.damaged = (bytearray(), group) if unsafe else (group, b'')
        elif self.gop or self.damaged:
            group = self.gop or self.damaged
            limit = MAX_GOP if self.gop else MAX_REPAIR_GOP
            if len(group) + len(data) > limit:
                group.clear()
            else:
                group.extend(data)
                self.gop_end = now
        if unsafe and self.gop:
            self.quarantine()
        for client, pending in list(self.clients.items()):
            if pending is not None:
                self.send(client, data)
            elif start and not unsafe:
                self.send(client, start)

    def run(self):
        try:
            while not self.stopping.is_set():
                events = self.poll.select(.1)
                now = time.monotonic()
                if now - self.gop_end > MAX_GOP_IDLE or now - self.gop_start > MAX_GOP_AGE:
                    self.gop.clear()
                    self.damaged = self.previous = b''
                elif now < self.unsafe_until and self.gop:
                    self.quarantine()
                for key, flags in events:
                    obj = key.fileobj
                    if obj == self.read_fd:
                        chunk = os.read(obj, READ_SIZE)
                        if not chunk:
                            return
                        self.forward(chunk)
                    elif obj is self.listener:
                        self.accept()
                    elif obj is self.recovery:
                        self.accept(recovery=True)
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
            self.previous = self.damaged = b''
