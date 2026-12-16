// claude-desk PiP: a small always-on-top window showing another user's session through the hub.
// The screen comes from the hub's JPEG feed; the cursor is drawn here and polled 60x/s, so it moves smoothly.
// Clicks, scrolls and keys on the PiP are forwarded to the session; the top strip drags the window.
// Usage: pip [hub-url]   (default http://127.0.0.1:7790)
import AppKit

let hub = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "http://127.0.0.1:7790"
var FW: CGFloat = 1600, FH: CGFloat = 1000   // session size; replaced by the hub's answer
var feed = ""

func send(_ path: String, _ q: [String: String]) {
  var c = URLComponents(string: hub + path)!
  c.queryItems = q.map { URLQueryItem(name: $0.key, value: $0.value) }
  URLSession.shared.dataTask(with: c.url!).resume()
}

final class PipView: NSImageView {
  override var acceptsFirstResponder: Bool { true }
  override func acceptsFirstMouse(for e: NSEvent?) -> Bool { true }
  func sessionPoint(_ e: NSEvent) -> (Int, Int)? {
    let p = convert(e.locationInWindow, from: nil)
    let sc = min(bounds.width / FW, bounds.height / FH)
    let ox = (bounds.width - FW * sc) / 2, oy = (bounds.height - FH * sc) / 2
    let x = (p.x - ox) / sc, y = (bounds.height - p.y - oy) / sc
    guard x >= 0, y >= 0, x < FW, y < FH else { return nil }
    return (Int(x), Int(y))
  }
  override func mouseDown(with e: NSEvent) {
    window?.makeFirstResponder(self); NSApp.activate(ignoringOtherApps: true)
    if convert(e.locationInWindow, from: nil).y > bounds.height - 28 { window?.performDrag(with: e); return }
    if let (x, y) = sessionPoint(e) { send("/click", ["x": "\(x)", "y": "\(y)", "n": "\(e.clickCount > 1 ? 2 : 1)", "fast": "1"]) }
  }
  // The hub scrolls by points (Apple's server moves 1 px per wheel press): a trackpad's deltas are points already,
  // a mouse wheel's are lines (about 40 points each).
  var pending: (dx: CGFloat, dy: CGFloat) = (0, 0)
  override func scrollWheel(with e: NSEvent) {
    guard let (x, y) = sessionPoint(e) else { return }
    let k: CGFloat = e.hasPreciseScrollingDeltas ? 1 : 40
    pending.dx += e.scrollingDeltaX * k; pending.dy += e.scrollingDeltaY * k
    for (d, v) in [(pending.dy < 0 ? "down" : "up", pending.dy), (pending.dx < 0 ? "right" : "left", pending.dx)] where abs(v) >= 1 {
      send("/scroll", ["x": "\(x)", "y": "\(y)", "d": d, "px": "\(Int(abs(v)))", "fast": "1"])
    }
    if abs(pending.dy) >= 1 { pending.dy = 0 }
    if abs(pending.dx) >= 1 { pending.dx = 0 }
  }
  override func keyDown(with e: NSEvent) {
    let special: [UInt16: String] = [36: "enter", 76: "enter", 51: "bsp", 117: "delete", 48: "tab", 53: "esc",
                                     123: "left", 124: "right", 125: "down", 126: "up"]
    if e.modifierFlags.contains(.command), let ch = e.charactersIgnoringModifiers?.lowercased() {
      if ch == "v", let t = NSPasteboard.general.string(forType: .string) { send("/paste", ["t": t]); return }
      send("/key", ["k": "super-" + ch]); return
    }
    if let k = special[e.keyCode] { send("/key", ["k": k]); return }
    if let t = e.characters, !t.isEmpty { send("/type", ["t": t]) }
  }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
// up to 4 users, 2×2 in the bottom-right corner; the slot comes from the hub
let vis = NSScreen.screens[0].visibleFrame
let pw: CGFloat = 460
func slotFrame(_ slot: Int, _ ratio: CGFloat) -> NSRect {
  let ph = pw * ratio, col = CGFloat(slot % 2), row = CGFloat(slot / 2)
  return NSRect(x: vis.maxX - 16 - (col + 1) * pw - col * 10, y: vis.minY + 16 + row * (ph + 10), width: pw, height: ph)
}
let win = NSWindow(contentRect: slotFrame(0, FH / FW),
                   styleMask: [.titled, .resizable, .closable, .fullSizeContentView], backing: .buffered, defer: false)
win.titlebarAppearsTransparent = true
win.level = .floating
win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
let v = PipView()
v.imageScaling = .scaleProportionallyUpOrDown
v.wantsLayer = true; v.layer!.backgroundColor = NSColor.black.cgColor
win.contentView = v
// Closing the window ends the PiP. Without this the process stayed and left an invisible always-on-top window
// (alpha 0) where the PiP had been, which swallowed clicks there.
final class Closer: NSObject, NSWindowDelegate {
  func windowWillClose(_ n: Notification) { NSApp.terminate(nil) }
}
let closer = Closer()
win.isReleasedWhenClosed = false
win.delegate = closer
win.orderFrontRegardless()

// --- cursor ---
let cursorLayer = CALayer(), arrow = CAShapeLayer(), tag = CATextLayer(), tagBox = CALayer()
var color = NSColor(calibratedRed: 217 / 255, green: 119 / 255, blue: 87 / 255, alpha: 1)
func setupCursor(user: String) {
  cursorLayer.zPosition = 10
  let u: CGFloat = 1.15
  let pts: [(CGFloat, CGFloat)] = [(0, 0), (0, 17), (4.6, 12.8), (7.6, 19.6), (10.4, 18.4), (7.4, 11.8), (13.4, 11.8)]
  let p = CGMutablePath(); p.move(to: CGPoint(x: 0, y: 0))
  for q in pts.dropFirst() { p.addLine(to: CGPoint(x: q.0 * u, y: -q.1 * u)) }
  p.closeSubpath()
  arrow.path = p; arrow.fillColor = color.cgColor; arrow.strokeColor = NSColor.white.cgColor
  arrow.lineWidth = 1.5; arrow.lineJoin = .round
  arrow.shadowColor = NSColor.black.cgColor; arrow.shadowOpacity = 0.45; arrow.shadowRadius = 2
  arrow.shadowOffset = CGSize(width: 1, height: -1.5)
  cursorLayer.addSublayer(arrow)
  let font = NSFont.systemFont(ofSize: 10, weight: .semibold)
  let w = (user as NSString).size(withAttributes: [.font: font]).width + 12
  tagBox.frame = CGRect(x: 11 * u, y: -19 * u - 16, width: w, height: 16)
  tagBox.backgroundColor = color.cgColor; tagBox.cornerRadius = 8
  tagBox.borderColor = NSColor.white.withAlphaComponent(0.9).cgColor; tagBox.borderWidth = 1
  tagBox.shadowColor = NSColor.black.cgColor; tagBox.shadowOpacity = 0.3; tagBox.shadowRadius = 2
  tag.string = user; tag.font = font; tag.fontSize = 10; tag.foregroundColor = NSColor.white.cgColor
  tag.alignmentMode = .center; tag.contentsScale = 2
  tag.frame = CGRect(x: 0, y: 1, width: w, height: 14)
  tagBox.addSublayer(tag); cursorLayer.addSublayer(tagBox)
  v.layer!.addSublayer(cursorLayer)
}
func viewPoint(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
  let b = v.bounds, sc = min(b.width / FW, b.height / FH)
  let ox = (b.width - FW * sc) / 2, oy = (b.height - FH * sc) / 2
  return CGPoint(x: ox + x * sc, y: b.height - (oy + y * sc))
}
func ripple(at p: CGPoint) {
  let r = CAShapeLayer(); r.path = CGPath(ellipseIn: CGRect(x: -6, y: -6, width: 12, height: 12), transform: nil)
  r.position = p; r.fillColor = nil; r.strokeColor = color.cgColor; r.lineWidth = 2; r.zPosition = 9
  v.layer!.addSublayer(r)
  let a = CABasicAnimation(keyPath: "transform.scale"); a.fromValue = 1; a.toValue = 3.2
  let o = CABasicAnimation(keyPath: "opacity"); o.fromValue = 0.9; o.toValue = 0
  let g = CAAnimationGroup(); g.animations = [a, o]; g.duration = 0.45
  g.isRemovedOnCompletion = false; g.fillMode = .forwards
  r.add(g, forKey: nil)
  DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { r.removeFromSuperlayer() }
}

// The hub is asked once a second (that also tells it a PiP is watching, so it keeps writing the feed).
// The cursor comes from pos.json, read 60 times a second only while the window is visible: no HTTP per frame.
var ready = false, lastClick = 0.0, posFile = "", lastPos: Date? = nil, lastFrame: Date? = nil

func applyPos(_ j: [String: Any]) {
  guard let x = j["x"] as? Double, let y = j["y"] as? Double else { return }
  CATransaction.begin(); CATransaction.setDisableActions(true)
  cursorLayer.position = viewPoint(x, y)
  CATransaction.commit()
  if let t = j["click"] as? Double, t > lastClick {
    if lastClick > 0, let cx = j["cx"] as? Double, let cy = j["cy"] as? Double { ripple(at: viewPoint(cx, cy)) }
    lastClick = t
  }
}

func hello() {
  URLSession.shared.dataTask(with: URL(string: hub + "/pos")!) { d, _, _ in
    guard let d, let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return }
    DispatchQueue.main.async {
      if !ready, let c = j["color"] as? [Double], let user = j["user"] as? String,
         let w = j["w"] as? Double, let h = j["h"] as? Double, let f = j["feed"] as? String, let pf = j["posfile"] as? String {
        color = NSColor(calibratedRed: c[0] / 255, green: c[1] / 255, blue: c[2] / 255, alpha: 1)
        FW = w; FH = h; feed = f; posFile = pf
        win.contentAspectRatio = NSSize(width: w, height: h)
        win.setFrame(slotFrame(j["slot"] as? Int ?? 0, CGFloat(h / w)), display: true)
        win.title = "\(user) のセッション"
        setupCursor(user: user); ready = true
        applyPos(j)
      }
    }
  }.resume()
}
hello()
Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { _ in if win.occlusionState.contains(.visible) { hello() } }

func changed(_ path: String, _ last: inout Date?) -> Bool {
  guard let m = (try? FileManager.default.attributesOfItem(atPath: path))?[.modificationDate] as? Date, m != last else { return false }
  last = m; return true
}

Timer.scheduledTimer(withTimeInterval: 1.0 / 60, repeats: true) { _ in
  guard ready, win.occlusionState.contains(.visible) else { return }
  if changed(posFile, &lastPos), let d = FileManager.default.contents(atPath: posFile),
     let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] { applyPos(j) }
  if changed(feed, &lastFrame), let img = NSImage(contentsOfFile: feed) { v.image = img }
}
app.run()
