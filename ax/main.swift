// axd — runs inside an agent's session and serves that session's accessibility tree on 127.0.0.1.
// Elements are found by id (AXIdentifier, or the HTML id of Chromium/CEF/Electron content: AXDOMIdentifier),
// role, and text (title / label / value / help), then pressed or given a value — no pixels involved.
//
//   GET /health                               {"trusted", "user", "front"}
//   GET /tree?app=&depth=                     the app's windows as a tree (default: frontmost app)
//   GET /find?app=&id=&role=&text=&exact=     matching elements, with their frames (screen points)
//   GET /press?…same selectors…&nth=          AXPress the match (its frame comes back for a click fallback)
//   GET /set?…same selectors…&value=          focus the match and set its value (text fields; any Unicode)
//   GET /focus?…same selectors…               focus it
// Every request needs ?token=… from the file it writes at start: /Users/Shared/claude-shared/common/.axd-<user>.json
import AppKit
import Network

let user = NSUserName()
let tokenFile = "/Users/Shared/claude-shared/common/.axd-\(user).json"
let token = (0..<24).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
let trusted = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)

// ---------------------------------------------------------------- AX helpers

func attr(_ e: AXUIElement, _ name: String) -> CFTypeRef? {
  var v: CFTypeRef?
  return AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success ? v : nil
}
func str(_ e: AXUIElement, _ name: String) -> String? {
  guard let v = attr(e, name) else { return nil }
  if let s = v as? String { return s.isEmpty ? nil : String(s.prefix(300)) }
  if let n = v as? NSNumber { return n.stringValue }
  return nil
}
func frame(_ e: AXUIElement) -> [String: Int]? {
  guard let p = attr(e, kAXPositionAttribute), let s = attr(e, kAXSizeAttribute) else { return nil }
  var pt = CGPoint.zero, sz = CGSize.zero
  AXValueGetValue(p as! AXValue, .cgPoint, &pt); AXValueGetValue(s as! AXValue, .cgSize, &sz)
  return ["x": Int(pt.x), "y": Int(pt.y), "w": Int(sz.width), "h": Int(sz.height)]
}
func children(_ e: AXUIElement) -> [AXUIElement] { (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] }
func actions(_ e: AXUIElement) -> [String] {
  var a: CFArray?
  return AXUIElementCopyActionNames(e, &a) == .success ? (a as? [String] ?? []) : []
}

func describe(_ e: AXUIElement) -> [String: Any] {
  var d: [String: Any] = [:]
  d["role"] = str(e, kAXRoleAttribute)
  d["subrole"] = str(e, kAXSubroleAttribute)
  d["id"] = str(e, "AXIdentifier") ?? str(e, "AXDOMIdentifier")
  d["title"] = str(e, kAXTitleAttribute)
  d["label"] = str(e, kAXDescriptionAttribute)
  d["value"] = str(e, kAXValueAttribute)
  d["help"] = str(e, kAXHelpAttribute)
  d["frame"] = frame(e)
  if let en = attr(e, kAXEnabledAttribute) as? Bool, !en { d["enabled"] = false }
  let acts = actions(e).filter { $0 == kAXPressAction as String || $0 == kAXConfirmAction as String }
  if !acts.isEmpty { d["actions"] = acts }
  return d.filter { !($0.value is NSNull) }
}

func appElement(_ name: String?) -> (AXUIElement, NSRunningApplication)? {
  let apps = NSWorkspace.shared.runningApplications
  let app = name.flatMap { n in apps.first { $0.localizedName == n || $0.bundleIdentifier == n } } ?? NSWorkspace.shared.frontmostApplication
  guard let app else { return nil }
  let ax = AXUIElementCreateApplication(app.processIdentifier)
  // Chromium (CEF, Electron) builds its web accessibility tree only when asked
  AXUIElementSetAttributeValue(ax, "AXManualAccessibility" as CFString, kCFBooleanTrue)
  return (ax, app)
}

func tree(_ e: AXUIElement, depth: Int, budget: inout Int, visited: inout Visited) -> [String: Any] {
  var d = describe(e)
  budget -= 1
  if depth > 0 && budget > 0 {
    let kids = children(e).filter { visited.insert($0) }.map { tree($0, depth: depth - 1, budget: &budget, visited: &visited) }
    if !kids.isEmpty { d["children"] = kids }
  }
  return d
}

func norm(_ s: String) -> String {
  s.precomposedStringWithCompatibilityMapping.lowercased().replacingOccurrences(of: " ", with: "")
}

/// Elements already visited (some apps — Electron — list themselves among their own children).
struct Visited {
  var buckets: [CFHashCode: [AXUIElement]] = [:]
  mutating func insert(_ e: AXUIElement) -> Bool {
    let h = CFHash(e)
    if buckets[h, default: []].contains(where: { CFEqual($0, e) }) { return false }
    buckets[h, default: []].append(e); return true
  }
}

/// Where to start: the app's windows (then its menu bar), not the app element itself.
func roots(_ app: AXUIElement) -> [AXUIElement] {
  let wins = ((attr(app, kAXWindowsAttribute) as? [AXUIElement]) ?? []).filter { str($0, kAXRoleAttribute) == "AXWindow" }
  let menu = attr(app, kAXMenuBarAttribute).map { [$0 as! AXUIElement] } ?? []
  return wins.isEmpty ? [app] : wins + menu
}

/// Depth-first search; text matches title, label, value or help (contains, or equal with exact).
func find(_ app: AXUIElement, id: String?, role: String?, text: String?, exact: Bool, limit: Int = 50) -> [AXUIElement] {
  var out: [AXUIElement] = [], stack = roots(app).reversed() as [AXUIElement], seen = 0, visited = Visited()
  let want = text.map(norm)
  while let e = stack.popLast(), out.count < limit, seen < 30000 {
    guard visited.insert(e) else { continue }
    seen += 1
    var ok = true
    if let id { ok = ok && (str(e, "AXIdentifier") == id || str(e, "AXDOMIdentifier") == id) }
    if let role { ok = ok && str(e, kAXRoleAttribute) == role }
    if let want {
      let texts = [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXHelpAttribute].compactMap { str(e, $0) }.map(norm)
      ok = ok && texts.contains { exact ? $0 == want : $0.contains(want) }
    }
    if ok && (id != nil || role != nil || text != nil) { out.append(e) }
    stack.append(contentsOf: children(e).reversed())
  }
  return out
}

// ---------------------------------------------------------------- requests

func handle(_ path: String, _ q: [String: String]) -> (Int, Any) {
  guard q["token"] == token else { return (403, ["error": "bad token"]) }
  if path == "/health" {
    let screen = NSScreen.screens.first?.frame.size ?? .zero
    return (200, ["trusted": AXIsProcessTrusted(), "user": user, "front": NSWorkspace.shared.frontmostApplication?.localizedName ?? "",
                  "screen": [Int(screen.width), Int(screen.height)]])
  }
  guard AXIsProcessTrusted() else { return (409, ["error": "not trusted: allow axd in System Settings → Privacy & Security → Accessibility"]) }
  guard let (app, running) = appElement(q["app"]) else { return (404, ["error": "no such app"]) }
  if path == "/tree" {
    var budget = 4000, visited = Visited()
    let depth = Int(q["depth"] ?? "40") ?? 40
    return (200, ["app": running.localizedName ?? "", "windows": roots(app).map { tree($0, depth: depth, budget: &budget, visited: &visited) }])
  }
  let hits = find(app, id: q["id"], role: q["role"], text: q["text"], exact: q["exact"] == "1")
  if path == "/find" { return (200, ["app": running.localizedName ?? "", "matches": hits.map(describe)]) }
  let nth = Int(q["nth"] ?? "0") ?? 0
  guard nth < hits.count else { return (404, ["error": "no match", "app": running.localizedName ?? ""]) }
  let e = hits[nth]
  switch path {
  case "/press":
    let r = AXUIElementPerformAction(e, kAXPressAction as CFString)
    return (200, ["pressed": r == .success, "element": describe(e)])
  case "/focus":
    let r = AXUIElementSetAttributeValue(e, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    return (200, ["focused": r == .success, "element": describe(e)])
  case "/set":
    AXUIElementSetAttributeValue(e, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    let r = AXUIElementSetAttributeValue(e, kAXValueAttribute as CFString, (q["value"] ?? "") as CFString)
    return (200, ["set": r == .success, "element": describe(e)])
  default:
    return (404, ["error": "unknown path"])
  }
}

func respond(_ conn: NWConnection, _ code: Int, _ body: Any) {
  let data = (try? JSONSerialization.data(withJSONObject: body)) ?? Data("{}".utf8)
  var head = "HTTP/1.1 \(code) OK\r\ncontent-type: application/json\r\ncontent-length: \(data.count)\r\nconnection: close\r\n\r\n"
  if code != 200 { head = head.replacingOccurrences(of: " OK", with: " ERR") }
  conn.send(content: Data(head.utf8) + data, completion: .contentProcessed { _ in conn.cancel() })
}

let listener = try! NWListener(using: .tcp, on: .any)
listener.parameters.requiredLocalEndpoint = NWEndpoint.hostPort(host: "127.0.0.1", port: .any)
listener.newConnectionHandler = { conn in
  conn.start(queue: .main)
  conn.receive(minimumIncompleteLength: 1, maximumLength: 65536) { data, _, _, _ in
    guard let data, let line = String(data: data, encoding: .utf8)?.split(separator: "\r\n").first else { conn.cancel(); return }
    let parts = line.split(separator: " ")
    guard parts.count >= 2, let url = URLComponents(string: String(parts[1])) else { conn.cancel(); return }
    var q: [String: String] = [:]
    for i in url.queryItems ?? [] { q[i.name] = i.value ?? "" }
    let (code, body) = handle(url.path, q)
    respond(conn, code, body)
  }
}
listener.stateUpdateHandler = { st in
  if case .ready = st, let port = listener.port?.rawValue {
    let info = try! JSONSerialization.data(withJSONObject: ["port": Int(port), "token": token, "pid": Int(getpid())])
    FileManager.default.createFile(atPath: tokenFile, contents: info, attributes: [.posixPermissions: 0o640])
    print("axd: \(user) on 127.0.0.1:\(port), trusted=\(trusted), token file \(tokenFile)")
    fflush(stdout)
  }
}
listener.start(queue: .main)
NSApplication.shared.setActivationPolicy(.prohibited)
RunLoop.main.run()
