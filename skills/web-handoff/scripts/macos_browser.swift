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
}
struct Response: Encodable {
    let target: String
    let outcome: String
    let identity: String
    let receipt: String
    let detail: String
}
struct Failure: Error {
    let detail: String
    init(_ detail: String) { self.detail = detail }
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
func descendants(_ root: AXUIElement, stopAtWebArea: Bool = true) -> [AXUIElement] {
    var result: [AXUIElement] = []
    var stack = Array(children(root).reversed())
    while let item = stack.popLast(), result.count < 6000 {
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
    func window() throws -> AXUIElement {
        guard app.isActive, let window = elementAttribute(ax, "AXFocusedWindow") else {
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
    func page(fresh: Bool) throws -> AXUIElement? {
        guard let area = webArea(try window()), let location = url(area), approved(location, fresh: fresh) else { return nil }
        return area
    }
    func openFresh(temporary: Bool = false) throws -> AXUIElement {
        _ = app.activate(options: [])
        guard try waitFor(4, { self.app.isActive ? true : nil }) != nil else {
            throw Failure("macOS could not bring the browser to the foreground.")
        }
        let w = try window()
        expectedWindow = w
        var path = service == "gemini" ? "/app" : "/"
        if service == "gemini", let previous = webArea(w), let current = url(previous),
           approved(current, fresh: false), let accountPrefix = current.path.range(of: #"^/u/[0-9]+/"#, options: .regularExpression) {
            path = String(current.path[accountPrefix]) + "app"
        }
        let before = webArea(w)
        try key(app, 17, modifiers: .maskCommand) // New tab
        guard let address = try waitFor(4, { () throws -> AXUIElement? in
            let currentWindow = try self.window()
            guard let focused = elementAttribute(self.ax, "AXFocusedUIElement"),
                  string(focused, "AXRole") == "AXTextField",
                  string(focused,"AXIdentifier") == "WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD" ||
                    hasLabel(focused, ["address and search bar", "地址和搜索栏", "url", "智能搜索栏", "smart search field"]) else { return nil }
            if let old = before, let current = self.webArea(currentWindow), CFEqual(old, current) { return nil }
            return focused
        }) else { throw Failure("Could not verify a fresh tab and its native address field.") }
        let destination = "https://" + host + path + (temporary ? "?temporary-chat=true" : "")
        guard setString(address, "AXValue", destination),
              string(address, "AXValue") == destination,
              let focused = elementAttribute(ax, "AXFocusedUIElement"), CFEqual(focused, address) else {
            throw Failure("Could not verify the fixed navigation address.")
        }
        try key(app, 36) // Navigate using the browser's address field.
        guard let area = try waitFor(18, { try self.page(fresh: true) }) else {
            throw Failure("The browser did not reach the approved HTTPS new-chat page.")
        }
        return area
    }

    func composer(_ elements: [AXUIElement]) -> AXUIElement? {
        let edits = elements.filter { ["AXTextArea","AXTextField"].contains(string($0, "AXRole")) }
        if service == "chatgpt", let field = edits.first(where: { string($0, "AXDOMIdentifier") == "prompt-textarea" }) {
            return field
        }
        return edits.first {
            let name = labels($0).joined(separator: " ").lowercased()
            return ["enter a prompt for gemini", "ask gemini", "问问 gemini", "向 gemini", "输入提示", "ask anything", "message chatgpt", "ask chatgpt", "询问 chatgpt", "询问任何问题", "有问题", "有任何问题", "想问什么", "发送消息给 chatgpt"].contains(where: name.contains)
        }
    }
    func account(_ elements: [AXUIElement], expected: String?) throws -> String {
        if service == "gemini" {
            for e in elements where ["AXLink","AXButton","AXPopUpButton"].contains(string(e, "AXRole")) {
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
            ["AXLink","AXButton","AXPopUpButton"].contains(string(e,"AXRole")) &&
                hasLabel(e, ["log in", "login", "sign in", "sign up for free", "登录", "登入", "免费注册", "免費註冊"])
        }
        guard !sessionEntry else { throw Failure("ChatGPT is showing a sign-in screen.") }
        let profile = elements.first { e in
            ["AXButton","AXPopUpButton"].contains(string(e,"AXRole")) &&
            (hasLabel(e, ["open profile menu","打开个人资料菜单","开启用户菜单","打開個人資料選單","打开个人资料菜单栏","打开帐户菜单","打开账户菜单","打开个人菜单","open account menu","profile menu"]))
        }
        guard let profile else { throw Failure("ChatGPT did not expose its signed-in profile menu.") }
        if let expected {
            if labels(profile).contains(where: { $0.caseInsensitiveCompare(expected) == .orderedSame }) { return expected }
            throw Failure("This ChatGPT profile does not expose the saved identity in its profile control; the named binding could not be verified.")
        }
        return "Current signed-in ChatGPT account"
    }

    func blank(_ field: AXUIElement) -> Bool {
        let value = string(field,"AXValue")
        // Accessibility adapters sometimes include the editor's structural final newline.
        if value.isEmpty || value == "\n" || value == "\r\n" { return true }
        let classes = attribute(field,"AXDOMClassList") as? [String] ?? []
        if service == "gemini", classes.contains("ql-blank"),
           let placeholder = children(field).first,
           let decorative = children(placeholder).first,
           string(decorative,"AXRole") == "AXStaticText",
           normalized(string(decorative,"AXValue")) == normalized(value) { return true }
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
        guard let identity = try waitFor(6, { try? self.account(descendants(area), expected:expected) }) else {
            throw Failure("The signed-in account could not be matched to this request.")
        }
        guard blank(field) else {
            if service == "chatgpt" && !temporary {
                return try form(expected: expected, temporary: true)
            }
            throw Failure("The new tab contains a draft; it was preserved.")
        }
        return (area,field,identity)
    }

    func stillEditing(_ area: AXUIElement, _ field: AXUIElement) throws {
        guard let current = try page(fresh: true), CFEqual(area,current),
              let actual = composer(descendants(current)), CFEqual(field,actual) else {
            throw Failure("The active tab, site or composer changed.")
        }
    }
    func insert(_ prompt: String, area: AXUIElement, field: AXUIElement) throws {
        try stillEditing(area, field)
        guard AXUIElementSetAttributeValue(field,kAXFocusedAttribute as CFString,kCFBooleanTrue) == .success else {
            throw Failure("Could not focus the new-chat composer.")
        }
        guard let focused = elementAttribute(ax, "AXFocusedUIElement"), CFEqual(focused,field) else {
            throw Failure("Browser did not focus the verified chat composer.")
        }
        guard blank(field) else { throw Failure("A saved draft appeared. It was preserved.") }
        if setString(field, "AXSelectedText", prompt) {
            _ = try waitFor(0.7, { draftMatches(string(field,"AXValue"),prompt) ? true : nil })
        }
        if !draftMatches(string(field,"AXValue"),prompt) && blank(field) {
            try stillEditing(area,field)
            if setString(field, "AXValue", prompt) {
                _ = try waitFor(0.7, { draftMatches(string(field,"AXValue"),prompt) ? true : nil })
            }
        }
        if !draftMatches(string(field,"AXValue"),prompt) && blank(field) {
            try stillEditing(area,field)
            guard let focused = elementAttribute(ax,"AXFocusedUIElement"), CFEqual(focused,field),
                  app.isActive else { throw Failure("The editor lost focus before text entry.") }
            let units = Array(prompt.utf16)
            guard units.count <= 32767 else { throw Failure("The message exceeds the keyboard text insertion limit.") }
            for down in [true,false] {
                guard let e = CGEvent(keyboardEventSource:nil,virtualKey:0,keyDown:down) else {
                    throw Failure("macOS keyboard text insertion is unavailable.")
                }
                e.keyboardSetUnicodeString(stringLength:units.count, unicodeString:units)
                e.postToPid(app.processIdentifier)
            }
            _ = try waitFor(1.5, { draftMatches(string(field,"AXValue"),prompt) ? true : nil })
        }
        guard draftMatches(string(field,"AXValue"),prompt) else {
            throw Failure("Could not verify the complete question in the chat composer; inspect its draft.")
        }
    }
    func sendControl(_ area: AXUIElement) -> AXUIElement? {
        descendants(area).first { e in
            string(e,"AXRole") == "AXButton" && attribute(e,"AXEnabled") as? Bool == true &&
            (hasLabel(e, ["send", "send message", "send prompt", "send (enter)", "submit prompt", "发送", "发送提示", "发送消息", "傳送", "傳送訊息", "发送提示词", "プロンプトを送信する", "メッセージを送信"]))
        }
    }
    func ownTurn(_ area: AXUIElement, job: String, target: String) -> Bool {
        // The authored heading either includes the message (Gemini) or introduces its text
        // (ChatGPT). Stop scanning that turn on the next heading. Never count a draft.
        var inTurn = false
        var texts: [String] = []
        func matched() -> Bool {
            let text = normalized(texts.joined(separator:" "))
            return text.contains("Job ID: " + job) && text.contains("Target: " + target)
        }
        func scan(_ e: AXUIElement, depth: Int) -> Bool {
            let role = string(e,"AXRole")
            if ["AXTextArea","AXTextField","AXWebArea"].contains(role) || depth > 45 { return false }
            if role == "AXHeading" {
                if matched() { return true }
                texts = []
                let name = normalized(labels(e).joined(separator:" ")).lowercased()
                inTurn = ["you said","you wrote","你说","你說","您说","あなた:"].contains(where: name.hasPrefix)
                if inTurn { texts.append(name.isEmpty ? "" : labels(e).joined(separator:" ")) }
            }
            if inTurn && role == "AXStaticText" {
                texts.append(string(e,"AXValue") + " " + labels(e).joined(separator:" "))
                if matched() { return true }
            }
            if matched() { return true }
            for c in children(e) { if scan(c, depth: depth+1) {return true} }
            return false
        }
        for c in children(area) { if scan(c,depth:0) {return true} }
        return false
    }
}

var target = ""
var identity = ""
var submitted = false
func reply(_ outcome: String, _ detail: String, receipt: String = "") {
    let response = Response(target: target, outcome: outcome, identity: identity, receipt: receipt, detail: detail)
    if let data = try? JSONEncoder().encode(response) { FileHandle.standardOutput.write(data); print() }
}
do {
    let r = try JSONDecoder().decode(Request.self, from: FileHandle.standardInput.readDataToEndOfFile())
    target = r.target ?? ""
    let trusted: Bool
    if r.action == "request-permission" {
        let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true]
        trusted = AXIsProcessTrustedWithOptions(options as CFDictionary)
    } else { trusted = AXIsProcessTrusted() }
    guard trusted else {
        throw Failure("macOS Accessibility access is required for the application launching this command (Antigravity). Enable it in System Settings → Privacy & Security → Accessibility, then retry.")
    }
    if ["doctor","request-permission"].contains(r.action) { reply("ready", "macOS Accessibility is available."); exit(0) }
    guard ["inspect","send"].contains(r.action) else { throw Failure("Unsupported action.") }
    let job = r.job_id ?? "", prompt = r.prompt ?? ""
    if r.action == "send" {
        guard !job.isEmpty, job.range(of: #"^[A-Za-z0-9_-]+$"#,options:.regularExpression) != nil,
              prompt.hasPrefix("Job ID: " + job + "\nTarget: " + target + "\n\n"),
              !prompt.dropFirst(("Job ID: " + job + "\nTarget: " + target + "\n\n").count).trimmingCharacters(in:.whitespacesAndNewlines).isEmpty
        else { throw Failure("Job and target markers must match the outgoing question.") }
    }
    let b = try Browser(target: target)
    let (area,field,id) = try b.form(expected: r.expected_identity)
    identity = id
    if r.action == "inspect" { reply("ready","Fresh signed-in chat verified."); exit(0) }
    try b.insert(prompt, area:area, field:field)
    guard let button = try waitFor(4, { () throws -> AXUIElement? in
        try b.stillEditing(area,field)
        return b.sendControl(area)
    }) else { throw Failure("No enabled Send button appeared. The question remains a draft.") }
    try b.stillEditing(area,field)
    guard try b.account(descendants(area), expected:r.expected_identity) == identity else { throw Failure("The signed-in identity changed during the handoff.") }
    guard draftMatches(string(field,"AXValue"),prompt) else { throw Failure("The verified draft changed before submission.") }
    submitted = true // An AX timeout can occur after the browser has accepted the press.
    guard AXUIElementPerformAction(button, kAXPressAction as CFString) == .success else {
        throw Failure("The browser did not confirm processing the Send button. Check the conversation before any retry.")
    }
    guard try waitFor(15, { () throws -> Bool? in
        guard let live = try b.page(fresh:false), b.ownTurn(live, job:job, target:target) else { return nil }
        return true
    }) != nil else { throw Failure("The Send button was pressed; a matching authored turn could not be verified.") }
    reply("sent", "Verified the outgoing turn in the selected browser.",receipt:"The new authored message contains the matching Job ID and Target.")
} catch {
    reply(submitted ? "uncertain" : "not-sent", (error as? Failure)?.detail ?? "Invalid native bridge request.")
}
