// ocr <image>: print every line of text Vision finds, as JSON lines {"text","x","y","w","h","conf"}
// in image pixels (origin top-left). Japanese and English.
import AppKit
import Vision

guard CommandLine.arguments.count > 1, let img = NSImage(contentsOfFile: CommandLine.arguments[1]),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
  FileHandle.standardError.write("usage: ocr <image>\n".data(using: .utf8)!); exit(2)
}
let W = CGFloat(cg.width), H = CGFloat(cg.height)
let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = ["ja-JP", "en-US"]
req.usesLanguageCorrection = false
try VNImageRequestHandler(cgImage: cg).perform([req])
for o in req.results ?? [] {
  guard let t = o.topCandidates(1).first else { continue }
  let b = o.boundingBox   // normalized, origin bottom-left
  let row: [String: Any] = ["text": t.string, "conf": Double(t.confidence),
                            "x": Int(b.minX * W), "y": Int((1 - b.maxY) * H), "w": Int(b.width * W), "h": Int(b.height * H)]
  let d = try JSONSerialization.data(withJSONObject: row)
  print(String(data: d, encoding: .utf8)!)
}
