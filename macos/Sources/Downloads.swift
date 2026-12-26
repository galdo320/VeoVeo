import AppKit
import WebKit

@MainActor final class ExportPanel: NSObject, WKDownloadDelegate {
    // Use a private temporary directory. Only the system picker decides the final location.
    private var downloads = [ObjectIdentifier:URL]()
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let ext = (suggestedFilename as NSString).pathExtension.lowercased()
        let safeExtension = ["mp4","csv","json","txt","jpg","jpeg","png"].contains(ext) ? ext : "bin"
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("VeoVeo-"+UUID().uuidString, isDirectory:true)
        do {
            try FileManager.default.createDirectory(at:directory,withIntermediateDirectories:false,
                                                     attributes:[.posixPermissions:0o700])
            let name = suggestedFilename.range(of:"^[A-Za-z0-9_-]{1,100}\\.[A-Za-z0-9]{1,6}$",options:.regularExpression) != nil && ext == safeExtension
                    ? suggestedFilename : "VeoVeo."+safeExtension
            let url=directory.appendingPathComponent(name)
            downloads[ObjectIdentifier(download)]=url
            completionHandler(url)
        } catch {completionHandler(nil)}
    }
    func download(_ download: WKDownload, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, decisionHandler: @escaping (WKDownload.RedirectPolicy) -> Void) {
        decisionHandler(.cancel)
    }
    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if let url=downloads.removeValue(forKey:ObjectIdentifier(download)) {clear(url)}
    }
    private func clear(_ file:URL) {
        try? FileManager.default.removeItem(at:file.deletingLastPathComponent())
    }
    func downloadDidFinish(_ download: WKDownload) {
        guard let file=downloads.removeValue(forKey:ObjectIdentifier(download)) else{return}
        let save=NSSavePanel()
        save.nameFieldStringValue=file.lastPathComponent
        save.begin { [self] result in
            defer { clear(file) }
            guard result == .OK,let url=save.url else{return}
            do {
                let manager=FileManager.default
                if manager.fileExists(atPath:url.path) {
                    _=try manager.replaceItemAt(url,withItemAt:file)
                } else {
                    try manager.moveItem(at:file,to:url)
                }
            } catch {NSAlert(error:error).runModal()}
        }
    }
}
