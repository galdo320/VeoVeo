import SwiftUI
import Foundation

func vv(_ es: String,_ en: String) -> String {
    Locale.preferredLanguages.first?.hasPrefix("es") == true ? es : en
}
func recorderAddress(_ entered: String, requireTLS: Bool = false) -> URL? {
    let text=requireTLS ? entered.trimmingCharacters(in:.whitespacesAndNewlines) : LocalRecorder.expand(entered)
    guard !text.isEmpty, !text.contains("\\"),
          text.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) == nil,
          var c=URLComponents(string:text.contains("://") ? text : "https://"+text),
          let host=c.host?.lowercased(),!host.isEmpty,c.password == nil,c.user == nil,
          c.query == nil,c.fragment == nil,["","/"].contains(c.percentEncodedPath),
          (1...65535).contains(c.port ?? 443) else { return nil }
    c.scheme = c.scheme?.lowercased()
    let fields=host.split(separator:".")
    let ip=fields.compactMap{UInt8($0)}
    let lan=fields.count==4 && ip.count==4 && ip.map(String.init).joined(separator:".")==host &&
        (ip[0]==10 || ip[0]==127 || (ip[0]==172 && (16...31).contains(ip[1])) ||
         (ip[0]==192 && ip[1]==168) || (ip[0]==100 && (64...127).contains(ip[1])))
    guard c.scheme=="https" || (!requireTLS && c.scheme=="http" &&
          (lan || (host.count > 6 && host.hasSuffix(".local")) || host=="localhost")) else {return nil}
    return c.url
}

func sameRecorder(_ target: URL, _ base: URL) -> Bool {
    func port(_ url: URL) -> Int { url.port ?? (url.scheme == "https" ? 443 : 80) }
    return !base.isFileURL && base.host != nil && target.user == nil && target.password == nil
        && target.scheme == base.scheme && target.host?.lowercased() == base.host?.lowercased()
        && port(target) == port(base)
}

extension View {
    @ViewBuilder func surface() -> some View {
        if #available(macOS 26.0,*) {
            self.glassEffect(.regular, in: RoundedRectangle(cornerRadius:26,style:.continuous))
        } else {
            self.background(.regularMaterial,in: RoundedRectangle(cornerRadius:26,style:.continuous))
        }
    }
}
