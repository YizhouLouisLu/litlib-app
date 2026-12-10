import Cocoa
import WebKit

func fail(_ message: String) -> Never {
    print("FAIL: \(message)")
    exit(1)
}

final class StartupCheck: NSObject, WKNavigationDelegate {
    let checkScrollbar = CommandLine.arguments.dropFirst(2).contains("scrollbar")
    let checkAgent = CommandLine.arguments.dropFirst(2).contains("agent")
    private var agentBoard = false

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        if checkAgent { agent(web); return }
        waitForSync(web)
    }

    private func agent(_ web: WKWebView) {
        let prelude = """
        const find = async (f) => {
          for (let i = 0; i < 70; ++i) {
            const value = f(); if (value) return value;
            await new Promise(r => setTimeout(r, 120));
          }
          throw new Error('agent UI condition not reached: ' + document.querySelector('.ag-thread')?.textContent);
        };
        const launcher = await find(() => document.querySelector('#ag-launch'));
        const panel = document.querySelector('#ag-panel');
        const form = panel.querySelector('form');
        const send = (text) => { const t=form.querySelector('textarea'); t.value = text; t.dispatchEvent(new Event('input',{bubbles:true})); form.requestSubmit(); };
        const shortcut = () => window.dispatchEvent(new KeyboardEvent('keydown', {code:'KeyU',key:'U',shiftKey:true,metaKey:true,bubbles:true,cancelable:true}));
        const clickConfirm = async () => {
          const plan = await find(() => document.querySelector('.ag-plan'));
          if (plan.querySelectorAll('li').length !== 2) throw new Error('batch preview does not list both records');
          plan.querySelector('[data-ag="apply"]').click();
          await find(() => !document.querySelector('.ag-plan') && document.querySelector('.ag-state').hidden);
          if (![...document.querySelectorAll('.ag-msg.it')].some(x=>x.textContent.includes('已执行 2 项'))) throw new Error('confirmation was not applied');
        };
        """
        let library = """
        if (!panel.hidden || document.querySelector('.nav[href="#agent"]')) throw new Error('Agent still appears as a side navigation page');
        const old = launcher.getBoundingClientRect();
        const pointer = (type,x,y) => launcher.dispatchEvent(new PointerEvent(type,{pointerId:8,button:0,isPrimary:true,clientX:x,clientY:y,bubbles:true}));
        pointer('pointerdown', old.left+20, old.top+20);
        pointer('pointermove', old.left-80, old.top-60);
        pointer('pointerup', old.left-80, old.top-60);
        launcher.dispatchEvent(new MouseEvent('click',{bubbles:true,detail:1}));
        const moved = launcher.getBoundingClientRect();
        if (moved.left > old.left-70 || !panel.hidden) throw new Error('drag did not move or opened the panel');
        sessionStorage.setItem('test.ag.x', String(moved.left));
        launcher.click();
        if (panel.hidden) throw new Error('click did not open the panel');
        panel.querySelector('[data-ag="settings"]').click();
        const capture = panel.querySelector('[data-ag="capture"]');
        capture.click(); shortcut();
        if (!capture.textContent.includes('U')) throw new Error('shortcut was not recorded');
        panel.querySelector('[data-ag="settings"]').click();
        shortcut(); if (!panel.hidden) throw new Error('shortcut did not close panel');
        shortcut(); if (panel.hidden) throw new Error('shortcut did not open panel');
        send('/更新 papers p1 {"year": "1999"}');
        await find(() => [...document.querySelectorAll('.ag-msg.it')].some(x=>x.textContent.includes('已执行')));
        let all = await fetch('/api/all').then(r => r.json());
        if (all.papers.p1.year !== '1999') throw new Error('direct operation did not persist');
        const select = await find(() => document.querySelector('.ag-modelbar select option[value^="local-test"]')?.parentElement);
        select.value = [...select.options].find(x=>x.value.startsWith('local-test')).value; select.dispatchEvent(new Event('change'));
        await find(() => document.querySelector('.ag-state').hidden);
        send('给所有 Quantum 论文加标签 quantum');
        await clickConfirm();
        return 'library floating Agent, drag, custom key, direct write and confirmation';
        """
        let board = """
        if (Math.abs(launcher.getBoundingClientRect().left - Number(sessionStorage.getItem('test.ag.x'))) > 2)
          throw new Error('floating control position was not kept across pages');
        if (panel.hidden) shortcut();
        if (panel.hidden || !document.querySelector('.ag-thread').textContent.includes('给所有 Quantum')) throw new Error('shared chat did not survive navigation');
        if (!panel.textContent.includes('项目台')) throw new Error('current project workspace is not indicated');
        send('把当前项目的阶段设为「推导」');
        await find(() => document.querySelector('.ag-state').hidden);
        const all = await fetch('/api/all').then(r=>r.json());
        if (all.projects['test-project'].stage !== 'derive') throw new Error('direct project edit did not persist');
        send('给这个项目加待办「检查引力波推导」');
        await find(() => document.querySelector('.ag-state').hidden);
        const data = await fetch('/api/all').then(r=>r.json());
        if (data.projects['test-project'].next.map(x=>x.t).join('|') !== '既有待办|检查引力波推导') throw new Error('project todo was not appended');
        send('跨库更新 Quantum 和 My test project');
        await clickConfirm();
        return 'project floating Agent, shared conversation and cross-library batch';
        """
        web.callAsyncJavaScript(prelude + (agentBoard ? board : library), arguments: [:], in: nil, in: .page) { result in
            switch result {
            case .success(let value):
                print("PASS: \(value as? String ?? "agent UI")")
                if self.agentBoard { exit(0) }
                self.agentBoard = true
                guard let url = URL(string: "/#p-test-project", relativeTo: web.url)?.absoluteURL else { fail("invalid project URL") }
                web.load(URLRequest(url: url))
            case .failure(let error): fail("agent UI: \(error)")
            }
        }
    }

    private func waitForSync(_ web: WKWebView) {
        web.evaluateJavaScript("document.querySelector('#sync-dot')?.classList.contains('ok') === true") { value, error in
            if let error { fail("sync check: \(error)") }
            if value as? Bool == true {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {
                    if self.checkScrollbar { self.checkScrollbarLayout(web) }
                    else { self.checkImport(web) }
                }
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

    private func checkScrollbarLayout(_ web: WKWebView) {
        let source = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("scrollbar.js")
        guard let js = try? String(contentsOf: source, encoding: .utf8) else { fail("cannot read scrollbar.js") }
        let narrow = CommandLine.arguments.dropFirst(2).contains("narrow")
        web.callAsyncJavaScript(js + "\nreturn await checkScrollbar(narrow);", arguments: ["narrow": narrow], in: nil, in: .page) { result in
            switch result {
            case .success(let value): print("PASS: \(value ?? "scrollbar layout")"); exit(0)
            case .failure(let error): fail("scrollbar layout: \(error)")
            }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let cfg = WKWebViewConfiguration()
cfg.websiteDataStore = .nonPersistent()
let check = StartupCheck()
let narrow = CommandLine.arguments.dropFirst(2).contains("narrow")
let size = check.checkScrollbar ? (narrow ? NSSize(width: 680, height: 580) : NSSize(width: 1100, height: 580)) : NSSize(width: 1280, height: 860)
if check.checkScrollbar {
    // An unattached WebKit view has no display refresh; drive animation
    // callbacks with timers while retaining the real CSS layout engine.
    cfg.userContentController.addUserScript(WKUserScript(source: """
        Object.defineProperty(document, 'hidden', { get: () => false });
        window.requestAnimationFrame = callback => setTimeout(() => callback(performance.now()), 16);
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
}
if check.checkAgent {
    cfg.userContentController.addUserScript(WKUserScript(source: """
        window.LITLIB_AI_SECRET = 'test-only-app-window';
        """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
}
let web = WKWebView(frame: NSRect(origin: .zero, size: size), configuration: cfg)
web.navigationDelegate = check
web.load(URLRequest(url: URL(string: CommandLine.arguments[1])!))
RunLoop.main.run(until: Date(timeIntervalSinceNow: check.checkAgent ? 42 : 15))
fail("timed out waiting for the local WebKit check")
