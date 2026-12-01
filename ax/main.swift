// axd — runs inside an agent's session and serves that session's accessibility tree over a Unix socket.
// Elements are found by id (AXIdentifier, or the HTML id of Chromium/CEF/Electron content: AXDOMIdentifier),
// role, and text (title / label / value / help), then pressed or given a value — no pixels involved.
//
//   GET /health                               {"trusted", "user", "uid", "front", "screen", "locked"}
//   GET /tree?app=&depth=                     the app's windows as a tree (default: frontmost app)
//   GET /find?app=&id=&role=&text=&exact=     matching elements, with their frames (screen points)
//   GET /press?…same selectors…&nth=          AXPress the match (its frame comes back for a click fallback)
//   GET /set?…same selectors…&value=          focus the match and set its value (text fields; any Unicode)
//   GET /focus?…same selectors…               focus it
//   GET /clip?text=…   /clip?restore=1        put text on this session's pasteboard (then ⌘V types any Unicode);
//                                             restore puts back what was there before
//   GET /open?app=TextEdit                    open an app by name, bundle id or path (no Accessibility needed)
//
// Who may ask: no token. The socket is /Users/Shared/claude-desk/run/<user>/axd.sock (--socket), and every
// connection's peer uid (LOCAL_PEERCRED, from the kernel) must be in --allow (uids, comma-separated; default: only
// this user). desk setup installs it with --allow <owner>,<this user>, so other agent users cannot drive it, and
// the owner's client checks the server's uid the same way, so nobody can stand in for it.
import AppKit
import Darwin

let user = NSUserName()
var socketPath = "/Users/Shared/claude-desk/run/\(user)/axd.sock"
var allowed: Set<uid_t> = [getuid()]
do {
  var it = CommandLine.arguments.dropFirst().makeIterator()
  while let a = it.next() {
    if a == "--socket", let v = it.next() { socketPath = v }
    if a == "--allow", let v = it.next() { allowed = Set(v.split(separator: ",").compactMap { uid_t($0) }) }
  }
}
let trusted = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)

/// The session's lock state, from the window server (true while the lock screen is up).
func sessionLocked() -> Bool {
  guard let d = CGSessionCopyCurrentDictionary() as? [String: Any] else { return false }
  return (d["CGSSessionScreenIsLocked"] as? Bool) ?? ((d["CGSSessionScreenIsLocked"] as? NSNumber)?.boolValue ?? false)
}

var savedClip: String?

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
  if path == "/health" {
    let screen = NSScreen.screens.first?.frame.size ?? .zero
    return (200, ["trusted": AXIsProcessTrusted(), "user": user, "uid": Int(getuid()), "locked": sessionLocked(),
                  "front": NSWorkspace.shared.frontmostApplication?.localizedName ?? "",
                  "screen": [Int(screen.width), Int(screen.height)]])
  }
  if path == "/open" {
    let a = q["app"] ?? ""
    let ws = NSWorkspace.shared
    let url = a.hasPrefix("/") ? URL(fileURLWithPath: a)
      : ws.urlForApplication(withBundleIdentifier: a)
        ?? ["/Applications", "/System/Applications", "/Users/Shared"].map { URL(fileURLWithPath: "\($0)/\(a).app") }
             .first { FileManager.default.fileExists(atPath: $0.path) }
    guard let url else { return (404, ["error": "no app \(a)"]) }
    ws.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration()) { _, _ in }
    return (200, ["opened": url.path])
  }
  if path == "/clip" {                       // the pasteboard needs no Accessibility permission
    let pb = NSPasteboard.general
    if q["restore"] == "1" {
      pb.clearContents()
      if let s = savedClip { pb.setString(s, forType: .string) }
      savedClip = nil
      return (200, ["restored": true])
    }
    if savedClip == nil { savedClip = pb.string(forType: .string) ?? "" }
    pb.clearContents()
    return (200, ["set": pb.setString(q["text"] ?? "", forType: .string)])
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

// ---------------------------------------------------------------- HTTP over a Unix socket

func respond(_ fd: Int32, _ code: Int, _ body: Any) {
  let data = (try? JSONSerialization.data(withJSONObject: body)) ?? Data("{}".utf8)
  let head = "HTTP/1.1 \(code) \(code == 200 ? "OK" : "ERR")\r\ncontent-type: application/json\r\ncontent-length: \(data.count)\r\nconnection: close\r\n\r\n"
  let out = Data(head.utf8) + data
  out.withUnsafeBytes { p in
    var off = 0
    while off < out.count {
      let n = write(fd, p.baseAddress! + off, out.count - off)
      if n <= 0 { break }
      off += n
    }
  }
}

/// uid of the process at the other end of a Unix socket, from the kernel.
func peerUID(_ fd: Int32) -> uid_t? {
  var cred = xucred()
  var len = socklen_t(MemoryLayout<xucred>.size)
  guard getsockopt(fd, 0 /* SOL_LOCAL */, 0x001 /* LOCAL_PEERCRED */, &cred, &len) == 0, cred.cr_version == 0 /* XUCRED_VERSION */ else { return nil }
  return cred.cr_uid
}

func serveOne(_ fd: Int32) {
  defer { close(fd) }
  var tv = timeval(tv_sec: 2, tv_usec: 0)
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
  guard let peer = peerUID(fd), allowed.contains(peer) else {
    respond(fd, 403, ["error": "uid \(peerUID(fd).map { String($0) } ?? "?") may not use axd of \(user)"]); return
  }
  let cap = 65536
  var buf = [UInt8](repeating: 0, count: cap), got = 0
  while got < cap {
    let n = buf.withUnsafeMutableBytes { read(fd, $0.baseAddress! + got, cap - got) }
    if n <= 0 { break }
    got += n
    if let s = String(bytes: buf[0..<got], encoding: .utf8), s.contains("\r\n\r\n") { break }
  }
  guard let text = String(bytes: buf[0..<got], encoding: .utf8), let line = text.split(separator: "\r\n").first else { return }
  let parts = line.split(separator: " ")
  guard parts.count >= 2, let url = URLComponents(string: String(parts[1])) else { respond(fd, 400, ["error": "bad request"]); return }
  var q: [String: String] = [:]
  for i in url.queryItems ?? [] { q[i.name] = i.value ?? "" }
  let (code, body) = handle(url.path, q)
  respond(fd, code, body)
}

func listen(at path: String) -> Int32 {
  let fd = socket(AF_UNIX, SOCK_STREAM, 0)
  precondition(fd >= 0, "socket: \(errno)")
  unlink(path)
  var addr = sockaddr_un()
  addr.sun_family = sa_family_t(AF_UNIX)
  let bytes = Array(path.utf8)
  precondition(bytes.count < MemoryLayout.size(ofValue: addr.sun_path), "socket path too long: \(path)")
  withUnsafeMutableBytes(of: &addr.sun_path) { p in for (i, b) in bytes.enumerated() { p[i] = b }; p[bytes.count] = 0 }
  let ok = withUnsafePointer(to: &addr) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
  guard ok == 0 else { print("axd: cannot bind \(path): \(String(cString: strerror(errno)))"); exit(1) }
  chmod(path, 0o666)                 // anyone may connect; who may be served is decided by the peer uid above
  Darwin.listen(fd, 16)
  return fd
}

let server = listen(at: socketPath)
let source = DispatchSource.makeReadSource(fileDescriptor: server, queue: .main)
source.setEventHandler {
  let fd = accept(server, nil, nil)
  if fd >= 0 { serveOne(fd) }
}
source.resume()
print("axd: \(user) on \(socketPath), allowed uids \(allowed.sorted()), trusted=\(trusted)")
fflush(stdout)
NSApplication.shared.setActivationPolicy(.prohibited)
RunLoop.main.run()
