// An on-demand bridge to the signed-in, visible Safari or Chrome window.
// Run with /usr/bin/swift. The caller serializes GUI work across Git projects.
import AppKit
import ApplicationServices
import Foundation

struct Request: Decodable {
    let action: String
    let target: String?
    let expected_identity: String?
    let job_id: String?
    let prompt: String?
    let round: Int?
    let chat_url: String?
}

struct Response: Encodable {
    let target: String
    let outcome: String
    let identity: String
    let receipt: String
    let detail: String
    let chat_url: String?
    let reply_markdown: String?
    let reply_format: String?
    let round: Int?
}

struct Failure: Error {
    let detail: String
    init(_ detail: String) { self.detail = detail }
}

struct SavedPasteboardItem {
    let dataByType: [(NSPasteboard.PasteboardType, Data)]
}

struct TurnSegment {
    let role: String // "user" or "assistant"
    var normalizedText: String
    var markdownLines: [String]
    var copyButtons: [AXUIElement]
}

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success else { return nil }
    return value
}
func elementAttribute(_ element: AXUIElement, _ name: String) -> AXUIElement? {
    guard let value = attribute(element, name), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return (value as! AXUIElement)
}
func string(_ element: AXUIElement, _ name: String) -> String {
    attribute(element, name) as? String ?? ""
}
func intAttribute(_ element: AXUIElement, _ name: String) -> Int? {
    if let n = attribute(element, name) as? NSNumber { return n.intValue }
    if let s = attribute(element, name) as? String, let v = Int(s) { return v }
    return nil
}
func normalized(_ text: String) -> String {
    text.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
}
func draftMatches(_ actual: String, _ prompt: String) -> Bool {
    let value = actual.replacingOccurrences(of: "\r\n", with: "\n")
    let wanted = prompt.replacingOccurrences(of: "\r\n", with: "\n")
    return value == wanted || value == wanted + "\n" || (wanted.hasSuffix("\n") && value == String(wanted.dropLast()))
}
func labels(_ element: AXUIElement) -> [String] {
    [string(element, "AXTitle"), string(element, "AXDescription"), string(element, "AXHelp")]
        .map(normalized).filter { !$0.isEmpty }
}
func hasLabel(_ element: AXUIElement, _ allowed: [String]) -> Bool {
    labels(element).contains { allowed.contains($0.lowercased()) }
}
func children(_ element: AXUIElement) -> [AXUIElement] {
    attribute(element, "AXChildren") as? [AXUIElement] ?? []
}
func descendants(_ root: AXUIElement, stopAtWebArea: Bool = true, limit: Int = 8000) -> [AXUIElement] {
    var result: [AXUIElement] = []
    var stack = Array(children(root).reversed())
    while let item = stack.popLast(), result.count < limit {
        result.append(item)
        if !stopAtWebArea || string(item, "AXRole") != "AXWebArea" {
            stack.append(contentsOf: children(item).reversed())
        }
    }
    return result
}
func waitFor<T>(_ seconds: TimeInterval, _ probe: () throws -> T?) throws -> T? {
    let end = Date().addingTimeInterval(seconds)
    repeat {
        if let result = try probe() { return result }
        RunLoop.current.run(until: Date().addingTimeInterval(0.15))
    } while Date() < end
    return nil
}
func url(_ area: AXUIElement) -> URL? {
    attribute(area, "AXURL") as? URL
}
func key(_ app: NSRunningApplication, _ code: CGKeyCode, modifiers: CGEventFlags = []) throws {
    guard app.isActive else { throw Failure("Browser lost focus; stopped before typing.") }
    for down in [true, false] {
        guard let e = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down) else {
            throw Failure("macOS keyboard event unavailable.")
        }
        e.flags = modifiers
        e.postToPid(app.processIdentifier)
    }
}
func setString(_ e: AXUIElement, _ name: String, _ value: String) -> Bool {
    AXUIElementSetAttributeValue(e, name as CFString, value as CFString) == .success
}

func snapshotPasteboard(_ pb: NSPasteboard) -> [SavedPasteboardItem] {
    (pb.pasteboardItems ?? []).map { item in
        let pairs = item.types.compactMap { type -> (NSPasteboard.PasteboardType, Data)? in
            guard let data = item.data(forType: type) else { return nil }
            return (type, data)
        }
        return SavedPasteboardItem(dataByType: pairs)
    }
}

func restorePasteboard(_ pb: NSPasteboard, _ snapshot: [SavedPasteboardItem]) {
    pb.clearContents()
    guard !snapshot.isEmpty else { return }
    let items: [NSPasteboardItem] = snapshot.compactMap { saved in
        guard !saved.dataByType.isEmpty else { return nil }
        let item = NSPasteboardItem()
        for (type, data) in saved.dataByType {
            item.setData(data, forType: type)
        }
        return item
    }
    if !items.isEmpty {
        pb.writeObjects(items)
    }
}

func elementCenter(_ element: AXUIElement) -> CGPoint? {
    guard let posVal = attribute(element, kAXPositionAttribute),
          let sizeVal = attribute(element, kAXSizeAttribute),
          CFGetTypeID(posVal) == AXValueGetTypeID(),
          CFGetTypeID(sizeVal) == AXValueGetTypeID() else { return nil }
    var pos = CGPoint.zero
    var size = CGSize.zero
    guard AXValueGetValue(posVal as! AXValue, .cgPoint, &pos),
          AXValueGetValue(sizeVal as! AXValue, .cgSize, &size),
          size.width > 1, size.height > 1 else { return nil }
    return CGPoint(x: pos.x + size.width / 2.0, y: pos.y + size.height / 2.0)
}

func clickElement(_ element: AXUIElement) -> Bool {
    guard let pt = elementCenter(element),
          let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left),
          let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) else {
        return false
    }
    down.post(tap: .cghidEventTap)
    RunLoop.current.run(until: Date().addingTimeInterval(0.05))
    up.post(tap: .cghidEventTap)
    return true
}

func headingText(_ element: AXUIElement) -> String {
    var parts = labels(element)
    for c in children(element) where string(c, "AXRole") == "AXStaticText" {
        let t = normalized(string(c, "AXValue"))
        if !t.isEmpty { parts.append(t) }
    }
    return normalized(parts.joined(separator: " "))
}

func copyViaTurnButton(_ button: AXUIElement, allowClick: Bool = true) -> String? {
    let pb = NSPasteboard.general
    let saved = snapshotPasteboard(pb)
    defer { restorePasteboard(pb, saved) }
    let before = pb.changeCount
    _ = AXUIElementPerformAction(button, kAXPressAction as CFString)
    let firstEnd = Date().addingTimeInterval(0.9)
    while Date() < firstEnd {
        if pb.changeCount != before {
            if let text = pb.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                return text
            }
            return nil
        }
        RunLoop.current.run(until: Date().addingTimeInterval(0.1))
    }
    if allowClick && clickElement(button) {
        let secondEnd = Date().addingTimeInterval(0.9)
        while Date() < secondEnd {
            if pb.changeCount != before {
                if let text = pb.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                    return text
                }
                return nil
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.1))
        }
    }
    return nil
}

func turnMatches(_ normalizedTurnText: String, job: String, target: String, round: Int) -> Bool {
    guard normalizedTurnText.contains("Job ID: " + job) && normalizedTurnText.contains("Target: " + target) else {
        return false
    }
    if round <= 1 {
        return !normalizedTurnText.contains("Target: " + target + " Round: ")
    }
    let marker = "Target: " + target + " Round: " + String(round)
    return normalizedTurnText == marker || normalizedTurnText.contains(marker + " ") || normalizedTurnText.hasSuffix(marker)
}

final class Browser {
    let app: NSRunningApplication
    let ax: AXUIElement
    let service: String
    let host: String
    var expectedWindow: AXUIElement?

    init(target: String) throws {
        let parts = target.split(separator: "/").map(String.init)
        guard parts.count == 2, ["safari", "chrome"].contains(parts[0]), ["chatgpt", "gemini"].contains(parts[1]) else {
            throw Failure("Unsupported browser or service.")
        }
        service = parts[1]
        host = service == "gemini" ? "gemini.google.com" : "chatgpt.com"
        let bundleID = parts[0] == "chrome" ? "com.google.Chrome" : "com.apple.Safari"
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID).first else {
            throw Failure("Open the requested browser and its signed-in profile first.")
        }
        self.app = app
        ax = AXUIElementCreateApplication(app.processIdentifier)
        _ = AXUIElementSetMessagingTimeout(ax, 2)
    }

    func currentWindowElement() -> AXUIElement? {
        if let fw = elementAttribute(ax, "AXFocusedWindow") { return fw }
        if let mw = elementAttribute(ax, "AXMainWindow") { return mw }
        if let wins = attribute(ax, "AXWindows") as? [AXUIElement], let first = wins.first { return first }
        return nil
    }

    func activateAndFocusWindow() throws -> AXUIElement {
        _ = AXUIElementSetAttributeValue(ax, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
        _ = app.activate(options: [])
        guard let w = try waitFor(4, { () -> AXUIElement? in
            if !self.app.isActive {
                _ = AXUIElementSetAttributeValue(self.ax, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
                _ = self.app.activate(options: [])
            }
            guard self.app.isActive, let win = self.currentWindowElement() else { return nil }
            _ = AXUIElementPerformAction(win, kAXRaiseAction as CFString)
            return win
        }) else {
            throw Failure("Browser has no focused window. Return to the selected profile and try again.")
        }
        expectedWindow = w
        return w
    }

    func window() throws -> AXUIElement {
        guard app.isActive, let window = currentWindowElement() else {
            throw Failure("Browser has no focused window. Return to the selected profile and try again.")
        }
        if let expected = expectedWindow, !CFEqual(expected, window) {
            throw Failure("Browser window changed during the handoff.")
        }
        return window
    }

    func webArea(_ window: AXUIElement) -> AXUIElement? {
        descendants(window).first { string($0, "AXRole") == "AXWebArea" }
    }

    func approved(_ location: URL, fresh: Bool) -> Bool {
        guard location.scheme == "https", location.host == host, location.port == nil,
              location.user == nil, location.password == nil else { return false }
        if !fresh { return true }
        if service == "chatgpt" { return location.path.isEmpty || location.path == "/" }
        return location.path.range(of: #"^/(u/[0-9]+/)?app/?$"#, options: .regularExpression) != nil
    }

    func approvedConversation(_ location: URL) -> Bool {
        guard approved(location, fresh: false) else { return false }
        if service == "chatgpt" {
            return location.path.range(of: #"^/c/[A-Za-z0-9_-]+/?$"#, options: .regularExpression) != nil
        }
        return location.path.range(of: #"^/(u/[0-9]+/)?app/[A-Za-z0-9_-]+/?$"#, options: .regularExpression) != nil
    }

    func page(fresh: Bool) throws -> AXUIElement? {
        guard let area = webArea(try window()), let location = url(area), approved(location, fresh: fresh) else { return nil }
        return area
    }

    func navigateInNewTab(_ destination: String, fresh: Bool) throws -> AXUIElement {
        let w = try activateAndFocusWindow()
        let before = webArea(w)
        try key(app, 17, modifiers: .maskCommand) // New tab
        guard let address = try waitFor(4, { () throws -> AXUIElement? in
            let currentWindow = try self.window()
            let candidate: AXUIElement?
            if let focused = elementAttribute(self.ax, "AXFocusedUIElement"),
               string(focused, "AXRole") == "AXTextField",
               string(focused, "AXIdentifier") == "WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD" ||
                 hasLabel(focused, ["address and search bar", "地址和搜索栏", "url", "智能搜索栏", "smart search field"]) {
                candidate = focused
            } else {
                candidate = descendants(currentWindow, stopAtWebArea: true).first {
                    string($0, "AXRole") == "AXTextField" &&
                    (string($0, "AXIdentifier") == "WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD" ||
                     hasLabel($0, ["address and search bar", "地址和搜索栏", "url", "智能搜索栏", "smart search field"]))
                }
            }
            guard let field = candidate else { return nil }
            if let old = before, let current = self.webArea(currentWindow), CFEqual(old, current) { return nil }
            return field
        }) else { throw Failure("Could not verify a fresh tab and its native address field.") }

        RunLoop.current.run(until: Date().addingTimeInterval(0.2))
        var addressVerified = false
        for _ in 0..<2 {
            _ = AXUIElementSetAttributeValue(address, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            RunLoop.current.run(until: Date().addingTimeInterval(0.1))
            if setString(address, "AXValue", destination) {
                let matched = try waitFor(0.7, { () -> Bool? in
                    let val = string(address, "AXValue").trimmingCharacters(in: .whitespacesAndNewlines)
                    guard val == destination || ("https://" + val) == destination else { return nil }
                    if let focused = elementAttribute(self.ax, "AXFocusedUIElement"), CFEqual(focused, address) {
                        return true
                    }
                    return nil
                })
                if matched == true {
                    addressVerified = true
                    break
                }
            }
        }
        guard addressVerified else {
            throw Failure("Could not verify the fixed navigation address.")
        }
        try key(app, 36)
        guard let area = try waitFor(18, { try self.page(fresh: fresh) }) else {
            throw Failure("The browser did not reach the approved HTTPS page.")
        }
        return area
    }

    func openFresh(temporary: Bool = false) throws -> AXUIElement {
        let w = try activateAndFocusWindow()
        var path = service == "gemini" ? "/app" : "/"
        if service == "gemini", let previous = webArea(w), let current = url(previous),
           approved(current, fresh: false), let accountPrefix = current.path.range(of: #"^/u/[0-9]+/"#, options: .regularExpression) {
            path = String(current.path[accountPrefix]) + "app"
        }
        let destination = "https://" + host + path + (temporary ? "?temporary-chat=true" : "")
        return try navigateInNewTab(destination, fresh: true)
    }

    func tabButtons(_ window: AXUIElement) -> [AXUIElement] {
        descendants(window, stopAtWebArea: true).filter {
            string($0, "AXRole") == "AXRadioButton"
        }
    }

    func locateConversation(job: String, target: String, chatURL: String?, expected: String?, allowOpenURL: Bool = true) throws -> (AXUIElement, String) {
        let w = try activateAndFocusWindow()
        if let current = try page(fresh: false), ownTurn(current, job: job, target: target, round: 1) {
            let id = try waitFor(6, { try? self.account(descendants(current), expected: expected) })
            guard let id else { throw Failure("The signed-in account could not be matched to this conversation.") }
            return (current, id)
        }

        let allTabs = tabButtons(w).reversed()
        let serviceHint = service == "gemini" ? "gemini" : "chatgpt"
        let prioritized = allTabs.filter { tab in
            let t = labels(tab).joined(separator: " ").lowercased()
            return t.contains(serviceHint) || t.contains("job id:") || t.contains(job.lowercased()) || t.contains("临时聊天")
        }
        let orderedTabs = prioritized + allTabs.filter { tab in
            !prioritized.contains(where: { CFEqual($0, tab) })
        }
        for tab in orderedTabs {
            guard AXUIElementPerformAction(tab, kAXPressAction as CFString) == .success else { continue }
            RunLoop.current.run(until: Date().addingTimeInterval(0.35))
            guard let candidate = try page(fresh: false) else { continue }
            if ownTurn(candidate, job: job, target: target, round: 1) {
                guard let id = try waitFor(6, { try? self.account(descendants(candidate), expected: expected) }) else {
                    throw Failure("The signed-in account in the matched tab differs from its saved binding.")
                }
                return (candidate, id)
            }
        }

        if allowOpenURL, let raw = chatURL?.trimmingCharacters(in: .whitespacesAndNewlines),
           let parsed = URL(string: raw), approvedConversation(parsed) {
            _ = try navigateInNewTab(parsed.absoluteString, fresh: false)
            guard let verified = try waitFor(12, { () throws -> AXUIElement? in
                guard let live = try self.page(fresh: false),
                      self.ownTurn(live, job: job, target: target, round: 1) else { return nil }
                return live
            }) else {
                throw Failure("Opened the recorded conversation URL, but the original Job ID and Target were not found.")
            }
            guard let id = try waitFor(6, { try? self.account(descendants(verified), expected: expected) }) else {
                throw Failure("The signed-in account on the reopened conversation could not be matched.")
            }
            return (verified, id)
        }

        throw Failure("Could not locate an open tab (or recorded conversation URL) containing Job ID \(job) for \(target).")
    }

    func composer(_ elements: [AXUIElement]) -> AXUIElement? {
        let edits = elements.filter { ["AXTextArea", "AXTextField"].contains(string($0, "AXRole")) }
        if service == "chatgpt", let field = edits.first(where: { string($0, "AXDOMIdentifier") == "prompt-textarea" }) {
            return field
        }
        return edits.first {
            let name = labels($0).joined(separator: " ").lowercased()
            return ["enter a prompt for gemini", "ask gemini", "问问 gemini", "向 gemini", "为 gemini 输入提示", "输入提示", "ask anything", "message chatgpt", "ask chatgpt", "询问 chatgpt", "询问任何问题", "有问题", "有任何问题", "想问什么", "发送消息给 chatgpt", "reply", "回复"].contains(where: name.contains)
        }
    }

    func account(_ elements: [AXUIElement], expected: String?) throws -> String {
        if service == "gemini" {
            for e in elements where ["AXLink", "AXButton", "AXPopUpButton"].contains(string(e, "AXRole")) {
                for title in labels(e) where ["google account", "google 账号", "google 帐号", "google 帳戶", "google アカウント"].contains(where: title.lowercased().hasPrefix) {
                    guard let match = title.range(of: #"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"#, options: .regularExpression) else { continue }
                    let email = String(title[match])
                    if let expected, expected.caseInsensitiveCompare(email) != .orderedSame { throw Failure("The active Gemini identity differs from its saved binding.") }
                    return expected ?? email
                }
            }
            throw Failure("Gemini did not expose a signed-in account on this page.")
        }
        let sessionEntry = elements.contains { e in
            ["AXLink", "AXButton", "AXPopUpButton"].contains(string(e, "AXRole")) &&
                hasLabel(e, ["log in", "login", "sign in", "sign up for free", "登录", "登入", "免费注册", "免費註冊"])
        }
        guard !sessionEntry else { throw Failure("ChatGPT is showing a sign-in screen.") }
        let profile = elements.first { e in
            ["AXButton", "AXPopUpButton"].contains(string(e, "AXRole")) &&
            (hasLabel(e, ["open profile menu", "打开个人资料菜单", "开启用户菜单", "打開個人資料選單", "打开个人资料菜单栏", "打开帐户菜单", "打开账户菜单", "打开个人菜单", "open account menu", "profile menu"]))
        }
        guard let profile else { throw Failure("ChatGPT did not expose its signed-in profile menu.") }
        if let expected {
            if labels(profile).contains(where: { $0.caseInsensitiveCompare(expected) == .orderedSame }) { return expected }
            throw Failure("This ChatGPT profile does not expose the saved identity in its profile control; the named binding could not be verified.")
        }
        return "Current signed-in ChatGPT account"
    }

    func blank(_ field: AXUIElement) -> Bool {
        let value = string(field, "AXValue")
        if value.isEmpty || value == "\n" || value == "\r\n" { return true }
        let classes = attribute(field, "AXDOMClassList") as? [String] ?? []
        if service == "gemini", classes.contains("ql-blank"),
           let placeholder = children(field).first,
           let decorative = children(placeholder).first,
           string(decorative, "AXRole") == "AXStaticText",
           normalized(string(decorative, "AXValue")) == normalized(value) { return true }
        return false
    }

    func form(expected: String?, temporary: Bool = false) throws -> (AXUIElement, AXUIElement, String) {
        _ = try openFresh(temporary: temporary)
        guard try waitFor(16, { () throws -> Bool? in
            guard let area = try self.page(fresh: true), self.composer(descendants(area)) != nil else { return nil }
            return true
        }) != nil else { throw Failure("The new chat composer was not found in the visible page.") }
        RunLoop.current.run(until: Date().addingTimeInterval(1.2))
        guard let area = try page(fresh: true), let field = composer(descendants(area)) else {
            throw Failure("The visible new-chat page changed while loading.")
        }
        guard let identity = try waitFor(6, { try? self.account(descendants(area), expected: expected) }) else {
            throw Failure("The signed-in account could not be matched to this request.")
        }
        guard blank(field) else {
            if service == "chatgpt" && !temporary {
                return try form(expected: expected, temporary: true)
            }
            throw Failure("The new tab contains a draft; it was preserved.")
        }
        return (area, field, identity)
    }

    func stillEditing(_ area: AXUIElement, _ field: AXUIElement, fresh: Bool = true) throws {
        guard let current = try page(fresh: fresh), CFEqual(area, current),
              let actual = composer(descendants(current)), CFEqual(field, actual) else {
            throw Failure("The active tab, site or composer changed.")
        }
    }

    func insert(_ prompt: String, area: AXUIElement, field: AXUIElement, fresh: Bool = true) throws {
        try stillEditing(area, field, fresh: fresh)
        guard AXUIElementSetAttributeValue(field, kAXFocusedAttribute as CFString, kCFBooleanTrue) == .success else {
            throw Failure("Could not focus the chat composer.")
        }
        guard let focused = elementAttribute(ax, "AXFocusedUIElement"), CFEqual(focused, field) else {
            throw Failure("Browser did not focus the verified chat composer.")
        }
        guard blank(field) else { throw Failure("A saved draft appeared. It was preserved.") }
        if setString(field, "AXSelectedText", prompt) {
            _ = try waitFor(0.7, { draftMatches(string(field, "AXValue"), prompt) ? true : nil })
        }
        if !draftMatches(string(field, "AXValue"), prompt) && blank(field) {
            try stillEditing(area, field, fresh: fresh)
            if setString(field, "AXValue", prompt) {
                _ = try waitFor(0.7, { draftMatches(string(field, "AXValue"), prompt) ? true : nil })
            }
        }
        if !draftMatches(string(field, "AXValue"), prompt) && blank(field) {
            try stillEditing(area, field, fresh: fresh)
            guard let focused = elementAttribute(ax, "AXFocusedUIElement"), CFEqual(focused, field),
                  app.isActive else { throw Failure("The editor lost focus before text entry.") }
            let units = Array(prompt.utf16)
            guard units.count <= 32767 else { throw Failure("The message exceeds the keyboard text insertion limit.") }
            for down in [true, false] {
                guard let e = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) else {
                    throw Failure("macOS keyboard text insertion is unavailable.")
                }
                e.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
                e.postToPid(app.processIdentifier)
            }
            _ = try waitFor(1.5, { draftMatches(string(field, "AXValue"), prompt) ? true : nil })
        }
        guard draftMatches(string(field, "AXValue"), prompt) else {
            throw Failure("Could not verify the complete question in the chat composer; inspect its draft.")
        }
    }

    func sendControl(_ area: AXUIElement) -> AXUIElement? {
        descendants(area).first { e in
            string(e, "AXRole") == "AXButton" && attribute(e, "AXEnabled") as? Bool == true &&
            (hasLabel(e, ["send", "send message", "send prompt", "send (enter)", "submit prompt", "发送", "发送提示", "发送消息", "傳送", "傳送訊息", "发送提示词", "プロンプトを送信する", "メッセージを送信"]))
        }
    }

    func isGenerating(_ area: AXUIElement) -> Bool {
        descendants(area).contains { e in
            string(e, "AXRole") == "AXButton" && (attribute(e, "AXEnabled") as? Bool ?? true) &&
            hasLabel(e, ["stop", "stop response", "stop streaming", "stop generating", "停止", "停止回答", "停止生成", "停止流式传输", "停止回应", "停止回應", "回答を停止", "生成を停止"])
        }
    }

    func isUserHeading(_ name: String) -> Bool {
        let lower = name.lowercased()
        return ["you said", "you wrote", "你说", "你說", "您说", "あなた:"].contains(where: lower.hasPrefix)
    }

    func isAssistantHeading(_ name: String) -> Bool {
        let lower = name.lowercased()
        return ["gemini said", "gemini 说", "gemini 說", "gemini の回答", "chatgpt said", "chatgpt 说", "chatgpt 說", "chatgpt の回答"].contains(where: lower.hasPrefix)
    }

    func isTurnCopyButton(_ element: AXUIElement) -> Bool {
        guard string(element, "AXRole") == "AXButton" else { return false }
        return hasLabel(element, ["copy", "copy response", "copy message", "copy turn", "复制", "复制回复", "复制消息", "复制回答", "複製", "複製回覆", "コピー", "回答をコピー"])
    }

    func parseConversation(_ area: AXUIElement) -> [TurnSegment] {
        var segments: [TurnSegment] = []
        var currentRole: String?
        var rawTokens: [String] = []
        var mdLines: [String] = []
        var copyBtns: [AXUIElement] = []

        func flush() {
            guard let role = currentRole else { return }
            segments.append(TurnSegment(
                role: role,
                normalizedText: normalized(rawTokens.joined(separator: " ")),
                markdownLines: mdLines,
                copyButtons: copyBtns
            ))
            currentRole = nil
            rawTokens = []
            mdLines = []
            copyBtns = []
        }

        func walk(_ e: AXUIElement, depth: Int) {
            let role = string(e, "AXRole")
            if ["AXTextArea", "AXTextField", "AXWebArea"].contains(role) || depth > 55 { return }
            if role == "AXHeading" {
                let headingLabel = headingText(e)
                if isUserHeading(headingLabel) {
                    flush()
                    currentRole = "user"
                    rawTokens.append(headingLabel)
                    return
                }
                if isAssistantHeading(headingLabel) {
                    flush()
                    currentRole = "assistant"
                    return
                }
                if currentRole == "assistant" {
                    let lower = headingLabel.lowercased()
                    if ["最新一条回复", "latest response", "conversation with gemini"].contains(lower) {
                        return
                    }
                    let level = max(1, min(6, intAttribute(e, "AXValue") ?? 3))
                    if !headingLabel.isEmpty {
                        mdLines.append(String(repeating: "#", count: level) + " " + headingLabel)
                        rawTokens.append(headingLabel)
                    }
                    return
                }
            }

            if currentRole == "user" && role == "AXStaticText" {
                let piece = string(e, "AXValue") + " " + labels(e).joined(separator: " ")
                rawTokens.append(piece)
            } else if currentRole == "assistant" {
                if isTurnCopyButton(e) {
                    copyBtns.append(e)
                } else if role == "AXStaticText" {
                    let val = string(e, "AXValue").trimmingCharacters(in: .whitespacesAndNewlines)
                    if !val.isEmpty {
                        rawTokens.append(val)
                        if mdLines.last != val {
                            mdLines.append(val)
                        }
                    }
                }
            }

            for c in children(e) {
                walk(c, depth: depth + 1)
            }
        }

        for c in children(area) {
            walk(c, depth: 0)
        }
        flush()
        return segments
    }

    func ownTurn(_ area: AXUIElement, job: String, target: String, round: Int = 1) -> Bool {
        var inTurn = false
        var texts: [String] = []
        func matched() -> Bool {
            turnMatches(normalized(texts.joined(separator: " ")), job: job, target: target, round: round)
        }
        func scan(_ e: AXUIElement, depth: Int) -> Bool {
            let role = string(e, "AXRole")
            if ["AXTextArea", "AXTextField", "AXWebArea"].contains(role) || depth > 50 { return false }
            if role == "AXHeading" {
                if matched() { return true }
                texts = []
                let name = headingText(e)
                inTurn = isUserHeading(name)
                if inTurn { texts.append(name) }
            }
            if inTurn && role == "AXStaticText" {
                texts.append(string(e, "AXValue") + " " + labels(e).joined(separator: " "))
                if matched() { return true }
            }
            if matched() { return true }
            for c in children(e) { if scan(c, depth: depth + 1) { return true } }
            return false
        }
        for c in children(area) { if scan(c, depth: 0) { return true } }
        return false
    }

    func assistantSegment(in area: AXUIElement, job: String, target: String, round: Int) -> (foundUser: Bool, assistant: TurnSegment?) {
        let segments = parseConversation(area)
        guard let idx = segments.lastIndex(where: { $0.role == "user" && turnMatches($0.normalizedText, job: job, target: target, round: round) }) else {
            return (false, nil)
        }
        if idx + 1 < segments.count, segments[idx + 1].role == "assistant" {
            return (true, segments[idx + 1])
        }
        return (true, nil)
    }

    func submitVerifiedDraft(area: AXUIElement, field: AXUIElement, button: AXUIElement, job: String, target: String, round: Int) throws {
        let pressed = AXUIElementPerformAction(button, kAXPressAction as CFString) == .success
        func submissionObserved() throws -> Bool? {
            guard let live = try self.page(fresh: false) else { return nil }
            if self.ownTurn(live, job: job, target: target, round: round) { return true }
            if self.isGenerating(live) { return true }
            if let liveField = self.composer(descendants(live)), self.blank(liveField) { return true }
            return nil
        }
        if try waitFor(1.8, submissionObserved) != nil {
            return
        }
        // Only if the draft is STILL unsubmitted in the composer and Send is still enabled,
        // AXPress was a React/DOM no-op; click the verified Send button center, then Return as last resort.
        if let live = try page(fresh: false),
           let liveField = composer(descendants(live)),
           !blank(liveField),
           let liveButton = sendControl(live),
           app.isActive {
            _ = clickElement(liveButton)
            if try waitFor(1.8, submissionObserved) != nil {
                return
            }
        }
        if let live = try page(fresh: false),
           let liveField = composer(descendants(live)),
           !blank(liveField),
           sendControl(live) != nil,
           app.isActive {
            _ = AXUIElementSetAttributeValue(liveField, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            RunLoop.current.run(until: Date().addingTimeInterval(0.1))
            try key(app, 36)
            return
        }
        if !pressed {
            throw Failure("The browser did not confirm processing the Send button. Check the conversation before any retry.")
        }
    }

    func bestConversationURL(fallback: String?) -> String? {
        if let w = try? window(), let area = webArea(w), let live = url(area), approved(live, fresh: false) {
            if approvedConversation(live) { return live.absoluteString }
            return fallback ?? live.absoluteString
        }
        return fallback
    }
}

var target = ""
var identity = ""
var submitted = false
var activeRound: Int? = nil
var knownChatURL: String? = nil

func reply(_ outcome: String, _ detail: String, receipt: String = "", replyMarkdown: String? = nil, replyFormat: String? = nil) {
    let response = Response(
        target: target,
        outcome: outcome,
        identity: identity,
        receipt: receipt,
        detail: detail,
        chat_url: knownChatURL,
        reply_markdown: replyMarkdown,
        reply_format: replyFormat,
        round: activeRound
    )
    if let data = try? JSONEncoder().encode(response) {
        FileHandle.standardOutput.write(data)
        print()
    }
}

do {
    let r = try JSONDecoder().decode(Request.self, from: FileHandle.standardInput.readDataToEndOfFile())
    target = r.target ?? ""
    activeRound = r.round
    knownChatURL = r.chat_url

    let trusted: Bool
    if r.action == "request-permission" {
        let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true]
        trusted = AXIsProcessTrustedWithOptions(options as CFDictionary)
    } else {
        trusted = AXIsProcessTrusted()
    }
    guard trusted else {
        throw Failure("macOS Accessibility access is required for the application launching this command (Antigravity). Enable it in System Settings → Privacy & Security → Accessibility, then retry.")
    }
    if ["doctor", "request-permission"].contains(r.action) {
        reply("ready", "macOS Accessibility is available.")
        exit(0)
    }
    guard ["inspect", "send", "followup", "collect", "reconcile"].contains(r.action) else {
        throw Failure("Unsupported action.")
    }

    let job = r.job_id ?? ""
    let prompt = r.prompt ?? ""
    let round = r.round ?? 1
    activeRound = round

    if ["send", "followup", "collect", "reconcile"].contains(r.action), r.action != "inspect" {
        guard !job.isEmpty, job.range(of: #"^[A-Za-z0-9_-]+$"#, options: .regularExpression) != nil else {
            throw Failure("Valid job_id is required.")
        }
    }

    if r.action == "send" {
        let header = "Job ID: " + job + "\nTarget: " + target + "\n\n"
        guard prompt.hasPrefix(header),
              !prompt.dropFirst(header.count).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw Failure("Job and target markers must match the outgoing question.")
        }
    } else if r.action == "followup" {
        guard round >= 2 else { throw Failure("Follow-up round must be 2 or greater.") }
        let header = "Job ID: " + job + "\nTarget: " + target + "\nRound: " + String(round) + "\n\n"
        guard prompt.hasPrefix(header),
              !prompt.dropFirst(header.count).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw Failure("Job, target, and round markers must match the outgoing follow-up question.")
        }
    }

    let b = try Browser(target: target)

    if r.action == "inspect" {
        let (_, _, id) = try b.form(expected: r.expected_identity)
        identity = id
        reply("ready", "Fresh signed-in chat verified.")
        exit(0)
    }

    if r.action == "reconcile" {
        if let (area, id) = try? b.locateConversation(job: job, target: target, chatURL: r.chat_url, expected: r.expected_identity, allowOpenURL: true) {
            identity = id
            knownChatURL = b.bestConversationURL(fallback: r.chat_url)
            if b.ownTurn(area, job: job, target: target, round: round) {
                reply("sent", "Found the matching authored turn in the browser conversation.", receipt: "Reconciled visible turn for Job ID \(job), Target \(target), Round \(round).")
                exit(0)
            }
        }
        reply("not-found", "No matching authored turn was found in open tabs or recorded conversation URL.")
        exit(0)
    }

    if r.action == "collect" {
        let (area, id) = try b.locateConversation(job: job, target: target, chatURL: r.chat_url, expected: r.expected_identity, allowOpenURL: true)
        identity = id
        knownChatURL = b.bestConversationURL(fallback: r.chat_url)

        if b.isGenerating(area) {
            reply("generating", "The web model is still generating its response.", receipt: "Stop button is active.")
            exit(0)
        }
        let first = b.assistantSegment(in: area, job: job, target: target, round: round)
        guard first.foundUser else {
            reply("not-sent", "The target conversation does not contain the authored turn for Round \(round).")
            exit(1)
        }
        guard let seg1 = first.assistant, !seg1.normalizedText.isEmpty, !seg1.copyButtons.isEmpty else {
            reply("generating", "Assistant reply or its completion toolbar is not ready yet.")
            exit(0)
        }

        // Confirm stability across a short interval so thinking/streaming transitions are never truncated.
        RunLoop.current.run(until: Date().addingTimeInterval(1.2))
        guard let liveArea = try b.page(fresh: false) else {
            throw Failure("The conversation tab changed while verifying reply stability.")
        }
        knownChatURL = b.bestConversationURL(fallback: knownChatURL)
        if b.isGenerating(liveArea) {
            reply("generating", "The web model resumed generating.", receipt: "Stop button appeared during stability check.")
            exit(0)
        }
        let second = b.assistantSegment(in: liveArea, job: job, target: target, round: round)
        guard let seg2 = second.assistant, seg2.normalizedText == seg1.normalizedText, let copyBtn = seg2.copyButtons.last else {
            reply("generating", "Assistant reply text is still stabilizing.")
            exit(0)
        }

        if let copied = copyViaTurnButton(copyBtn) {
            reply(
                "collected",
                "Collected completed Markdown reply via turn copy control.",
                receipt: "Verified stable completed turn and copied Markdown for Round \(round).",
                replyMarkdown: copied,
                replyFormat: "markdown-clipboard"
            )
            exit(0)
        }

        let fallbackMD = seg2.markdownLines.joined(separator: "\n\n").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !fallbackMD.isEmpty else {
            reply("generating", "Assistant reply body could not be read yet.")
            exit(0)
        }
        reply(
            "collected",
            "Collected completed reply from Accessibility tree.",
            receipt: "Verified stable completed turn with copy toolbar for Round \(round).",
            replyMarkdown: fallbackMD,
            replyFormat: "ax-structured"
        )
        exit(0)
    }

    if r.action == "followup" {
        let (area, id) = try b.locateConversation(job: job, target: target, chatURL: r.chat_url, expected: r.expected_identity, allowOpenURL: true)
        identity = id
        knownChatURL = b.bestConversationURL(fallback: r.chat_url)
        if b.isGenerating(area) {
            throw Failure("The conversation is still generating a response; wait for completion before sending a follow-up.")
        }
        if b.ownTurn(area, job: job, target: target, round: round) {
            throw Failure("Round \(round) already appears in this conversation; skipped duplicate submission.")
        }
        guard let field = b.composer(descendants(area)) else {
            throw Failure("Could not locate the reply composer in the existing conversation.")
        }
        guard b.blank(field) else {
            throw Failure("The existing conversation composer contains an unsent draft; it was preserved.")
        }
        try b.insert(prompt, area: area, field: field, fresh: false)
        guard let button = try waitFor(4, { () throws -> AXUIElement? in
            try b.stillEditing(area, field, fresh: false)
            return b.sendControl(area)
        }) else { throw Failure("No enabled Send button appeared for the follow-up. The question remains a draft.") }
        try b.stillEditing(area, field, fresh: false)
        guard try b.account(descendants(area), expected: r.expected_identity) == identity else {
            throw Failure("The signed-in identity changed during the follow-up.")
        }
        guard draftMatches(string(field, "AXValue"), prompt) else {
            throw Failure("The verified follow-up draft changed before submission.")
        }
        submitted = true
        try b.submitVerifiedDraft(area: area, field: field, button: button, job: job, target: target, round: round)
        guard try waitFor(15, { () throws -> Bool? in
            guard let live = try b.page(fresh: false), b.ownTurn(live, job: job, target: target, round: round) else { return nil }
            return true
        }) != nil else {
            throw Failure("The Send button was pressed; a matching authored turn for Round \(round) could not be verified.")
        }
        knownChatURL = b.bestConversationURL(fallback: knownChatURL)
        reply("sent", "Verified follow-up Round \(round) in the existing conversation.", receipt: "The new authored message contains the matching Job ID, Target, and Round \(round).")
        exit(0)
    }

    // Default: r.action == "send" (Round 1 in a fresh tab)
    let (area, field, id) = try b.form(expected: r.expected_identity)
    identity = id
    try b.insert(prompt, area: area, field: field, fresh: true)
    guard let button = try waitFor(4, { () throws -> AXUIElement? in
        try b.stillEditing(area, field, fresh: true)
        return b.sendControl(area)
    }) else { throw Failure("No enabled Send button appeared. The question remains a draft.") }
    try b.stillEditing(area, field, fresh: true)
    guard try b.account(descendants(area), expected: r.expected_identity) == identity else {
        throw Failure("The signed-in identity changed during the handoff.")
    }
    guard draftMatches(string(field, "AXValue"), prompt) else {
        throw Failure("The verified draft changed before submission.")
    }
    submitted = true
    try b.submitVerifiedDraft(area: area, field: field, button: button, job: job, target: target, round: 1)
    guard try waitFor(15, { () throws -> Bool? in
        guard let live = try b.page(fresh: false), b.ownTurn(live, job: job, target: target, round: 1) else { return nil }
        return true
    }) != nil else {
        throw Failure("The Send button was pressed; a matching authored turn could not be verified.")
    }
    // Wait briefly for SPA router to assign the permanent conversation path (/app/<id> or /c/<id>) if available.
    if let assigned = try waitFor(2.5, { () -> String? in
        guard let live = try? b.page(fresh: false), let u = url(live), b.approvedConversation(u) else { return nil }
        return u.absoluteString
    }) {
        knownChatURL = assigned
    } else {
        knownChatURL = b.bestConversationURL(fallback: nil)
    }
    reply("sent", "Verified the outgoing turn in the selected browser.", receipt: "The new authored message contains the matching Job ID and Target.")
} catch {
    reply(submitted ? "uncertain" : "not-sent", (error as? Failure)?.detail ?? "Invalid native bridge request.")
    exit(1)
}
