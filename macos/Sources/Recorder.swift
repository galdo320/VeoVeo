import AppKit
import Foundation
import WebKit

private final class DirectRequest: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor final class Recorder: ObservableObject {
    struct Ready: Decodable {
        let port: Int
        let owner: Int32
        let web: Int32
        let setup: Bool
    }
    static let shared = Recorder()
    static let automatedTrial = CommandLine.arguments.contains("--run-trial")
    @Published private(set) var process: Process?
    @Published private(set) var localURL: URL?
    @Published private(set) var needsSetup = false
    @Published private(set) var starting = false
    @Published private(set) var trial = false
    private(set) var trialModel: TrialModel?
    @Published private(set) var stopping = false
    @Published var message = ""
    @Published var trialResult: TrialResult?
    private var generation = UUID()
    private var activity: NSObjectProtocol?
    private var session: URLSession?
    private var disposable: URL?
    private var heartbeat: Task<Void, Never>?
    private var webPID: Int32?
    private var offerAI = false
    private(set) var webData = WKWebsiteDataStore.nonPersistent()
    private let permanent = FileManager.default.urls(for:.applicationSupportDirectory,in:.userDomainMask)[0]
        .appendingPathComponent("VeoVeo DVR",isDirectory:true)
    var home: URL { disposable?.appendingPathComponent("Trial",isDirectory:true) ?? permanent }
    private var trialLibrary: URL {
        if Self.automatedTrial, let directory=ProcessInfo.processInfo.environment["VEO_TEST_MODELS"] {
            return URL(fileURLWithPath:directory, isDirectory:true)
        }
        return permanent.appendingPathComponent("config/local-ai",isDirectory:true)
    }
    func hasModel(_ model: TrialModel) -> Bool {
        model.files.allSatisfy { FileManager.default.isReadableFile(atPath:trialLibrary.appendingPathComponent($0).path) }
    }
    var running: Bool { process?.isRunning == true }
    var failure: String {
        vv("No se pudo iniciar el grabador. Comprueba que haya espacio y que no tengas otra copia abierta.",
           "The recorder couldn’t start. Check free space and close any other copy of VeoVeo.")
    }

    private func readReady(_ child: Process) -> Ready? {
        guard child.isRunning,
              let data = try? Data(contentsOf:home.appendingPathComponent("runtime.json")),
              let r = try? JSONDecoder().decode(Ready.self,from:data), r.owner == child.processIdentifier,
              (1024...65535).contains(r.port) else { return nil }
        return r
    }
    private func endpoint(_ r: Ready) -> URL {
        URL(string:"http://127.0.0.1:\(r.port)/")!
    }
    func start(test: Bool, model: TrialModel? = nil) async {
        guard !starting, !running, !stopping else { return }
        starting = true
        trial = test
        trialModel = test ? model : nil
        trialResult = nil
        message = ""
        webPID = nil
        localURL = nil
        webData = .nonPersistent()
        let id = UUID()
        generation = id
        defer { if generation == id { starting = false } }
        let owner = Process()
        do {
            let fm = FileManager.default
            if test {
                let root = fm.temporaryDirectory.appendingPathComponent("VeoVeo-"+UUID().uuidString,isDirectory:true)
                try fm.createDirectory(at:root,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700])
                disposable = root
            }
            guard let binary = Bundle.main.executableURL?.deletingLastPathComponent()
                .appendingPathComponent("VeoVeoCore"), fm.isExecutableFile(atPath:binary.path) else {
                throw CocoaError(.fileNoSuchFile)
            }
            owner.executableURL = binary
            owner.arguments = [test ? "--trial" : "--home",home.path]
            owner.environment = ["PATH":"/usr/bin:/bin","HOME":NSHomeDirectory(),
                "LANG":"en_US.UTF-8","TZ":TimeZone.current.identifier,"TMPDIR":NSTemporaryDirectory()]
            if test, let model {
                owner.environment?["VEO_TRIAL_MODEL"] = model.rawValue
                owner.environment?["VEO_TRIAL_LIBRARY"] = trialLibrary.path
            }
            owner.standardInput = FileHandle.nullDevice
            owner.standardOutput = FileHandle.nullDevice
            owner.standardError = FileHandle.nullDevice
            try owner.run()
            process = owner
            activity = ProcessInfo.processInfo.beginActivity(options:[.idleSystemSleepDisabled,.automaticTerminationDisabled],
                    reason:vv("Grabación de cámaras","Recording cameras"))
            for _ in 0..<140 {
                guard generation == id else { return }
                if !owner.isRunning { break }
                if let r = readReady(owner) {
                    webPID = r.web
                    localURL = endpoint(r)
                    needsSetup = r.setup
                    if test {
                        guard r.setup, await createAccount(UUID().uuidString) else { break }
                    }
                    guard id == generation else { return }
                    monitor(child: owner, id: id)
                    return
                }
                try? await Task.sleep(nanoseconds:200_000_000)
            }
        } catch {
            if Self.automatedTrial { print("Could not launch", (error as NSError).code) }
        }
        if generation == id {
            let reason = message.isEmpty ? failure : message
            await stop()
            message = reason
            if Recorder.automatedTrial { finishTrial(TrialResult(error:reason)) }
        }
    }

    // The setup secret never enters a URL, web page, log or preference.
    // Only the local process we started may supply a setup file and port.
    func initialPanelURL(_ url: URL) -> URL {
        guard offerAI, url == localURL, !trial else { return url }
        offerAI = false
        return URL(string:"#local-ai", relativeTo:url)?.absoluteURL ?? url
    }

    func createAccount(_ entry: String, configureAI: Bool = false) async -> Bool {
        guard needsSetup, let target=localURL, let owner=process,
              let ready=readReady(owner), ready.web == webPID, endpoint(ready)==target,
              ready.setup, session == nil else { return false }
        let id = generation
        let file = home.appendingPathComponent("setup/VeoVeo-Setup.txt")
        do {
            let meta = try file.resourceValues(forKeys:[.isRegularFileKey,.isSymbolicLinkKey,.fileSizeKey])
            guard meta.isRegularFile == true, meta.isSymbolicLink == false, meta.fileSize == 33 else {
                throw CocoaError(.fileReadCorruptFile)
            }
            let code = try String(contentsOf:file,encoding:.ascii).trimmingCharacters(in:.newlines)
            var request = URLRequest(url:target.appendingPathComponent("api/setup"))
            request.httpMethod = "POST"
            request.setValue("application/json",forHTTPHeaderField:"Content-Type")
            request.setValue(String(target.absoluteString.dropLast()),forHTTPHeaderField:"Origin")
            struct SetupRequest: Encodable {
                let code, password, confirm: String
            }
            request.httpBody = try JSONEncoder().encode(SetupRequest(
                code: code, password: entry, confirm: entry))
            let cfg = URLSessionConfiguration.ephemeral
            cfg.httpShouldSetCookies = false
            cfg.httpCookieStorage = nil
            cfg.urlCredentialStorage = nil
            cfg.connectionProxyDictionary = [:]
            cfg.timeoutIntervalForRequest = 12
            let api = URLSession(configuration:cfg,delegate:DirectRequest(),delegateQueue:nil)
            session = api
            defer { api.invalidateAndCancel(); if id == generation { session = nil } }
            let (_, response) = try await api.data(for:request)
            guard id == generation, owner.isRunning else { return false }
            guard let http=response as? HTTPURLResponse, http.statusCode==200,
                  let set=http.value(forHTTPHeaderField:"Set-Cookie"),
                  let cookie = HTTPCookie.cookies(withResponseHeaderFields:["Set-Cookie":set],for:target)
                    .first(where:{$0.name=="nvrsid" && $0.isHTTPOnly}) else {
                throw CocoaError(.fileReadCorruptFile)
            }
            await webData.httpCookieStore.setCookie(cookie)
            if id != generation { return false }
            offerAI = configureAI && !trial
            needsSetup = false
            message = ""
            return true
        } catch {
            if id==generation {
                message = vv("No pudimos crear la cuenta. Revisa la contraseña e intenta de nuevo.",
                             "We couldn’t create your account. Check your password and try again.")
                if !FileManager.default.fileExists(atPath:file.path) { needsSetup=false }
            }
            return false
        }
    }

    private func monitor(child: Process, id: UUID) {
        heartbeat?.cancel()
        heartbeat = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds:1_000_000_000)
                guard let self, self.generation==id, !Task.isCancelled else { return }
                if !child.isRunning {
                    let wasTrial = self.trial
                    await self.stop()
                    self.message=vv("Se detuvo el grabador de esta Mac. Vuelve a abrirlo.",
                                    "The recorder stopped. Open it again to resume recording.")
                    if wasTrial { self.finishTrial(TrialResult(error:self.message)) }
                    return
                }
                if let r=self.readReady(child), r.web != self.webPID {
                    self.webPID = r.web
                    self.needsSetup = r.setup
                    self.localURL = self.endpoint(r)
                }
            }
        }
    }

    func stop() async {
        guard !stopping else { return }
        stopping = true
        generation = UUID()
        heartbeat?.cancel()
        heartbeat = nil
        session?.invalidateAndCancel()
        session = nil
        localURL = nil
        offerAI = false
        if let owner=process, owner.isRunning {
            owner.terminate()
            while owner.isRunning {
                await withCheckedContinuation { (c:CheckedContinuation<Void,Never>) in
                    DispatchQueue.main.asyncAfter(deadline:.now()+0.15) { c.resume() }
                }
            }
        }
        if let activity { ProcessInfo.processInfo.endActivity(activity) }
        activity = nil
        if let root=disposable {
            // Only this launch's private test folder can ever be removed.
            try? FileManager.default.removeItem(at:root)
            disposable = nil
        }
        process = nil
        trial = false
        trialModel = nil
        starting = false
        needsSetup = false
        stopping = false
    }

    func finishTrial(_ result: TrialResult) {
        trialResult = result
        if Self.automatedTrial {
            if let bytes = try? JSONEncoder().encode(result) {
                FileHandle.standardOutput.write(bytes)
                FileHandle.standardOutput.write(Data([10]))
            }
            // Both the successful and failed paths already stopped the
            // temporary recorder and removed its private working folder.
            if !result.success { exit(EXIT_FAILURE) }
            NSApp.terminate(nil)
        }
    }
}
