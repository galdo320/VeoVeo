import Foundation
import Combine
import Darwin

// A missing scheme is a convenience only for a bare LAN address. Keep
// explicit schemes, ports for custom HTTPS listeners and all remote hosts.
enum LocalRecorder {
    static func isPrivate(_ host: String) -> Bool {
        let fields = host.split(separator: ".", omittingEmptySubsequences: false)
        let ip = fields.compactMap { UInt8($0) }
        guard fields.count == 4, ip.count == 4,
              ip.map(String.init).joined(separator: ".") == host else { return false }
        return ip[0] == 10 || (ip[0] == 172 && (16...31).contains(ip[1]))
            || (ip[0] == 192 && ip[1] == 168)
    }

    static func expand(_ entered: String) -> String {
        let trimmed = entered.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.contains("://") { return trimmed }
        let bare = String(trimmed.dropLast(trimmed.hasSuffix("/") ? 1 : 0)).lowercased()
        let host = String(bare.dropLast(bare.hasSuffix(":8099") ? 5 : 0))
        if isPrivate(host) || host.range(of: #"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local$"#,
                                         options: .regularExpression) != nil {
            return "http://\(host):8099"
        }
        return trimmed
    }

    static func onLink(_ host: String) -> Bool {
        var remote = in_addr()
        var interfaces: UnsafeMutablePointer<ifaddrs>?
        guard isPrivate(host), inet_pton(AF_INET, host, &remote) == 1,
              getifaddrs(&interfaces) == 0, let first = interfaces else { return false }
        defer { freeifaddrs(first) }
        var current = interfaces
        while let node = current {
            let item = node.pointee
            current = item.ifa_next
            guard (Int32(item.ifa_flags) & (IFF_UP | IFF_LOOPBACK | IFF_POINTOPOINT)) == IFF_UP,
                  let local = item.ifa_addr, local.pointee.sa_family == UInt8(AF_INET),
                  let netmask = item.ifa_netmask else { continue }
            let address = local.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr.s_addr }
            let mask = netmask.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr.s_addr }
            let suffix = remote.s_addr & ~mask
            if mask != 0, address & mask == remote.s_addr & mask, suffix != 0, suffix != ~mask { return true }
        }
        return false
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

// Never send cookies, saved logins or even a recorder password probe to a
// Bonjour advertisement. Check only the public protocol marker. The user
// chooses the device and must separately approve access on the recorder.
@MainActor final class RecorderFinder: NSObject, ObservableObject, @preconcurrency NetServiceBrowserDelegate, @preconcurrency NetServiceDelegate {
    @Published private(set) var addresses = [String]()
    @Published private(set) var searching = false
    @Published private(set) var unavailable = false
    private var browser: NetServiceBrowser?
    private var services = [NetService]()
    private var checks = [Task<Void, Never>]()
    private var timeout: Task<Void, Never>?
    private var generation = UUID()

    func start() {
        stop()
        addresses = []
        unavailable = false
        searching = true
        let finder = NetServiceBrowser()
        browser = finder
        finder.delegate = self
        finder.searchForServices(ofType: "_veoveo._tcp.", inDomain: "local.")
        timeout = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 9_000_000_000)
            if !Task.isCancelled { self?.stop() }
        }
    }

    func stop() {
        generation = UUID()
        browser?.delegate = nil
        browser?.stop()
        browser = nil
        for service in services { service.delegate = nil; service.stop() }
        services = []
        checks.forEach { $0.cancel() }
        checks = []
        timeout?.cancel()
        timeout = nil
        searching = false
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didNotSearch errorDict: [String: NSNumber]) {
        guard self.browser === browser else { return }
        unavailable = true
        stop()
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        guard self.browser === browser, services.count < 12, service.domain == "local.",
              service.type == "_veoveo._tcp.", !services.contains(service) else { return }
        services.append(service)
        service.delegate = self
        service.resolve(withTimeout: 4)
    }

    func netServiceDidResolveAddress(_ sender: NetService) {
        guard services.contains(sender), (1024...65535).contains(sender.port), checks.count < 12,
              let txt = sender.txtRecordData(),
              NetService.dictionary(fromTXTRecord: txt)["view"] == Data("1".utf8) else { return }
        sender.delegate = nil
        for data in sender.addresses ?? [] where data.count == MemoryLayout<sockaddr_in>.size {
            var a = sockaddr_in()
            _ = withUnsafeMutableBytes(of: &a) { data.copyBytes(to: $0) }
            guard a.sin_family == UInt8(AF_INET) else { continue }
            var name = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            guard inet_ntop(AF_INET, &a.sin_addr, &name, socklen_t(name.count)) != nil else { continue }
            let host = String(cString: name)
            guard LocalRecorder.onLink(host) else { continue }
            let origin = "http://\(host):\(sender.port)"
            let current = generation
            checks.append(Task { [weak self] in
                guard await Self.verify(origin), !Task.isCancelled, let self,
                      self.generation == current, !self.addresses.contains(origin) else { return }
                self.addresses.append(origin)
            })
            break
        }
    }

    static func verify(_ origin: String) async -> Bool {
        guard let url = URL(string: origin + "/.well-known/veoveo-viewer") else { return false }
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        config.timeoutIntervalForResource = 3
        let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        struct Marker: Decodable { let service: String; let viewer: Int }
        do {
            let (bytes, response) = try await session.bytes(from: url)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200, http.url == url,
                  http.mimeType == "application/json", http.expectedContentLength <= 1024 else { return false }
            var data = Data()
            for try await byte in bytes {
                guard data.count < 1024 else { return false }
                data.append(byte)
            }
            let marker = try JSONDecoder().decode(Marker.self, from: data)
            return marker.service == "VeoVeo" && marker.viewer == 1
        } catch { return false }
    }
}
