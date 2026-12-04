// 文献库.app — a native window around the local literature server.
// Starts server.py (bundled in Resources/server) with /usr/bin/python3, shows it in a WKWebView,
// and stops the server on quit. Build with build-app.sh (swiftc -parse-as-library).
import Cocoa
import WebKit

let PORT = 8787
let BASE = URL(string: "http://127.0.0.1:\(PORT)/")!

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var stopping = false
    var extraWindows: [NSWindow] = []
    let fm = FileManager.default
    private let updateChecker = GitHubUpdateChecker()
    private let autoUpdateKey = "automaticallyCheckForUpdates"
    private let lastUpdateCheckKey = "lastUpdateCheckAttempt"
    private let lastUpdateNoticeKey = "lastUpdateNoticeTag"
    private var updateTimer: Timer?
    private var checkingForUpdates = false
    private var reportUpdateResult = false
    private var pendingUpdate: GitHubUpdateChecker.Release?
    private var automaticUpdateMenuItem: NSMenuItem?
    /// Per-launch secret: only this window's pages may change AI settings or run model calls (server checks X-Litlib-AI).
    let uiSecret = (UUID().uuidString + UUID().uuidString).replacingOccurrences(of: "-", with: "")

    var supportDir: URL {
        let u = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("litlib", isDirectory: true)
        try? fm.createDirectory(at: u, withIntermediateDirectories: true)
        return u
    }
    var pdfDir: String {
        get { UserDefaults.standard.string(forKey: "pdfDir") ?? supportDir.appendingPathComponent("pdfs").path }
        set { UserDefaults.standard.set(newValue, forKey: "pdfDir") }
    }
    var logURL: URL { fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/litlib.log") }

    // MARK: lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "文献库"
        window.minSize = NSSize(width: 420, height: 400)
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("LitLibMain")
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.makeKeyAndOrderFront(nil)
        showStatus("正在启动文献库…", retry: false)
        NSApp.activate(ignoringOtherApps: true)
        startServerIfNeeded()
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.checkAutomatically() }
        updateTimer = Timer.scheduledTimer(withTimeInterval: 1800, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in self?.checkAutomatically() }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationDidBecomeActive(_ notification: Notification) { showPendingUpdate() }

    func applicationWillTerminate(_ notification: Notification) {
        updateTimer?.invalidate()
        stopServer()
    }

    func windowWillClose(_ notification: Notification) {
        guard let w = notification.object as? NSWindow else { return }
        if w === window { NSApp.terminate(nil) } else { extraWindows.removeAll { $0 === w } }
    }

    // MARK: server

    func ping(_ done: @escaping @MainActor (Bool) -> Void) {
        var req = URLRequest(url: BASE.appendingPathComponent("api/rev"))
        req.timeoutInterval = 1.5
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            Task { @MainActor in done(code == 200 || code == 401) }
        }.resume()
    }

    func startServerIfNeeded() {
        ping { up in
            if up { self.web.load(URLRequest(url: BASE)) } else { self.launchServer() }
        }
    }

    func launchServer() {
        guard let script = Bundle.main.url(forResource: "server", withExtension: "py", subdirectory: "server") else {
            showStatus("app 里找不到 server.py，请重新构建。", retry: false); return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = [script.path]
        var env = ProcessInfo.processInfo.environment
        env["LITLIB_DATA"] = supportDir.path
        env["LITLIB_PDF_DIR"] = pdfDir
        env["LITLIB_HOST"] = "127.0.0.1"
        env["LITLIB_PORT"] = String(PORT)
        env["PYTHONUNBUFFERED"] = "1"
        env["LITLIB_UI_SECRET"] = uiSecret
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        p.environment = env
        if !fm.fileExists(atPath: logURL.path) { fm.createFile(atPath: logURL.path, contents: nil) }
        if let h = try? FileHandle(forWritingTo: logURL) {
            h.seekToEndOfFile()
            p.standardOutput = h
            p.standardError = h
        }
        p.terminationHandler = { proc in
            let status = proc.terminationStatus
            let which = ObjectIdentifier(proc)
            Task { @MainActor in
                guard let s = self.server, ObjectIdentifier(s) == which, !self.stopping else { return }
                self.server = nil
                self.showStatus("文献库服务器意外退出（代码 \(status)）。常见原因：8787 端口被占用，或缺少 Xcode 命令行工具。详情见 ~/Library/Logs/litlib.log", retry: true)
            }
        }
        do { try p.run() } catch {
            showStatus("无法运行 /usr/bin/python3：\(error.localizedDescription)。请先安装 Xcode 命令行工具：xcode-select --install", retry: true)
            return
        }
        server = p
        // Only send the UI credential to pages from a backend launched by this app.
        let scripts = web.configuration.userContentController
        scripts.removeAllUserScripts()
        let secretJS = "if(location.origin===\"http://127.0.0.1:\(PORT)\")window.LITLIB_AI_SECRET=\"\(uiSecret)\";"
        scripts.addUserScript(WKUserScript(source: secretJS, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        waitForServer(tries: 60)
    }

    func waitForServer(tries: Int) {
        ping { up in
            if up {
                self.web.load(URLRequest(url: BASE))
            } else if tries > 0, self.server?.isRunning == true {
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 200_000_000)
                    self.waitForServer(tries: tries - 1)
                }
            } else if self.server?.isRunning == true {
                self.showStatus("服务器没有在 12 秒内响应。详情见 ~/Library/Logs/litlib.log", retry: true)
            }
        }
    }

    func stopServer() {
        web?.configuration.userContentController.removeAllUserScripts()
        guard let s = server else { return }
        stopping = true
        if s.isRunning { s.terminate(); s.waitUntilExit() }
        server = nil
        stopping = false
    }

    func restartServer() {
        stopServer()
        showStatus("正在重新启动…", retry: false)
        ping { up in
            if up {
                self.showStatus("8787 端口上有另一个文献库服务器在运行（例如用 run.sh 启动的），PDF 文件夹由它自己的设置决定。请先停掉它，再点重试。", retry: true)
            } else {
                self.launchServer()
            }
        }
    }

    func showStatus(_ msg: String, retry: Bool) {
        let esc = msg.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
        let button = retry ? "<p><a href=\"litlib://retry\">重试</a></p>" : ""
        let html = """
        <!DOCTYPE html><html><head><meta charset="utf-8"><style>
        :root{color-scheme:light dark}body{margin:0;height:100vh;display:grid;place-items:center;
        font:16px/1.6 -apple-system,"PingFang SC",sans-serif;background:light-dark(#fff,#191919);color:light-dark(#37352f,#e3e2e0)}
        div{max-width:520px;padding:24px;text-align:center}a{color:#2383e2;text-decoration:none;font-weight:600}
        </style></head><body><div><p>\(esc)</p>\(button)</div></body></html>
        """
        web.loadHTMLString(html, baseURL: nil)
    }

    // MARK: update checks (no downloads or installs)

    private var automaticUpdates: Bool {
        UserDefaults.standard.object(forKey: autoUpdateKey) as? Bool ?? true
    }

    @objc private func toggleAutomaticUpdates() {
        let enabled = !automaticUpdates
        UserDefaults.standard.set(enabled, forKey: autoUpdateKey)
        automaticUpdateMenuItem?.state = enabled ? .on : .off
        if enabled { checkAutomatically() } else { pendingUpdate = nil }
    }

    private func checkAutomatically() {
        guard automaticUpdates else { return }
        showPendingUpdate()
        let last = UserDefaults.standard.object(forKey: lastUpdateCheckKey) as? Date
        guard GitHubUpdateChecker.isDue(lastAttempt: last) else { return }
        checkForUpdates(interactive: false)
    }

    @objc private func checkForUpdatesNow() { checkForUpdates(interactive: true) }

    private func checkForUpdates(interactive: Bool) {
        // A manual click during a background request asks to show its result.
        reportUpdateResult = reportUpdateResult || interactive
        guard !checkingForUpdates, let installed = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String else { return }
        checkingForUpdates = true
        UserDefaults.standard.set(Date(), forKey: lastUpdateCheckKey)
        Task { [weak self] in
            guard let self else { return }
            let result = try? await self.updateChecker.check(installedVersion: installed)
            let interactive = self.reportUpdateResult
            self.reportUpdateResult = false
            self.checkingForUpdates = false
            switch result {
            case .available(let release):
                if interactive {
                    self.presentUpdate(release)
                } else if self.automaticUpdates && UserDefaults.standard.string(forKey: self.lastUpdateNoticeKey) != release.tag {
                    self.pendingUpdate = release
                    self.showPendingUpdate()
                }
            case .upToDate:
                if interactive { self.showUpdateMessage("已是最新版", "没有比当前版本 \(installed) 更新的正式版。") }
            case .noStableRelease:
                if interactive { self.showUpdateMessage("没有可用的正式版", "当前未找到可用的 GitHub 正式发布。") }
            case nil:
                if interactive { self.showUpdateMessage("无法检查更新", "未能从 GitHub 确认最新版本。请检查网络后重试。") }
            }
        }
    }

    private func showPendingUpdate() {
        guard let release = pendingUpdate, let window, NSApp.isActive, window.isVisible,
              !window.isMiniaturized, window.attachedSheet == nil else { return }
        presentUpdate(release)
    }

    private func presentUpdate(_ release: GitHubUpdateChecker.Release) {
        guard let window else { return }
        pendingUpdate = nil
        UserDefaults.standard.set(release.tag, forKey: lastUpdateNoticeKey)
        let alert = NSAlert()
        alert.messageText = "文献库有新版本 \(release.tag)"
        alert.informativeText = "可打开 GitHub Release 查看更新说明并手动下载安装。文献库不会自动下载或替换应用。"
        alert.addButton(withTitle: "打开发布页")
        alert.addButton(withTitle: "稍后")
        alert.beginSheetModal(for: window) { response in
            if response == .alertFirstButtonReturn { NSWorkspace.shared.open(release.page) }
        }
    }

    private func showUpdateMessage(_ title: String, _ message: String) {
        guard let window else { return }
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        alert.beginSheetModal(for: window)
    }

    // MARK: menu

    func buildMenu() {
        let main = NSMenu()

        let appItem = NSMenuItem()
        let app = NSMenu()
        app.addItem(withTitle: "关于文献库", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        let check = app.addItem(withTitle: "检查更新…", action: #selector(checkForUpdatesNow), keyEquivalent: "")
        check.target = self
        let automatic = app.addItem(withTitle: "自动检查更新", action: #selector(toggleAutomaticUpdates), keyEquivalent: "")
        automatic.target = self
        automatic.state = automaticUpdates ? .on : .off
        automaticUpdateMenuItem = automatic
        app.addItem(.separator())
        app.addItem(withTitle: "设置 PDF 文件夹…", action: #selector(choosePdfDir), keyEquivalent: ",")
        app.addItem(withTitle: "在 Finder 中显示 PDF 文件夹", action: #selector(showPdfDir), keyEquivalent: "")
        app.addItem(withTitle: "在 Finder 中显示数据文件夹", action: #selector(showDataDir), keyEquivalent: "")
        app.addItem(withTitle: "打开日志", action: #selector(showLog), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "隐藏文献库", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let others = app.addItem(withTitle: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        others.keyEquivalentModifierMask = [.command, .option]
        app.addItem(.separator())
        app.addItem(withTitle: "退出文献库", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = app
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "编辑")
        edit.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = edit.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        edit.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let view = NSMenu(title: "显示")
        view.addItem(withTitle: "重新载入", action: #selector(reloadPage), keyEquivalent: "r")
        view.addItem(.separator())
        view.addItem(withTitle: "放大", action: #selector(zoomIn), keyEquivalent: "=")
        view.addItem(withTitle: "缩小", action: #selector(zoomOut), keyEquivalent: "-")
        view.addItem(withTitle: "实际大小", action: #selector(zoomReset), keyEquivalent: "0")
        viewItem.submenu = view
        main.addItem(viewItem)

        let winItem = NSMenuItem()
        let win = NSMenu(title: "窗口")
        win.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        main.addItem(winItem)
        NSApp.windowsMenu = win

        NSApp.mainMenu = main
    }

    @objc func choosePdfDir() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = true
        panel.message = "选择存放论文 PDF 的文件夹（可以是 Google Drive 里的文件夹）"
        panel.prompt = "使用这个文件夹"
        panel.directoryURL = URL(fileURLWithPath: pdfDir)
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let url = panel.url else { return }
            self.pdfDir = url.path
            self.restartServer()
        }
    }

    @objc func showPdfDir() {
        try? fm.createDirectory(atPath: pdfDir, withIntermediateDirectories: true)
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: pdfDir)])
    }
    @objc func showDataDir() { NSWorkspace.shared.activateFileViewerSelecting([supportDir]) }
    @objc func showLog() { NSWorkspace.shared.open(logURL) }
    @objc func reloadPage() { if web.url == nil || web.url?.scheme == "about" { startServerIfNeeded() } else { web.reload() } }
    @objc func zoomIn() { web.pageZoom = min(web.pageZoom + 0.1, 3) }
    @objc func zoomOut() { web.pageZoom = max(web.pageZoom - 0.1, 0.5) }
    @objc func zoomReset() { web.pageZoom = 1 }

    // MARK: web view

    func isLocal(_ url: URL) -> Bool {
        (url.host == "127.0.0.1" || url.host == "localhost") && url.port == PORT
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.allow); return }
        if url.scheme == "litlib" {
            decisionHandler(.cancel)
            if url.host == "retry" { showStatus("正在启动文献库…", retry: false); startServerIfNeeded() }
            return
        }
        if isLocal(url) && url.path == "/api/export" {
            decisionHandler(.cancel)
            saveBackup()
            return
        }
        if (url.scheme == "http" || url.scheme == "https") && !isLocal(url) {
            decisionHandler(.cancel)
            NSWorkspace.shared.open(url)
            return
        }
        decisionHandler(.allow)
    }

    // Links with target="_blank": PDFs from the library open in their own window, everything else in the browser.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        guard isLocal(url) else { NSWorkspace.shared.open(url); return nil }
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 920, height: 1100),
                         styleMask: [.titled, .closable, .miniaturizable, .resizable],
                         backing: .buffered, defer: false)
        let v = WKWebView(frame: .zero, configuration: configuration)
        v.navigationDelegate = self
        v.uiDelegate = self
        w.contentView = v
        w.title = url.lastPathComponent.removingPercentEncoding ?? "PDF"
        w.isReleasedWhenClosed = false
        w.delegate = self
        w.center()
        w.makeKeyAndOrderFront(nil)
        extraWindows.append(w)
        return v
    }

    // <input type="file">: .tex and .bib files
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: webView.window ?? window) { result in
            completionHandler(result == .OK ? panel.urls : nil)
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

    func saveBackup() {
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "litlib-export-\(fmt.string(from: Date())).json"
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let dest = panel.url else { return }
            URLSession.shared.dataTask(with: BASE.appendingPathComponent("api/export")) { data, _, error in
                let ok = data != nil && error == nil && (try? data!.write(to: dest)) != nil
                let msg = error?.localizedDescription ?? "写入文件失败"
                Task { @MainActor in
                    if ok { return }
                    let alert = NSAlert()
                    alert.messageText = "备份没有保存成功"
                    alert.informativeText = msg
                    alert.runModal()
                }
            }.resume()
        }
    }
}

@main
struct LitLibMain {
    @MainActor static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }
}
