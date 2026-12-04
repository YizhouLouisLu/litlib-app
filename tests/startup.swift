import Cocoa
import WebKit

func fail(_ message: String) -> Never {
    print("FAIL: \(message)")
    exit(1)
}

final class StartupCheck: NSObject, WKNavigationDelegate {
    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        waitForSync(web)
    }

    private func waitForSync(_ web: WKWebView) {
        web.evaluateJavaScript("document.querySelector('#sync-dot')?.classList.contains('ok') === true") { value, error in
            if let error { fail("sync check: \(error)") }
            if value as? Bool == true {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { self.checkImport(web) }
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.waitForSync(web) }
            }
        }
    }

    private func checkImport(_ web: WKWebView) {
        let js = """
        (() => {
          const importVisible = () => document.querySelector('#impov:not([hidden])') !== null;
          if (importVisible()) return 'import dialog opened automatically on an empty library';
          document.querySelector('#more-btn').click();
          const item = Array.from(document.querySelectorAll('#pop button[role=menuitem]'))
            .find(el => el.textContent.includes('从 claude.ai 项目台导入'));
          if (!item) return 'manual import menu item missing';
          item.click();
          return importVisible() ? 'ok' : 'manual import did not open';
        })()
        """
        web.evaluateJavaScript(js) { value, error in
            if let error { fail("import check: \(error)") }
            guard let result = value as? String, result == "ok" else {
                fail(value as? String ?? "no result from import check")
            }
            print("PASS: empty-library startup stays clear; manual import still opens")
            exit(0)
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let cfg = WKWebViewConfiguration()
cfg.websiteDataStore = .nonPersistent()
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 860), configuration: cfg)
let check = StartupCheck()
web.navigationDelegate = check
web.load(URLRequest(url: URL(string: CommandLine.arguments[1])!))
RunLoop.main.run(until: Date(timeIntervalSinceNow: 15))
fail("timed out waiting for the local board to sync")
