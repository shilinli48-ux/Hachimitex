import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var webView: WKWebView!
    var pdfPopoutWindow: NSWindow?
    var pdfPopoutWebView: WKWebView?
    var serverProcess: Process?
    var serverURL: URL?
    var outPipe: Pipe?
    var errPipe: Pipe?
    private let logQueue = DispatchQueue(label: "ai.hachimitex.enginelog")
    private var logHandle: FileHandle?
    private var startupErrBuffer = Data()

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let icnsURL = Bundle.main.url(forResource: "AppIcon", withExtension: "icns"),
           let iconImg = NSImage(contentsOf: icnsURL) {
            NSApplication.shared.applicationIconImage = iconImg
        }
        openEngineLog()
        setupMainMenu()
        setupWindow()
        startLocalEngineAndLoad()
    }

    func applicationWillTerminate(_ notification: Notification) {
        outPipe?.fileHandleForReading.readabilityHandler = nil
        errPipe?.fileHandleForReading.readabilityHandler = nil
        if let proc = serverProcess, proc.isRunning {
            proc.terminate()
        }
        logQueue.sync {
            try? logHandle?.close()
            logHandle = nil
        }
    }

    private func openEngineLog() {
        let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".hachimitex")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let logURL = dir.appendingPathComponent("engine.log")
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        logHandle = try? FileHandle(forWritingTo: logURL)
    }

    private func appendEngineLog(_ data: Data) {
        guard !data.isEmpty else { return }
        logQueue.async { [weak self] in
            guard let self = self else { return }
            if self.startupErrBuffer.count < 16384 {
                self.startupErrBuffer.append(data.prefix(16384 - self.startupErrBuffer.count))
            }
            self.logHandle?.write(data)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // App Menu
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appItem.submenu = appMenu
        appMenu.addItem(withTitle: "关于 Hachimitex", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        let updateItem = NSMenuItem(title: "检查更新…", action: #selector(triggerCheckUpdate), keyEquivalent: "")
        updateItem.target = self
        appMenu.addItem(updateItem)
        appMenu.addItem(NSMenuItem.separator())
        let prefsItem = NSMenuItem(title: "设置…", action: #selector(triggerSettings), keyEquivalent: ",")
        prefsItem.target = self
        appMenu.addItem(prefsItem)
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "退出 Hachimitex", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        // Edit Menu (essential so Cmd+C/V/X/A/Z work natively inside WKWebView!)
        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "编辑")
        editItem.submenu = editMenu
        let undoItem = NSMenuItem(title: "撤销", action: #selector(triggerUndo), keyEquivalent: "z")
        undoItem.target = self
        editMenu.addItem(undoItem)
        let redoItem = NSMenuItem(title: "重做", action: #selector(triggerRedo), keyEquivalent: "z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        redoItem.target = self
        editMenu.addItem(redoItem)
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenu.addItem(NSMenuItem.separator())
        let findItem = NSMenuItem(title: "查找…", action: #selector(triggerFind), keyEquivalent: "f")
        findItem.target = self
        editMenu.addItem(findItem)
        let replaceItem = NSMenuItem(title: "查找与替换…", action: #selector(triggerFindReplace), keyEquivalent: "f")
        replaceItem.keyEquivalentModifierMask = [.command, .option]
        replaceItem.target = self
        editMenu.addItem(replaceItem)

        // View Menu
        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "视图")
        viewItem.submenu = viewMenu
        let reloadItem = NSMenuItem(title: "重新加载界面", action: #selector(reloadWebView), keyEquivalent: "r")
        reloadItem.target = self
        viewMenu.addItem(reloadItem)

        // Help Menu
        let helpItem = NSMenuItem()
        mainMenu.addItem(helpItem)
        let helpMenu = NSMenu(title: "帮助")
        helpItem.submenu = helpMenu
        let guideItem = NSMenuItem(title: "帮助与 LaTeX 符号/语法/宏包速查", action: #selector(triggerHelp), keyEquivalent: "/")
        guideItem.target = self
        helpMenu.addItem(guideItem)

        NSApplication.shared.mainMenu = mainMenu
    }

    @objc private func reloadWebView() {
        webView?.reload()
    }

    @objc private func triggerUndo() {
        webView?.evaluateJavaScript(
            "window.__hachimitexUndo ? window.__hachimitexUndo() : document.execCommand('undo');",
            completionHandler: nil
        )
    }

    @objc private func triggerRedo() {
        webView?.evaluateJavaScript(
            "window.__hachimitexRedo ? window.__hachimitexRedo() : document.execCommand('redo');",
            completionHandler: nil
        )
    }

    @objc private func triggerFind() {
        webView?.evaluateJavaScript(
            "window.__hachimitexFind && window.__hachimitexFind(false);",
            completionHandler: nil
        )
    }

    @objc private func triggerFindReplace() {
        webView?.evaluateJavaScript(
            "window.__hachimitexFind && window.__hachimitexFind(true);",
            completionHandler: nil
        )
    }

    @objc private func triggerSettings() {
        webView?.evaluateJavaScript(
            "window.__hachimitexOpenSettings && window.__hachimitexOpenSettings();",
            completionHandler: nil
        )
    }

    @objc private func triggerCheckUpdate() {
        webView?.evaluateJavaScript(
            "window.__hachimitexOpenUpdate && window.__hachimitexOpenUpdate();",
            completionHandler: nil
        )
    }

    @objc private func triggerHelp() {
        webView?.evaluateJavaScript(
            "window.__hachimitexOpenHelp && window.__hachimitexOpenHelp();",
            completionHandler: nil
        )
    }

    private func setupWindow() {
        let screenRect = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let width = min(1500, screenRect.width * 0.92)
        let height = min(940, screenRect.height * 0.90)
        let rect = NSRect(
            x: screenRect.midX - width / 2,
            y: screenRect.midY - height / 2,
            width: width,
            height: height
        )

        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "Hachimitex"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.minSize = NSSize(width: 1060, height: 660)
        window.backgroundColor = NSColor(red: 0.96, green: 0.96, blue: 0.97, alpha: 1.0)

        let cfg = WKWebViewConfiguration()
        cfg.preferences.setValue(true, forKey: "developerExtrasEnabled")
        let macScript = WKUserScript(
            source: "document.documentElement.classList.add('is-macos-app');",
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        )
        cfg.userContentController.addUserScript(macScript)
        cfg.userContentController.add(self, name: "windowControl")
        webView = WKWebView(frame: window.contentView!.bounds, configuration: cfg)
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")

        let splashIconMarkup: String = {
            let iconURL = resolveAppRoot().appendingPathComponent("ui/assets/icon.png")
            if let data = try? Data(contentsOf: iconURL) {
                let b64 = data.base64EncodedString()
                return "<img src=\"data:image/png;base64,\(b64)\" style=\"width:68px;height:68px;margin:0 auto 14px;display:block;border-radius:16px;border:1px solid rgba(0,0,0,0.08);box-shadow:0 10px 26px rgba(0,0,0,0.10);\" />"
            }
            return "<div style=\"width:52px;height:52px;margin:0 auto 14px;border-radius:14px;background:linear-gradient(180deg,#1a8cff,#007aff);color:#fff;display:grid;place-items:center;font-size:26px;font-weight:700;box-shadow:0 8px 24px rgba(0,122,255,0.28);\">H</div>"
        }()

        let splashHTML = """
        <!doctype html><html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#f5f5f7;color:#1d1d1f;font-family:-apple-system,BlinkMacSystemFont,'SF Pro Display',sans-serif;-webkit-font-smoothing:antialiased;">
          <div style="text-align:center">
            \(splashIconMarkup)
            <div style="font-size:18px;font-weight:600;letter-spacing:-0.02em;margin-bottom:4px;">Hachimitex</div>
            <div style="color:#86868b;font-size:13px;">正在启动本地编译引擎…</div>
          </div>
        </body></html>
        """
        webView.loadHTMLString(splashHTML, baseURL: nil)

        window.contentView?.addSubview(webView)
        window.makeKeyAndOrderFront(nil)
        NSApplication.shared.activate(ignoringOtherApps: true)
    }

    private func parseSemver(_ raw: String) -> (Int, Int, Int) {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let range = trimmed.range(of: #"\d+\.\d+\.\d+"#, options: .regularExpression) else {
            return (0, 0, 0)
        }
        let parts = trimmed[range].split(separator: ".").compactMap { Int($0) }
        if parts.count == 3 { return (parts[0], parts[1], parts[2]) }
        return (0, 0, 0)
    }

    private func isNewerSemver(_ a: (Int, Int, Int), than b: (Int, Int, Int)) -> Bool {
        if a.0 != b.0 { return a.0 > b.0 }
        if a.1 != b.1 { return a.1 > b.1 }
        return a.2 > b.2
    }

    private func readBundledVersion(at root: URL) -> (Int, Int, Int) {
        let vf = root.appendingPathComponent("engine/version.py")
        if let text = try? String(contentsOf: vf, encoding: .utf8) {
            return parseSemver(text)
        }
        if let plistVer = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String {
            return parseSemver(plistVer)
        }
        return (0, 0, 0)
    }

    private func resolveAppRoot() -> URL {
        // Resolve base bundled or dev root first
        let baseRoot: URL
        if let envRoot = ProcessInfo.processInfo.environment["HACHIMITEX_APP_ROOT"] {
            baseRoot = URL(fileURLWithPath: envRoot)
        } else if let resURL = Bundle.main.resourceURL,
                  FileManager.default.fileExists(atPath: resURL.appendingPathComponent("app/engine/server.py").path) {
            baseRoot = resURL.appendingPathComponent("app")
        } else {
            let exeURL = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
            baseRoot = exeURL.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        }

        // Prefer newer hot-update override in ~/.hachimitex/app_override if valid and strictly newer
        let ovRoot = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".hachimitex/app_override")
        let ovVerFile = ovRoot.appendingPathComponent("VERSION")
        if FileManager.default.fileExists(atPath: ovVerFile.path),
           FileManager.default.fileExists(atPath: ovRoot.appendingPathComponent("engine/server.py").path),
           FileManager.default.fileExists(atPath: ovRoot.appendingPathComponent("ui/index.html").path),
           let ovVerStr = try? String(contentsOf: ovVerFile, encoding: .utf8) {
            if isNewerSemver(parseSemver(ovVerStr), than: readBundledVersion(at: baseRoot)) {
                return ovRoot
            }
        }
        return baseRoot
    }

    private func resolvePdfRender(appRoot: URL) -> String {
        if let resURL = Bundle.main.resourceURL {
            let p = resURL.appendingPathComponent("bin/pdfrender").path
            if FileManager.default.isExecutableFile(atPath: p) { return p }
        }
        let dev = appRoot.appendingPathComponent("desktop/bin/pdfrender").path
        if FileManager.default.isExecutableFile(atPath: dev) { return dev }
        return ""
    }

    private func startLocalEngineAndLoad() {
        let appRoot = resolveAppRoot()
        let pdfRenderPath = resolvePdfRender(appRoot: appRoot)

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        var args = [
            "-u", "-m", "engine.server",
            "--host", "127.0.0.1",
            "--port", "0",
            "--app-root", appRoot.path
        ]
        if !pdfRenderPath.isEmpty {
            args.append(contentsOf: ["--pdfrender", pdfRenderPath])
        }
        proc.arguments = args
        proc.currentDirectoryURL = appRoot

        var env = ProcessInfo.processInfo.environment
        env["PYTHONPATH"] = appRoot.path
        env["PYTHONUNBUFFERED"] = "1"
        if let resURL = Bundle.main.resourceURL {
            let bundledBin = resURL.appendingPathComponent("bin").path
            if FileManager.default.fileExists(atPath: bundledBin) {
                env["HACHIMITEX_BUNDLED_BIN_DIR"] = bundledBin
            }
        }
        let texPath = "/Library/TeX/texbin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PATH"] = texPath + ":" + (env["PATH"] ?? "")
        proc.environment = env

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        self.outPipe = outPipe
        self.errPipe = errPipe
        self.serverProcess = proc

        // Continuously drain stderr so the Python engine never hits SIGPIPE or fills the pipe buffer.
        errPipe.fileHandleForReading.readabilityHandler = { [weak self] fh in
            let data = fh.availableData
            if data.isEmpty {
                fh.readabilityHandler = nil
                return
            }
            self?.appendEngineLog(data)
        }

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            do {
                try proc.run()
            } catch {
                DispatchQueue.main.async {
                    self?.showError("无法启动 Python 编译引擎：\(error.localizedDescription)")
                }
                return
            }

            let handle = outPipe.fileHandleForReading
            var buffer = Data()
            var loaded = false
            while true {
                let chunk = handle.availableData
                if chunk.isEmpty { break }
                self?.appendEngineLog(chunk)
                if loaded { continue }
                buffer.append(chunk)
                if let text = String(data: buffer, encoding: .utf8) {
                    for line in text.components(separatedBy: "\n") {
                        if line.hasPrefix("HACHIMITEX_READY ") {
                            let urlStr = line.replacingOccurrences(of: "HACHIMITEX_READY ", with: "").trimmingCharacters(in: .whitespacesAndNewlines)
                            if let url = URL(string: urlStr) {
                                loaded = true
                                buffer.removeAll(keepingCapacity: false)
                                DispatchQueue.main.async {
                                    self?.serverURL = url
                                    self?.webView.load(URLRequest(url: url))
                                }
                                break
                            }
                        }
                    }
                }
            }

            if !loaded {
                let errText = self?.logQueue.sync {
                    String(data: self?.startupErrBuffer ?? Data(), encoding: .utf8)
                } ?? "未知错误"
                DispatchQueue.main.async {
                    self?.showError("本地编译引擎提前退出：\n\(errText)")
                }
            }
        }
    }

    private func showError(_ message: String) {
        let escaped = message
            .replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: "\n", with: "<br>")
        let html = """
        <!doctype html><html><body style="margin:0;padding:40px;background:#0e1117;color:#f87171;font-family:-apple-system,sans-serif;">
          <h2>Hachimitex 启动异常</h2>
          <pre style="white-space:pre-wrap;color:#e6ebf5;background:#161922;padding:16px;border-radius:8px;">\(escaped)</pre>
        </body></html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    // MARK: - Native window drag & double-click zoom from unified WebView toolbar
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "windowControl", let action = message.body as? String else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self = self, let win = self.window else { return }
            if action == "drag", let event = NSApp.currentEvent {
                win.performDrag(with: event)
            } else if action == "zoom" {
                win.performZoom(nil)
            } else if action == "theme-dark" {
                win.appearance = NSAppearance(named: .darkAqua)
                win.backgroundColor = NSColor(red: 0.11, green: 0.11, blue: 0.12, alpha: 1.0)
                self.pdfPopoutWindow?.appearance = NSAppearance(named: .darkAqua)
            } else if action == "theme-light" {
                win.appearance = NSAppearance(named: .aqua)
                win.backgroundColor = NSColor(red: 0.96, green: 0.96, blue: 0.97, alpha: 1.0)
                self.pdfPopoutWindow?.appearance = NSAppearance(named: .aqua)
            } else if action == "relaunch" {
                let bundlePath = Bundle.main.bundlePath
                if bundlePath.hasSuffix(".app") {
                    let task = Process()
                    task.executableURL = URL(fileURLWithPath: "/usr/bin/open")
                    task.arguments = ["-n", bundlePath]
                    try? task.run()
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                    NSApp.terminate(nil)
                }
            }
        }
    }

    // MARK: - Native secondary PDF pop-out window (local /pdf-viewer.html) & external browser links
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        if (url.host == "127.0.0.1" || url.host == "localhost") && url.path == "/pdf-viewer.html" {
            if let existingWin = pdfPopoutWindow, existingWin.isVisible, let existingWeb = pdfPopoutWebView {
                existingWin.makeKeyAndOrderFront(nil)
                existingWeb.load(URLRequest(url: url))
                return nil
            }
            let screenRect = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
            let w = min(920, screenRect.width * 0.56)
            let h = min(1000, screenRect.height * 0.90)
            let rect = NSRect(
                x: min(screenRect.maxX - w - 20, screenRect.midX + 40),
                y: screenRect.midY - h / 2,
                width: w,
                height: h
            )
            let popWin = NSWindow(
                contentRect: rect,
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered,
                defer: false
            )
            popWin.title = "Hachimitex — PDF 独立预览"
            popWin.minSize = NSSize(width: 520, height: 480)
            popWin.appearance = self.window.appearance
            popWin.isReleasedWhenClosed = false
            let popWeb = WKWebView(frame: popWin.contentView!.bounds, configuration: configuration)
            popWeb.autoresizingMask = [.width, .height]
            popWeb.uiDelegate = self
            popWin.contentView?.addSubview(popWeb)
            popWin.makeKeyAndOrderFront(nil)
            self.pdfPopoutWindow = popWin
            self.pdfPopoutWebView = popWeb
            return popWeb
        }
        if navigationAction.targetFrame == nil {
            NSWorkspace.shared.open(url)
        }
        return nil
    }

    // MARK: - Native JS alert / confirm / prompt dialogs inside WKWebView
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "Hachimitex"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "Hachimitex"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        completionHandler(alert.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = prompt
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        alert.window.initialFirstResponder = input
        if alert.runModal() == .alertFirstButtonReturn {
            completionHandler(input.stringValue)
        } else {
            completionHandler(nil)
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
