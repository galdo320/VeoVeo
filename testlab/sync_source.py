"""Closed-loop source clock. Four generated 2688x1520 H.264 cameras with AAC.
An RTP timestamp of zero means a different instant for every sender. Source
pictures and audio are scheduled by one monotonic timebase. No real devices.
"""
import hashlib
import math
import socket
import struct
import subprocess
import threading
import time

from testlab import fakecam

PHASES=(0,3,7,21)
HOST='127.0.0.1'


def make_movie(root,phase,tone):
    w,h=2688,1520
    graph=[f'testsrc2=size=256x144:rate=20,pad={w}:{h}:0:0:color=0x30516e']
    for i in range(12):
        bit='1' if i==0 else f'mod(floor(mod(n+{phase},1200)/{1<<(i-1)}),2)'
        top=f'drawbox=x={i*16}:y=0:w=16:h=16:t=fill:c='
        graph.extend((top+'black',top+f"white:enable='{bit}'"))
        x=2*round((.26+.04*i)*w/2)-40
        for y,flag in ((720,bit),(820,'1-('+bit+')')):
            box=f'drawbox=x={x}:y={y}:w=80:h=80:t=fill:c='
            graph.extend((box+'black', box+f"white:enable='{flag}'"))
    # Keep IDRs distinct near the start of every picture and verify the
    # match keys independently of the recorder's MPEG-TS and MP4 readers.
    video=root/f'{phase}.h264'
    audio=root/f'{phase}.aac'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-filter_threads','1','-f','lavfi','-i',','.join(graph),
                    '-f','lavfi','-i',f'sine=sample_rate=16000:frequency={tone}',
                    '-map','0:v:0','-c:v','libx264','-pix_fmt','yuv420p','-preset','ultrafast','-threads:v','2',
                    '-g','20','-bf','0','-sc_threshold','0','-frames:v','1200','-f','h264',str(video),
                    '-map','1:a:0','-c:a','aac','-b:a','48k','-t','4','-f','adts',str(audio)],check=True,timeout=170)
    stream=fakecam.Stream(video,20)
    stream.phase=phase
    stream.tone=tone
    assert len(stream.aus)==1200
    stream.keys={}
    stream.audio=[]
    for n,unit in enumerate(stream.aus):
        if not unit['key']:continue
        nal=unit['nals'][-1]
        assert len(nal)>=512 and nal[0]&31==5 and n%20==0
        key=hashlib.sha256(nal[:512]).digest()
        assert key not in stream.keys
        stream.keys[key]=(n+phase)%1200
    data=audio.read_bytes()
    while data:
        assert data[0]==255 and data[1]&0xf1==0xf1
        length=(data[3]&3)*2048+data[4]*8+(data[5]>>5)
        assert 7<length<=len(data) and length<1400
        stream.audio.append(data[7:length])
        data=data[length:]
    assert len(stream.keys)==60 and len(stream.audio)>60
    return stream


def interleave(channel,packet):
    return struct.pack('!BBH',36,channel,len(packet))+packet


class SharedTime(fakecam.Handler):
    audio_setup=False
    def reply(self,code,cseq,extra='',body=''):
        if body:
            body+=('m=audio 0 RTP/AVP 97\r\n'
                   'a=rtpmap:97 MPEG4-GENERIC/16000/1\r\n'
                   'a=fmtp:97 streamtype=5;profile-level-id=1;mode=AAC-hbr;config=1408;'
                   'SizeLength=13;IndexLength=3;IndexDeltaLength=3\r\n'
                   'a=control:streamid=1\r\n')
        if 'interleaved=' in extra:
            if self.audio_setup:
                extra=extra.replace('interleaved=0-1','interleaved=2-3')
            self.audio_setup=True
        super().reply(code,cseq,extra,body)

    def pump(self):
        srv=self.server
        stream=self.stream
        self.connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        first=max(0,math.ceil((time.monotonic()-srv.epoch)*20))
        first+=(stream.phase-first)%20
        origin=srv.epoch+first/20
        n=audio=0
        seq=1
        generation=len(srv.opens)+1
        srv.opens.append(first)
        ssrc=1000+100*stream.phase+generation
        while not srv.done.is_set():
            if srv.restart.is_set():
                srv.restart.clear()
                return
            video=n*50<=audio*64
            at=origin+(n*.05 if video else audio*.064)+srv.wire
            # Delay delivery without changing the image, its source clock,
            # RTP sequence, sample order or independent audio cadence.
            if srv.queue_window:
                begin,end,lag=srv.queue_window
                if begin <= at-srv.epoch < end:
                    at+=lag
                    if video:srv.queued+=1
            if srv.done.wait(max(0,at-time.monotonic())):return
            if video:
                absolute=first+n
                unit=stream.aus[(absolute-stream.phase)%1200]
                if unit['key']:
                    srv.idrs.append((absolute,time.monotonic()-at))
                packets,seq=fakecam.rtp_packets(unit,seq,n*4500,ssrc)
                self.connection.sendall(b''.join(interleave(0,p) for p,_ in packets))
                n+=1
            else:
                au=stream.audio[audio%len(stream.audio)]
                hdr=struct.pack('!BBHIIHH',0x80,0xe1,(audio+1)&65535,audio*1024&0xffffffff,
                                ssrc+10000,16,len(au)<<3)
                self.connection.sendall(interleave(2,hdr+au))
                audio+=1


def source(stack,stream,wire):
    server=fakecam.Server((HOST,0),SharedTime)
    stack.callback(server.server_close)
    server.cam=fakecam.Cam({'main':stream},1)
    server.opens=[]
    server.idrs=[]
    server.wire=wire
    server.queue_window=None
    server.queued=0
    server.restart=threading.Event()
    server.done=threading.Event()
    thread=threading.Thread(target=server.serve_forever,args=(.02,),daemon=True)
    thread.start()
    stack.callback(thread.join,2)
    stack.callback(server.shutdown)
    stack.callback(server.done.set)
    return server
