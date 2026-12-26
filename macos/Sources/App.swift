import SwiftUI
import AppKit
import WebKit

@MainActor final class RecorderDelegate: NSObject, NSApplicationDelegate {
    private var ending = false
    func applicationDidFinishLaunching(_ note: Notification) {
        if Recorder.automatedTrial {
            NSApp.activate(ignoringOtherApps:true)
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        let dvr = Recorder.shared
        if ending { return .terminateLater }
        if !dvr.running && !dvr.stopping { return .terminateNow }
        if dvr.running && !dvr.trial && !dvr.stopping && !dvr.needsSetup {
            let alert=NSAlert()
            alert.messageText=vv("¿Detener el grabador y salir?","Stop the recorder and quit?")
            alert.informativeText=vv("La grabación en esta Mac se detendrá hasta que vuelvas a abrir el grabador. Para seguir grabando, cierra solo la ventana.",
                                     "Recording on this Mac will stop until you start the recorder again. To keep recording, close just the window.")
            alert.addButton(withTitle:vv("Seguir grabando","Keep recording"))
            alert.addButton(withTitle:vv("Detener y salir","Stop and quit"))
            guard alert.runModal() == .alertSecondButtonReturn else { return .terminateCancel }
        }
        ending=true
        Task {
            if !dvr.stopping { await dvr.stop() }
            while dvr.stopping { try? await Task.sleep(nanoseconds:100_000_000) }
            app.reply(toApplicationShouldTerminate:true)
        }
        return .terminateLater
    }
}

private struct TrialReport: View {
    let result: TrialResult
    let close: ()->Void

    private func row(_ name: String, _ value: String) -> some View {
        HStack { Text(name).foregroundStyle(.secondary); Spacer(); Text(value).monospacedDigit() }
    }
    var body: some View {
        VStack(alignment:.leading,spacing:16) {
            Image(systemName: result.success ? "checkmark.circle.fill" : "exclamationmark.circle")
                .font(.largeTitle).foregroundColor(result.success ? .mint : .orange)
            Text(result.success ? vv("Las 4 señales pasaron la prueba","All 4 streams passed")
                 : result.videoPassed ? vv("Video listo. Revisa Gemma","Video ready. Check Gemma")
                 : vv("Prueba incompleta","Test incomplete")).font(.title2.bold())
            Text("\(result.architecture) · \(result.memoryGiB) GB · 2688 × 1520").foregroundStyle(.secondary)
            if !result.error.isEmpty { Text(result.error).fixedSize(horizontal:false,vertical:true) }
            Divider()
            row(vv("Cámaras con audio","Cameras with audio"),"\(result.audio.filter{$0>100}.count) / 4")
            row(vv("Grabaciones con audio","Recordings with audio"),"\(result.files) / 4")
            if let ms = result.first.max(), ms>0 {
                row(vv("Última cámara en abrir","Last camera ready"),String(format:"%.2f s",Double(ms)/1000))
            }
            if let fps = result.fps.min() { row(vv("En vivo · mínimo","Live · lowest"),"\(fps) fps") }
            if let fps = result.playback.min() { row(vv("Reproducción · mínimo","Playback · lowest"),"\(fps) fps") }
            if let model=result.model {
                row("Gemma 4 \(model.label)", result.caption?.description ?? vv("Sin confirmar","Not verified"))
            }
            Divider()
            Text(vv("Prueba breve a 20 cuadros por segundo con audio de prueba silenciado. El rendimiento con tus cámaras depende de la red y de otras tareas.",
                    "Short test at 20 fps with muted test audio. Performance with your cameras depends on your network and other tasks.") + " " +
                (result.model == nil ? vv("Esta prueba no usó Gemma.","This test did not use Gemma.") :
                 vv("Gemma se probó con una imagen de muestra.","Gemma was tested with a sample image.")))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
            Button(vv("Volver al inicio","Back to home"),action:close).keyboardShortcut(.defaultAction).controlSize(.large)
        }.padding(30).frame(width:454).surface()
    }
}

@MainActor private struct Dashboard: View {
    @ObservedObject var panel: Panel
    @ObservedObject private var dvr=Recorder.shared
    @State private var remote:URL?
    @State private var store=WKWebsiteDataStore.nonPersistent()
    @State private var local=false
    @State private var asking=false
    @State private var autoStarted=false
    private var active:URL? { local ? dvr.localURL : remote }
    private var panelTitle:String {
        if dvr.trial { return vv("Prueba de esta Mac","Test this Mac") }
        if local { return vv("Esta Mac","This Mac") }
        return remote?.isFileURL == true ? vv("Demostración","Demo") : vv("Otro grabador","Other recorder")
    }

    private func launch(_ test:Bool, _ model:TrialModel? = nil) {
        Task {
            if !dvr.running { await dvr.start(test:test, model:model) }
            if dvr.localURL != nil { local=true }
        }
    }
    private func back(stop:Bool=false) {
        panel.detach()
        local=false
        remote=nil
        store = .nonPersistent()
        if dvr.trial || stop { Task { await dvr.stop() } }
    }
    private func open(_ url:URL) {
        local=false
        store = .nonPersistent()
        remote=url
    }

    @ViewBuilder private var content: some View {
        if let report=dvr.trialResult {
            TrialReport(result:report) { dvr.trialResult=nil; back() }
        } else if local && dvr.needsSetup {
            NewAccount(recorder:dvr) { back(stop:true) }
        } else if let url=active {
            Viewer(url:url,data:local ? dvr.webData : store,panel:panel)
                .id(url).allowsHitTesting(!dvr.trial)
            if !panel.error.isEmpty {
                VStack(spacing:16) {
                    Text(panel.error)
                    Button(vv("Volver al inicio","Back to home")) { back() }
                }.padding(26).surface()
            }
        } else {
            Home(recorder:dvr,start:launch,visit:open)
        }
    }

    var body: some View {
        ZStack {
            Color(red:0.024,green:0.052,blue:0.087)
            content
        }.frame(minWidth:880,idealWidth:1296,minHeight:600,idealHeight:790)
        .navigationTitle(active==nil ? "VeoVeo" : "VeoVeo · "+panelTitle)
        .toolbar {
            ToolbarItem(placement:.navigation) {
                if active != nil && !(local && dvr.needsSetup) {
                    Button { back() } label: {
                        Label(dvr.trial ? vv("Cancelar","Cancel") : vv("Inicio","Home"),
                              systemImage:dvr.trial ? "xmark.circle" : "house")
                    }.disabled(dvr.stopping)
                }
            }
            ToolbarItemGroup {
                if dvr.trial && !panel.progress.isEmpty {
                    Text(panel.progress).font(.headline).monospacedDigit()
                } else if dvr.running && !dvr.trial && !dvr.needsSetup {
                    Button { NSWorkspace.shared.open(dvr.home) } label: {
                        Label(vv("Carpeta del grabador","Recorder folder"),systemImage:"folder")
                    }.help(vv("Abrir carpeta del grabador","Open recorder folder"))
                    Button { asking=true } label: {
                        Label(vv("Detener grabador de esta Mac","Stop this Mac’s recorder"),systemImage:"stop.circle")
                    }.help(vv("Detener grabador de esta Mac","Stop this Mac’s recorder"))
                     .disabled(dvr.stopping)
                }
            }
        }
        .alert(vv("¿Detener el grabador de esta Mac?","Stop recording on this Mac?"),isPresented:$asking) {
            Button(vv("Cancelar","Cancel"),role:.cancel) {}
            Button(vv("Detener","Stop"),role:.destructive) {
                if local { back(stop:true) } else { Task { await dvr.stop() } }
            }
        } message: {
            Text(vv("Se guardará lo grabado hasta ahora. Para volver a grabar, abre el grabador desde Inicio.",
                    "Existing recordings will be kept. To start recording again, open the recorder from Home."))
        }
        .onDisappear { if !Recorder.automatedTrial { back() } }
        .task {
            if Recorder.automatedTrial && !autoStarted {
                autoStarted=true
                let model = TrialModel.allCases.first { CommandLine.arguments.contains("--"+$0.label) }
                launch(true,model)
                try? await Task.sleep(nanoseconds:model == nil ? 128_000_000_000 : 250_000_000_000)
                if !Task.isCancelled && dvr.trial && dvr.trialResult == nil {
                    panel.detach()
                    await dvr.stop()
                    dvr.finishTrial(TrialResult(error:"Trial timed out"))
                }
            }
        }.preferredColorScheme(.dark)
    }
}

@main struct VeoVeoApp: App {
    @NSApplicationDelegateAdaptor(RecorderDelegate.self) private var delegate
    @StateObject private var panel=Panel()
    var body: some Scene {
        WindowGroup { Dashboard(panel:panel) }
        .commands {
            CommandGroup(replacing:.newItem) {}
            CommandMenu(vv("Ir a","Go")) {
                ForEach(SectionKey.allCases, id:\.self) { item in
                    Button { panel.show(item) } label: { Label(item.label, systemImage:item.icon) }
                        .keyboardShortcut(item == .settings ? "," : KeyEquivalent(Character(String((SectionKey.allCases.firstIndex(of:item) ?? 0)+1))))
                        .disabled(!panel.connected || Recorder.shared.trial)
                }
            }
        }
    }
}
