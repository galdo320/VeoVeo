"""Keep the LAN check ahead of Docker's address translation on DSM.

Only the edge process sees a host network. Both sides use a dedicated
in-memory Unix datagram directory. The media service stays on loopback.
"""
from collections import deque
import errno
import ipaddress
import os
import selectors
import socket
import struct
import sys
import time

ENDPOINT = struct.Struct('!4sH')
LIMIT = 64
IDLE = 90
BURST = 64
QUEUE_LIMIT = 2048
BYTE_LIMIT = 3 * 1024 * 1024
MAX_WAIT = 0.16
TRANSIENT = (errno.EAGAIN, errno.EWOULDBLOCK, errno.ENOBUFS)
PRIVATE = tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


def permitted(ip, network):
    return ip in network and (network.prefixlen >= 31 or ip not in (network.network_address, network.broadcast_address))


def configured():
    host = ipaddress.ip_address(os.environ['VEO_LAN_IP'])
    network = ipaddress.ip_network(os.environ['VEO_LAN_CIDR'])
    if host.version != 4 or not any(network.subnet_of(n) for n in PRIVATE) or not permitted(host, network):
        raise ValueError('Expected a private IPv4 LAN and matching address')
    return str(host), network


def receive_buffer(sock):
    # The host may cap this request. Never modify host-wide settings.
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
    except OSError:
        pass


class Link:
    def __init__(self, edge, address, network, folder='/link', port=8189):
        self.edge, self.network, self.port = edge, network, port
        self.peers = {}
        self.queue = deque()
        self.queued_bytes = 0
        self.drops = self.delayed = self.forwarded = 0
        self.report = 0
        self.next_send = 0
        self.high_water = 0
        self.poll = selectors.DefaultSelector()
        self.paths = [os.path.join(folder, name) for name in ('media.sock', 'edge.sock')]
        self.local = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.local.setblocking(False)
        try:
            os.unlink(self.paths[edge])
        except FileNotFoundError:
            pass
        self.local.bind(self.paths[edge])
        self.poll.register(self.local, selectors.EVENT_READ)
        if edge:
            self.lan = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            receive_buffer(self.lan)
            self.lan.bind((address, port))
            self.lan.setblocking(False)
            self.poll.register(self.lan, selectors.EVENT_READ)
        self.sweep = 0

    def remote(self, key, now):
        if key not in self.peers:
            if len(self.peers) >= LIMIT:
                return
            conn = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                receive_buffer(conn)
                conn.setblocking(False)
                conn.connect(('127.0.0.1', self.port))
                self.poll.register(conn, selectors.EVENT_READ, key)
            except OSError:
                conn.close()
                raise
        else:
            conn = self.peers[key][0]
        self.peers[key] = (conn, now)
        return conn

    def transmit(self, frame):
        try:
            self.local.sendto(frame, self.paths[not self.edge])
            self.forwarded += 1
        except OSError as exc:
            if exc.errno in TRANSIENT:
                return False
            self.drops += 1
        return True

    def forward(self, frame, now):
        # A single keyframe can arrive in hundreds of packets. If the Unix
        # socket is temporarily full, preserve order and still service ICE.
        if not self.queue and self.transmit(frame):
            return
        self.enqueue(frame, now)

    def enqueue(self, frame, now):
        if len(self.queue) >= QUEUE_LIMIT or self.queued_bytes + len(frame) > BYTE_LIMIT:
            self.drops += 1
            return
        self.delayed += 1
        self.queue.append((now + MAX_WAIT, frame))
        self.queued_bytes += len(frame)

    def flush(self, now):
        if now < self.next_send:
            return
        batch = BURST if self.edge else 16
        sent = 0
        for _ in range(min(batch, len(self.queue))):
            expiry, frame = self.queue[0]
            if now >= expiry:
                self.drops += 1
            elif not self.transmit(frame):
                break
            else:
                sent += 1
            self.queue.popleft()
            self.queued_bytes -= len(frame)
        if not self.edge and sent == batch:
            # Space large intra frames over several scheduler ticks on a NAS.
            self.next_send = now + .00075

    def drain(self, item, now):
        # Drain the UDP socket first, before processing individual packets.
        # The loopback publisher can deliver an entire keyframe in under 1 ms.
        read = item.fileobj.recv
        batch = []
        size = 0
        try:
            while len(batch) < 512 and size < BYTE_LIMIT:
                data = read(65535)
                batch.append(data)
                size += len(data)
        except BlockingIOError:
            pass
        except OSError:
            self.drops += 1
        self.high_water = max(self.high_water, len(batch))
        for data in batch:
            self.enqueue(item.data + data, now)

    def socket_drops(self):
        # Only count our own loopback sockets. Never log addresses or ports.
        try:
            own = {str(os.fstat(sock.fileno()).st_ino) for sock, _ in self.peers.values()}
            with open('/proc/net/udp', encoding='ascii') as table:
                return sum(int(row[-1]) for row in map(str.split, table)
                           if len(row) >= 13 and row[9] in own)
        except (OSError, ValueError):
            return None

    def handle(self, item, now):
        sock = item.fileobj
        if sock is self.local:
            data, path = sock.recvfrom(65535)
            if path != self.paths[not self.edge] or len(data) <= ENDPOINT.size:
                return
            raw, port = ENDPOINT.unpack_from(data)
            ip = ipaddress.IPv4Address(raw)
            if not port or not permitted(ip, self.network):
                return
            if self.edge:
                self.lan.sendto(data[ENDPOINT.size:], (str(ip), port))
            else:
                conn = self.remote(data[:ENDPOINT.size], now)
                if conn:
                    conn.send(data[ENDPOINT.size:])
        elif self.edge:
            data, (host, port) = sock.recvfrom(65535)
            ip = ipaddress.IPv4Address(host)
            if port and data and permitted(ip, self.network):
                self.forward(ENDPOINT.pack(ip.packed, port) + data, now)

    def step(self, wait=1):
        events = self.poll.select(min(wait, .001) if self.queue else wait)
        now = time.monotonic()
        if not self.edge and now >= self.sweep:
            self.sweep = now + 1
            for key, (conn, seen) in list(self.peers.items()):
                if now - seen >= IDLE:
                    self.poll.unregister(conn)
                    conn.close()
                    del self.peers[key]
        for item, _ in events:
            if item.fileobj.fileno() < 0:
                continue
            if item.data is not None:
                self.drain(item, now)
                continue
            for _ in range(BURST):
                try:
                    self.handle(item, now)
                except BlockingIOError:
                    break
                except OSError:
                    self.drops += 1
                    break
        self.flush(time.monotonic())
        if now >= self.report and (self.delayed or self.drops):
            print('VeoVeo packets sent=%d queued=%d dropped=%d peak=%d socket_drops=%s' %
                  (self.forwarded, self.delayed, self.drops, self.high_water,
                   self.socket_drops() if not self.edge else '-'))
            self.report = now + 15
            self.high_water = 0
            self.forwarded = self.delayed = self.drops = 0

    def close(self):
        for item in list(self.poll.get_map().values()):
            item.fileobj.close()
        self.poll.close()
        try:
            os.unlink(self.paths[self.edge])
        except FileNotFoundError:
            pass


if __name__ == '__main__':
    if sys.argv[1:] not in (['edge'], ['media']):
        raise SystemExit('Select edge or media')
    os.umask(0o077)
    link = Link(sys.argv[1] == 'edge', *configured())
    print('VeoVeo LAN link ready (paced)', sys.argv[1])
    try:
        while True:
            link.step()
    finally:
        link.close()
