#!/usr/bin/env python3
"""Minimal RTSP camera simulator (test lab only — not part of the NVR).

Serves looping H.264 Annex-B files over RTSP/TCP (interleaved RTP), the way an
IP camera does:  rtsp://host:port/1520p  and  rtsp://host:port/360p

Supports several concurrent clients, an optional per-camera session limit
(to reproduce cameras that only allow N RTSP clients) and an "outage" switch
so we can test that the recorder reconnects and that the gap is recorded.

Control: send a line to the control port (default rtsp_port+1000):
    outage <seconds>   drop all clients and refuse connections
    clients            report current client count
"""
import base64, os, random, socket, socketserver, struct, sys, threading, time

MTU = 1400


def parse_annexb(path):
    with open(path, 'rb') as source:
        data = source.read()
    nals, i, n = [], 0, len(data)
    starts = []
    while i < n - 3:
        if data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 1:
            starts.append((i + 3, 3 if i == 0 or data[i - 1] != 0 else 4))
            i += 3
        else:
            i += 1
    for idx, (s, _) in enumerate(starts):
        e = starts[idx + 1][0] - 3 if idx + 1 < len(starts) else n
        while e > s and data[e - 1] == 0:
            e -= 1
        nals.append(data[s:e])
    # group NALs into access units (one VCL NAL closes an AU)
    aus, cur, sps, pps = [], [], None, None
    for nal in nals:
        t = nal[0] & 0x1F
        if t == 7:
            sps = nal
        elif t == 8:
            pps = nal
        cur.append(nal)
        if t in (1, 5):
            aus.append({'nals': cur, 'key': any((x[0] & 0x1F) == 5 for x in cur)})
            cur = []
    return aus, sps, pps


class Stream:
    def __init__(self, path, fps):
        self.aus, self.sps, self.pps = parse_annexb(path)
        self.fps = fps
        self.tick = int(90000 / fps)

    def sdp(self, control):
        profile = self.sps[1:4].hex()
        return (
            'm=video 0 RTP/AVP 96\r\n'
            'a=rtpmap:96 H264/90000\r\n'
            'a=fmtp:96 packetization-mode=1;profile-level-id=%s;sprop-parameter-sets=%s,%s\r\n'
            'a=control:%s\r\n' % (profile, base64.b64encode(self.sps).decode(),
                                  base64.b64encode(self.pps).decode(), control))


class Cam:
    def __init__(self, streams, max_clients):
        self.streams = streams          # {'1520p': Stream, ...}
        self.max_clients = max_clients
        self.clients = 0
        self.lock = threading.Lock()
        self.outage_until = 0.0


def rtp_packets(au, seq, ts, ssrc):
    out = []
    for nal in au['nals']:
        if len(nal) <= MTU:
            hdr = struct.pack('!BBHII', 0x80, 96, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc)
            out.append((hdr + nal, False))
            seq += 1
        else:
            ind = (nal[0] & 0xE0) | 28
            typ = nal[0] & 0x1F
            body, first = nal[1:], True
            while body:
                chunk, body = body[:MTU - 2], body[MTU - 2:]
                fu = ((0x80 if first else 0) | (0x40 if not body else 0) | typ)
                hdr = struct.pack('!BBHII', 0x80, 96, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc)
                out.append((hdr + bytes([ind, fu]) + chunk, False))
                first = False
                seq += 1
    if out:  # marker bit on last packet of the access unit
        pkt, _ = out[-1]
        out[-1] = (pkt[:1] + bytes([pkt[1] | 0x80]) + pkt[2:], True)
    return out, seq


class Handler(socketserver.StreamRequestHandler):
    timeout = 60

    def reply(self, code, cseq, extra='', body=''):
        text = 'RTSP/1.0 %s\r\nCSeq: %s\r\n%s' % (code, cseq, extra)
        if body:
            text += 'Content-Type: application/sdp\r\nContent-Length: %d\r\n\r\n%s' % (len(body.encode()), body)
        else:
            text += '\r\n'
        self.wfile.write(text.encode())
        self.wfile.flush()

    def handle(self):
        cam = self.server.cam
        if time.time() < cam.outage_until:
            return
        with cam.lock:
            if cam.clients >= cam.max_clients:
                sys.stderr.write('[fakecam] refused: session limit %d reached\n' % cam.max_clients)
                return
            cam.clients += 1
        try:
            self.session = '%08X' % random.getrandbits(32)
            self.stream = None
            self.playing = False
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                req = line.decode('latin1').strip().split()
                if len(req) < 2:
                    continue
                method, url = req[0], req[1]
                headers = {}
                while True:
                    h = self.rfile.readline().decode('latin1').strip()
                    if not h:
                        break
                    k, _, v = h.partition(':')
                    headers[k.lower()] = v.strip()
                if 'content-length' in headers:
                    self.rfile.read(int(headers['content-length']))
                cseq = headers.get('cseq', '0')
                path = url.split('://')[-1].split('/', 1)[-1].split('/')[0]
                if method == 'OPTIONS':
                    self.reply('200 OK', cseq, 'Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER\r\n')
                elif method == 'DESCRIBE':
                    st = cam.streams.get(path)
                    if not st:
                        self.reply('404 Not Found', cseq)
                        continue
                    sdp = ('v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=fakecam\r\nc=IN IP4 0.0.0.0\r\nt=0 0\r\n'
                           'a=control:*\r\n' + st.sdp('streamid=0'))
                    self.reply('200 OK', cseq, 'Content-Base: %s/\r\n' % url, sdp)
                elif method == 'SETUP':
                    tr = headers.get('transport', '')
                    if 'TCP' not in tr:
                        self.reply('461 Unsupported Transport', cseq)
                        continue
                    self.stream = cam.streams.get(path) or list(cam.streams.values())[0]
                    self.reply('200 OK', cseq, 'Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\nSession: %s;timeout=60\r\n' % self.session)
                elif method == 'PLAY':
                    self.reply('200 OK', cseq, 'Session: %s\r\nRTP-Info: url=%s/streamid=0;seq=1;rtptime=0\r\n' % (self.session, url.rstrip('/')))
                    self.pump()
                    break
                elif method == 'TEARDOWN':
                    self.reply('200 OK', cseq, 'Session: %s\r\n' % self.session)
                    break
                else:
                    self.reply('200 OK', cseq, 'Session: %s\r\n' % self.session)
        except (BrokenPipeError, ConnectionResetError, socket.timeout, OSError):
            pass
        finally:
            with cam.lock:
                cam.clients -= 1

    def pump(self):
        """Send RTP over the interleaved TCP channel in real time, looping forever."""
        cam, st = self.server.cam, self.stream
        n = len(st.aus)
        start = time.time()
        i = int((start - self.server.epoch) * st.fps) % n
        while not st.aus[i % n]['key']:      # join at a keyframe
            i += 1
        seq, ssrc, sent = random.getrandbits(16), random.getrandbits(32), 0
        t0 = time.time()
        sock = self.request
        sock.settimeout(10)
        while True:
            if time.time() < cam.outage_until:
                raise OSError('outage')
            au = st.aus[i % n]
            ts = int(sent * st.tick)
            pkts, seq = rtp_packets(au, seq, ts, ssrc)
            for pkt, _ in pkts:
                sock.sendall(b'$\x00' + struct.pack('!H', len(pkt)) + pkt)
            sent += 1
            i += 1
            due = t0 + sent / st.fps
            time.sleep(max(0, due - time.time()))


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def control_loop(cam, port):
    srv = socketserver.ThreadingTCPServer(('127.0.0.1', port), None)
    srv.server_close()
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('127.0.0.1', port))
    s.listen(5)
    while True:
        c, _ = s.accept()
        try:
            cmd = c.recv(100).decode().strip().split()
            if cmd and cmd[0] == 'outage':
                secs = float(cmd[1]) if len(cmd) > 1 else 30
                cam.outage_until = time.time() + secs
                c.send(b'outage %.0fs\n' % secs)
            elif cmd and cmd[0] == 'clients':
                c.send(b'%d\n' % cam.clients)
        except Exception:
            pass
        c.close()


if __name__ == '__main__':
    port = int(sys.argv[1])
    main_file, sub_file = sys.argv[2], sys.argv[3]
    max_clients = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    cam = Cam({'1520p': Stream(main_file, 15), '360p': Stream(sub_file, 8)}, max_clients)
    srv = Server(('127.0.0.1', port), Handler)
    srv.cam = cam
    srv.epoch = time.time()
    threading.Thread(target=control_loop, args=(cam, port + 1000), daemon=True).start()
    sys.stderr.write('[fakecam] rtsp://127.0.0.1:%d/1520p (max %d clients)\n' % (port, max_clients))
    srv.serve_forever()
