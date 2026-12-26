import Foundation
import WebKit
import Darwin

private func processArchitecture() -> String {
    #if arch(x86_64)
    var translated: Int32 = 0
    var size = MemoryLayout.size(ofValue: translated)
    if sysctlbyname("sysctl.proc_translated", &translated, &size, nil, 0) == 0, translated == 1 {
        return "Apple silicon · Rosetta (x86_64)"
    }
    return "Intel"
    #else
    return "Apple silicon"
    #endif
}

enum TrialModel: String, Encodable, CaseIterable {
    case compact = "gemma", detailed = "gemma4b"
    var label: String { self == .compact ? "E2B" : "E4B" }
    var files: [String] {
        self == .compact ? ["gemma-4-E2B_q4_0-it.gguf","mmproj-gemma-4-E2B-it-Q8_0.gguf"] :
                           ["gemma-4-E4B_q4_0-it.gguf","gemma-4-E4B-it-mmproj.gguf"]
    }
}

struct TrialCaption: Codable {
    let state: String
    let ms: Int
    var description: String {
        switch state {
        case "passed": return String(format:"%.1f s",Double(ms)/1000)
        case "memory": return vv("Falta memoria libre","Low free memory")
        case "missing": return vv("Revisa la descarga","Check the download")
        case "busy": return vv("Grabación prioritaria","Recording prioritized")
        default: return vv("Sin confirmar","Not verified")
        }
    }
}

struct TrialResult: Encodable {
    var error = ""
    var model: TrialModel?
    var caption: TrialCaption?
    var first = [Int]()
    var fps = [Int]()
    var audio = [Int]()
    var files = 0
    var playback = [Int]()
    var memoryGiB = Int(ProcessInfo.processInfo.physicalMemory >> 30)
    let architecture = processArchitecture()
    var videoPassed: Bool {
        error.isEmpty && first.count==4 && fps.count==4 && audio.count==4 && playback.count==4
            && (first.min() ?? 0) > 0
            && (fps.min() ?? 0) >= 16 && (audio.min() ?? 0) > 100 && files==4
            && (playback.min() ?? 0) >= 12
    }
    var success: Bool { videoPassed && (model == nil || (caption?.state == "passed" && (caption?.ms ?? 0)>0)) }
}

private struct TrialMedia: Decodable {
    let clips: Int
    let playback: Int64
}

private struct Stats: Decodable {
    let recording: Bool
    let past: Bool
    let live: Bool
    let ready: Bool
    let first: [Int]
    let audio: [Int]
    let frames: [Int]
    let elapsed: Double
}

// Observe only the temporary recorder playing our signed test patterns.
// Never inspect a real recorder or forward a frame to a native bridge.
extension Panel {
    private func trialProgress(_ web: WKWebView) async {
        guard Recorder.automatedTrial, Recorder.shared.trial, web === view, web.url == Recorder.shared.localURL else { return }
        // Diagnostics are restricted to the built-in test account. Only counts
        // and test-player states leave the page. Do not dump the DOM or URLs.
        let probe = #"""
        (()=>JSON.stringify({
          signedIn:typeof authenticated!=='undefined' && !!authenticated,
          mac:typeof state!=='undefined' && !!state?.mac_recorder,
          cameras:typeof state!=='undefined' ? state?.cameras?.length : 0,
          visible:document.visibilityState,rtc:!!window.RTCPeerConnection,
          tiles:typeof players==='undefined' ? []:players.map(p=>[
            !!p.c?.recording,p.video?.videoHeight,p.video?.readyState,!!p.ready,
            p.ice?.source==='tap',!!p.audioPackets,p.audioCodec==='Opus',p.video?.__trial,!!p.error,
            p.ice?.source==='recorder',p.ice?.video?.freezeCount,p.recentBufferMs,
            p.ice?.video?.framesDecoded,p.audioPackets,
            !!p.video?.paused,!!p.video?.seeking,Math.round(p.video?.currentTime*10),
            typeof rtcFailures==='undefined' ? null : [
              'Video stalled','Audio stalled','Video ended','WebRTC connection failed',
              'WebRTC session ended','WebRTC disconnected','Audio ended','First frame timeout'
            ].indexOf(rtcFailures.get(p.c.id)?.reason)])
        }))()
        """#
        if let info=try? await web.evaluateJavaScript(probe) as? String {
            FileHandle.standardError.write(Data(("Test state "+info+"\n").utf8))
        }
    }
    private func stats(_ web: WKWebView) async -> Stats? {
        let script = #"""
        (() => {
          if (typeof players === 'undefined' || typeof state === 'undefined' ||
              players.length !== 4 || !state?.mac_recorder ||
              !players.every(p => /^sample[0-3]$/.test(p.c.id))) return '';
          const frames = players.map(p => {
            const v = p.video;
            if(!v) return -1;
            if(!v.requestVideoFrameCallback) {
              const q = v.getVideoPlaybackQuality?.();
              return q ? q.totalVideoFrames - q.droppedVideoFrames : v.webkitDecodedFrameCount || 0;
            }
            if(v.__trial == null) {
              v.__trial = 0;
              const tick = () => {
                if(!v.isConnected) return;
                ++v.__trial;
                v.requestVideoFrameCallback(tick);
              };
              v.requestVideoFrameCallback(tick);
            }
            return v.__trial;
          });
          return JSON.stringify({
            recording:state.cameras.length===4 && state.cameras.every(c=>c.recording),
            past:ui.seek!=null,
            live:players.every(p=>p.audioPackets && p.audioCodec==='Opus' && p.ice?.source==='tap'),
            ready:players.every(p=>p.video?.videoHeight===1520 && p.video.videoWidth===2688 &&
               !p.video.paused && !p.video.seeking && p.video.readyState>=2 && p.ready),
            first:players.map(p=>Math.round(p.firstMs||0)), audio:players.map(p=>p.audioPackets||0),
            frames, elapsed:performance.now()
          });
        })()
        """#
        guard web === view, Recorder.shared.trial, web.url==Recorder.shared.localURL,
              let json = try? await web.evaluateJavaScript(script) as? String else { return nil }
        return try? JSONDecoder().decode(Stats.self,from:Data(json.utf8))
    }

    func measure(_ web: WKWebView) async {
        let dvr=Recorder.shared
        var result=TrialResult(model:dvr.trialModel)
        var start: Stats?
        var playing=false
        var requested=false
        let deadline=ProcessInfo.processInfo.systemUptime + (result.model == nil ? 85 : 210)
        let file=dvr.home.appendingPathComponent("trial.json")
        let captionFile=dvr.home.appendingPathComponent("trial-caption.json")
        var diagnosticAt=0.0
        progress=vv("Conectando 4 cámaras de prueba…","Connecting 4 test cameras…")
        while ProcessInfo.processInfo.systemUptime < deadline {
            try? await Task.sleep(nanoseconds:400_000_000)
            guard !Task.isCancelled, dvr.trial, web === view, web.url==dvr.localURL else { return }
            if Recorder.automatedTrial && ProcessInfo.processInfo.systemUptime >= diagnosticAt {
                diagnosticAt = ProcessInfo.processInfo.systemUptime + 2
                await trialProgress(web)
            }
            guard let s=await stats(web), s.ready, s.recording, playing==s.past, playing || s.live else {
                start=nil
                continue
            }
            guard let b=start else {
                start=s
                if !playing, result.model != nil, !requested {
                    do {
                        try Data().write(to:dvr.home.appendingPathComponent("measure"),options:.atomic)
                        requested=true
                    } catch { result.caption=TrialCaption(state:"error",ms:0) }
                }
                continue
            }
            let duration=(s.elapsed-b.elapsed)/1000
            let goal=playing ? 3.5 : 7.0
            if duration < goal {
                let left=Int(ceil(goal-duration))
                progress=(playing ? vv("Revisando las 4 grabaciones","Checking 4 recordings")
                                  : vv("Midiendo video y audio","Measuring video and audio")) + " · \(left) s"
                continue
            }
            let rates=zip(s.frames,b.frames).map { max(0,Int((Double($0-$1)/duration).rounded())) }
            if playing {
                result.playback=rates
                break
            }
            result.fps=rates
            result.audio=zip(s.audio,b.audio).map { max(0,$0-$1) }
            result.first=s.first
            if let model=result.model, result.caption==nil {
                guard let bytes=try? Data(contentsOf:captionFile),
                      let sample=try? JSONDecoder().decode(TrialCaption.self,from:bytes) else {
                    progress="Gemma \(model.label) · "+vv("Midiendo con 4 cámaras…","Measuring with 4 cameras…")
                    continue
                }
                result.caption=sample
            }
            progress=vv("Verificando archivos de video y audio…","Verifying video and audio files…")
            guard let data=try? Data(contentsOf:file),
                  let media=try? JSONDecoder().decode(TrialMedia.self,from:data) else { continue }
            result.files=media.clips
            guard media.playback>0, dvr.trial, web === view, web.url==dvr.localURL else { continue }
            playing=true
            start=nil
            progress=vv("Abriendo las grabaciones…","Opening the recordings…")
            _ = try? await web.evaluateJavaScript("goTo(\(media.playback),true); void 0")
        }
        guard !Task.isCancelled, dvr.trial else { return }
        if !result.videoPassed {
            result.error=vv("No se confirmaron las cuatro cámaras con fluidez. Mantén la ventana visible y repite la prueba sin otras tareas pesadas.",
                            "We couldn’t verify smooth playback on all four cameras. Keep the window visible and retry without other heavy tasks.")
        }
        progress=vv("Cerrando la prueba…","Finishing test…")
        await dvr.stop()
        dvr.finishTrial(result)
    }
}
