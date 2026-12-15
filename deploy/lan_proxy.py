"""Integrated IPv4 LAN bridge for the local MediaMTX WebRTC listener."""
from ipaddress import IPv4Address, IPv4Interface, ip_network
import os
import selectors
import socket
import time

LISTEN = ('0.0.0.0', 18189)
MEDIA_PORT = 8189
MAX_PEERS = 64
IDLE_SECONDS = 90
PRIVATE = tuple(map(ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def unicast(ip, net):
    return ip in net and (net.prefixlen >= 31 or ip not in (net.network_address, net.broadcast_address))


def lan_networks():
    """Accept a single connected LAN or the loopback-only desktop mapping."""
    host = os.environ.get('VEO_LAN_IP', '')
    value = os.environ.get('VEO_LAN_CIDR', '')
    # Docker Desktop can translate the host peer to a VM-side private
    # address. This mode requires a port published only on 127.0.0.1.
    if host == '127.0.0.1' and value == 'loopback':
        return (ip_network('127.0.0.0/8'), *PRIVATE)
    if value.partition('/')[2].isdigit():
        try:
            net = IPv4Interface(value).network
            if any(net.subnet_of(block) for block in PRIVATE) and unicast(IPv4Address(host), net):
                return (net,)
        except ValueError:
            pass
    raise ValueError('Set VEO_LAN_IP and a matching VEO_LAN_CIDR.')


class Relay:
    def __init__(self):
        self.networks = lan_networks()
        self.peers = {}
        self.sweep = 0
        self.events = selectors.DefaultSelector()
        self.front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.front.setblocking(False)
        self.front.bind(LISTEN)
        self.events.register(self.front, selectors.EVENT_READ)

    def _client(self, now):
        packet, peer = self.front.recvfrom(65535)
        if peer in self.peers:
            conn = self.peers[peer][0]
        else:
            ip = IPv4Address(peer[0])
            if not peer[1] or len(self.peers) >= MAX_PEERS or not any(unicast(ip, n) for n in self.networks):
                return
            conn = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                conn.setblocking(False)
                conn.connect(('127.0.0.1', MEDIA_PORT))
                self.events.register(conn, selectors.EVENT_READ, peer)
            except OSError:
                conn.close()
                return
        # Only the client refreshes the lease. Media from an abandoned stream
        # must not keep its socket alive.
        self.peers[peer] = (conn, now)
        conn.send(packet)

    def step(self, timeout=1):
        ready = self.events.select(timeout)
        now = time.monotonic()
        if now >= self.sweep:
            self.sweep = now + 1
            for peer, (conn, seen) in list(self.peers.items()):
                if now - seen >= IDLE_SECONDS:
                    self.events.unregister(conn)
                    conn.close()
                    del self.peers[peer]
        for key, _ in ready:
            try:
                if key.fileobj is self.front:
                    self._client(now)
                elif key.fileobj.fileno() >= 0:
                    self.front.sendto(key.fileobj.recv(65535), key.data)
            except OSError:
                # Drop a datagram on backpressure or a local service restart.
                continue

    def close(self):
        self.events.close()
        self.front.close()
        for conn, _ in self.peers.values():
            conn.close()
        self.peers.clear()


if __name__ == '__main__':
    try:
        relay = Relay()
        try:
            while True:
                relay.step()
        finally:
            relay.close()
    except (ValueError, OSError):
        raise SystemExit('LAN relay unavailable. Check VEO_LAN_IP, VEO_LAN_CIDR and the listener.') from None
