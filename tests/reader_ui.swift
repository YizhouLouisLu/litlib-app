import Cocoa
import WebKit

final class ReaderCheck: NSObject, WKNavigationDelegate {
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let js = """
        for (let i = 0; i < 120; i++) {
          if (!document.querySelector('#msg').hidden) throw new Error(document.querySelector('#msg').textContent);
          if (document.querySelector('#pageCount').textContent.includes('1') && document.querySelector('#viewer canvas')) {
            document.querySelector('#panelBtn').click();
            if (document.querySelector('#panel').hidden) throw new Error('Notes panel did not open');
            const r = await fetch('/api/doc/papers/p1').then(x => x.json());
            if (r.doc.title !== 'T') throw new Error('Wrong linked record');
            return 'PDF.js rendered a synthetic page and opened the linked notes panel';
          }
          await new Promise(r => setTimeout(r, 100));
        }
        throw new Error('PDF page failed to render');
        """
        webView.callAsyncJavaScript(js, arguments: [:], in: nil, in: .page) { result in
            switch result {
            case .success(let value): print("PASS: \(value)"); exit(0)
            case .failure(let error): print("FAIL: reader WebKit: \(error)"); exit(1)
            }
        }
    }
}
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
config.userContentController.addUserScript(WKUserScript(source: """
    Object.defineProperty(document, 'hidden', { get: () => false });
    window.requestAnimationFrame = callback => setTimeout(() => callback(performance.now()), 16);
    """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
let check = ReaderCheck()
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1100, height: 800), configuration: config)
web.navigationDelegate = check
web.load(URLRequest(url: URL(string: CommandLine.arguments[1])!))
RunLoop.main.run(until: Date(timeIntervalSinceNow: 24))
print("FAIL: reader WebKit timed out"); exit(1)
