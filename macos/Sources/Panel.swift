import SwiftUI
import WebKit
import UniformTypeIdentifiers

enum SectionKey: String, CaseIterable {
    case live, recordings, events, cameras, storage, ai, settings
    var label: String {
        switch self {
        case .live: return vv("En vivo","Live view")
        case .recordings: return vv("Grabaciones","Recordings")
        case .events: return vv("Actividad","Activity")
        case .cameras: return vv("Cámaras","Cameras")
        case .storage: return vv("Almacenamiento","Storage")
        case .ai: return vv("IA local","Local AI")
        case .settings: return vv("Ajustes","Settings")
        }
    }
    var icon: String {
        switch self {
        case .live: return "video"
        case .recordings: return "clock.arrow.circlepath"
        case .events: return "waveform.path.ecg"
        case .cameras: return "video.badge.plus"
        case .storage: return "internaldrive"
        case .ai: return "sparkles"
        case .settings: return "gearshape"
        }
    }
}

@MainActor final class Panel: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    private let exports = ExportPanel()
    private(set) weak var view: WKWebView?
    @Published var error = ""
    @Published var progress = ""
    @Published var connected = false
    private var base: URL?
    private var trialTask: Task<Void, Never>?
    func attach(_ web: WKWebView, at url: URL) {
        error = ""
        view = web
        base = url
        connected = false
        web.navigationDelegate = self
        web.uiDelegate = self
        if url.isFileURL { web.loadFileURL(url,allowingReadAccessTo:url) }
        else {
            let initial = Recorder.shared.initialPanelURL(url)
            web.load(URLRequest(url:initial,cachePolicy:.reloadIgnoringLocalCacheData))
        }
    }
    func detach() {
        connected = false
        trialTask?.cancel()
        trialTask = nil
        view?.stopLoading()
        view?.uiDelegate = nil
        view?.navigationDelegate = nil
        view = nil
        base = nil
        progress = ""
    }
    func show(_ page: SectionKey) {
        guard connected, let view, !Recorder.shared.trial else { return }
        // This is a one-way command menu. There is no native message handler
        // through which a remote recorder could reach the local filesystem.
        let command: String
        switch page {
        case .settings: command = "settings()"
        case .ai: command = "if(!demo) openLocalAI()"
        default: command = "navigate('\(page.rawValue)')"
        }
        view.evaluateJavaScript("if (authenticated || demo) { \(command) }", completionHandler:nil)
    }
    func webView(_ web: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = exports
    }
    func webView(_ web: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = exports
    }
    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let base, let target = action.request.url, web === view else { decisionHandler(.cancel); return }
        if base.isFileURL {
            decisionHandler(target.isFileURL && target.standardizedFileURL.path == base.standardizedFileURL.path ? .allow : .cancel)
            return
        }
        let resource = target.scheme == "blob" && action.shouldPerformDownload
            ? URL(string:String(target.absoluteString.dropFirst(5))) : target
        guard let resource, sameRecorder(resource, base) else {
            decisionHandler(.cancel)
            return
        }
        decisionHandler(action.shouldPerformDownload ? .download : .allow)
    }
    func webView(_ web: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard web === view, let base, let target=response.response.url,
              base.isFileURL ? (target.isFileURL && target.standardizedFileURL.path == base.standardizedFileURL.path)
                             : sameRecorder(target, base) else {
            decisionHandler(.cancel)
            return
        }
        if let http=response.response as? HTTPURLResponse, http.statusCode==200,
           http.value(forHTTPHeaderField:"Content-Disposition")?.lowercased().hasPrefix("attachment") == true {
            decisionHandler(.download)
        } else { decisionHandler(.allow) }
    }
    func webView(_ web: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame, web === view, let window=web.window, !Recorder.shared.trial,
              let base, let origin=frame.request.url, sameRecorder(origin, base) else {
            completionHandler(nil)
            return
        }
        let picker=NSOpenPanel()
        picker.message=vv("Elige una foto o el archivo de recuperación para ",
                          "Choose a photo or recovery file for ")+(base.host ?? "VeoVeo")
        picker.canChooseFiles=true
        picker.canChooseDirectories=false
        picker.allowsMultipleSelection=false
        picker.allowedContentTypes=[.plainText, .png, .jpeg, .webP]
        picker.beginSheetModal(for:window) { [weak self, weak web] choice in
            guard choice == .OK, let web, self?.view === web, let page=web.url,
                  sameRecorder(page, base), let file=picker.url else {
                completionHandler(nil)
                return
            }
            completionHandler([file])
        }
    }
    func webView(_ web: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard frame.isMainFrame, let window=web.window, !Recorder.shared.trial else {
            completionHandler(false); return
        }
        let alert=NSAlert()
        alert.messageText=base?.host ?? "VeoVeo"
        alert.informativeText=String(message.prefix(800))
        alert.addButton(withTitle:vv("Cancelar","Cancel"))
        alert.addButton(withTitle:vv("Continuar","Continue"))
        alert.beginSheetModal(for:window) { completionHandler($0 == .alertSecondButtonReturn) }
    }
    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        guard web === view else { return }
        connected = true
        error = ""
        if Recorder.shared.trial && base == Recorder.shared.localURL {
            trialTask?.cancel()
            trialTask = Task { [weak self] in await self?.measure(web) }
        }
    }
    func webView(_ web: WKWebView,didFailProvisionalNavigation navigation: WKNavigation!,withError err: Error) {
        guard web===view, (err as NSError).code != NSURLErrorCancelled else { return }
        error = vv("No se pudo abrir el grabador. Revisa la dirección y la conexión.",
                   "Can’t reach the recorder. Check the address and network.")
    }
    func webViewWebContentProcessDidTerminate(_ web: WKWebView) { if web === view { web.reload() } }
}

struct Viewer: NSViewRepresentable {
    let url: URL
    let data: WKWebsiteDataStore
    let panel: Panel
    func makeNSView(context: Context) -> WKWebView {
        let config=WKWebViewConfiguration()
        config.websiteDataStore=data
        config.mediaTypesRequiringUserActionForPlayback=[]
        if #available(macOS 12.3, *) { config.preferences.isElementFullscreenEnabled = true }
        let web=WKWebView(frame:.zero,configuration:config)
        web.allowsMagnification=true
        web.allowsBackForwardNavigationGestures=false
        panel.attach(web,at:url)
        return web
    }
    func updateNSView(_ v: WKWebView,context: Context) {}
    static func dismantleNSView(_ v: WKWebView, coordinator: ()) {
        v.stopLoading()
        v.loadHTMLString("",baseURL:nil)
    }
}
