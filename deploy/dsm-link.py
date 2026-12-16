"""Bridge only the selected local network to a private VeoVeo project.

DSM may create containers before it runs postinst. Read the local selection
only on startup. Never publish an all-interface port or rewrite HTTP headers.
"""
import asyncio
from ipaddress import IPv4Address
import os
from pathlib import Path
import re
import sys
import threading

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import media_lan

TCP_LIMIT = 128
IDLE = 120
PORT = 8099


def settings(root=BASE):
    pairs = dict(row.split('=', 1) for row in (root / 'settings').read_text('ascii').splitlines())
    instance = pairs['VV_DSM_INSTANCE']
    if not re.fullmatch('[0-9a-f]{32}', instance):
        raise ValueError('Missing installation ID')
    os.environ['VEO_LAN_IP'] = pairs['VV_DSM_HOST']
    os.environ['VEO_LAN_CIDR'] = pairs['VV_DSM_NETWORK']
    address, net = media_lan.configured()
    if not 16 <= net.prefixlen <= 30:
        raise ValueError('Unsupported network')
    return address, net, instance


async def copy_stream(reader, writer):
    while chunk := await asyncio.wait_for(reader.read(65536), IDLE):
        writer.write(chunk)
        await asyncio.wait_for(writer.drain(), IDLE)
    if writer.can_write_eof():
        writer.write_eof()


class Panel:
    def __init__(self, edge, host, network, instance, folder='/link', port=PORT):
        self.edge = edge
        self.host = host
        self.network = network
        self.instance = instance.encode('ascii')
        self.path = str(Path(folder) / 'panel.sock')
        self.port = port
        self.active = 0

    async def start(self):
        if self.edge:
            return await asyncio.start_server(self.accept, self.host, self.port, limit=65536)
        return await asyncio.start_unix_server(self.accept, self.path, limit=65536)

    async def check(self, incoming, outgoing, client):
        # Match the package instance and make a real request through both
        # halves of the relay. A different recorder's title alone is not enough.
        outgoing.write(b'GET / HTTP/1.0\r\nHost: localhost\r\nX-VeoVeo-Startup: 1\r\nConnection: close\r\n\r\n')
        await outgoing.drain()
        headers = await incoming.readuntil(b'\r\n\r\n')
        if headers.split(b' ', 2)[1:2] != [b'200']:
            return
        await incoming.readuntil(b'<title>VeoVeo</title>')
        body = b'ready-' + self.instance
        client.write(b'HTTP/1.0 200 OK\r\nCache-Control: no-store\r\nConnection: close\r\nContent-Length: '
                     + str(len(body)).encode('ascii') + b'\r\n\r\n' + body)
        await client.drain()

    async def accept(self, reader, client):
        if self.active >= TCP_LIMIT:
            client.close()
            return
        self.active += 1
        upstream = None
        tasks = []
        try:
            if self.edge:
                address = client.get_extra_info('peername')[0]
                if not media_lan.permitted(IPv4Address(address), self.network):
                    return
                incoming, upstream = await asyncio.wait_for(asyncio.open_unix_connection(self.path), 3)
                if address == self.host:
                    first = await asyncio.wait_for(reader.readuntil(b'\n'), 4)
                    if first.startswith(b'GET /.well-known/veoveo/' + self.instance + b' HTTP/1.'):
                        await asyncio.wait_for(self.check(incoming, upstream, client), 3)
                        return
                    upstream.write(first)
            else:
                incoming, upstream = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', self.port), 3)
            tasks = [asyncio.create_task(copy_stream(reader, upstream)),
                     asyncio.create_task(copy_stream(incoming, client))]
            await asyncio.gather(*tasks)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            for task in tasks:
                task.cancel()
            if upstream:
                upstream.close()
            client.close()
            self.active -= 1


async def serve(edge):
    host, network, instance = settings()
    link = media_lan.Link(edge, host, network)
    stopped = threading.Event()
    loop = asyncio.get_running_loop()
    finished = asyncio.Event()

    def media():
        try:
            while not stopped.is_set():
                link.step(.25)
        finally:
            link.close()
            loop.call_soon_threadsafe(finished.set)

    thread = threading.Thread(target=media, daemon=True)
    thread.start()
    try:
        async with await Panel(edge, host, network, instance).start():
            print('VeoVeo local network ready' if edge else 'VeoVeo internal link ready')
            await finished.wait()
            raise RuntimeError('Media link stopped')
    finally:
        stopped.set()
        thread.join(timeout=1)


if __name__ == '__main__':
    if sys.argv[1:] not in (['media'], ['edge']):
        raise SystemExit('Select media or edge')
    os.umask(0o077)
    asyncio.run(serve(sys.argv[1] == 'edge'))
