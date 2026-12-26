import Foundation

@main struct CheckAddress {
    static func main() {
        let loopback = "http://127.0.0.1:8099/"
        let local = "recorder" + ".local"
        let privateHost = [192,168,0,20].map(String.init).joined(separator:".")
        let tailHost = [100,64,1,4].map(String.init).joined(separator:".")
        for allowed in [loopback, " http://\(privateHost):8099 ", "http://\(tailHost):8099",
                        "http://\(local)", "http://localhost:80", "HTTPS://example.org"] {
            precondition(recorderAddress(allowed) != nil)
        }
        precondition(recorderAddress(loopback,requireTLS:true) == nil)
        precondition(recorderAddress("example.org:443")?.scheme == "https")
        var credentials = URLComponents(string:"https://example.org")!
        credentials.user = "test"
        for denied in ["", "http://", "http://example.org", credentials.string!,
                       "file:///example", "https://example.org/a", "https://example.org:0",
                       "https://example.org:99999","https://example.org/?q=x","https://example.org#test",
                       "http://\(local).example.org","htt ps://example.org","http://127.0.0.300/",
                       "https://example.org\\extra", "http://127.0.0.1/%2f","https://ex\nample.org",
                       "https://example.org:invalid","ftp://example.org"] {
            precondition(recorderAddress(denied) == nil)
        }
        let remote=recorderAddress("example.org")!
        precondition(sameRecorder(URL(string:"https://EXAMPLE.ORG:443/clip")!, remote))
        precondition(!sameRecorder(URL(string:"https://example.org:8099")!, remote))
        precondition(!sameRecorder(URL(string:"http://example.org")!, remote))
        precondition(!sameRecorder(URL(string:"https://example.com")!, remote))
        precondition(!sameRecorder(credentials.url!, remote))
        precondition(!sameRecorder(URL(fileURLWithPath:"/example"), remote))
        print("OK recorder addresses and navigation policy")
    }
}
