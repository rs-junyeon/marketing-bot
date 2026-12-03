// macOS Vision 으로 이미지 속 글자를 읽는다(한국어·영어). 외부 서비스로 보내지 않고 이 맥에서만 처리한다.
// 사용: swift ocr_vision.swift a.jpg b.jpg ...   → 한 줄에 하나씩 {"file":..., "text":...} JSON
import Foundation
import Vision
import AppKit

for path in CommandLine.arguments.dropFirst() {
    var text = ""
    if let img = NSImage(contentsOfFile: path),
       let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.recognitionLanguages = ["ko-KR", "en-US"]
        req.usesLanguageCorrection = true
        try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        // 위에서 아래, 왼쪽에서 오른쪽 순서로 줄을 이어 붙인다
        let lines = (req.results ?? [])
            .sorted { a, b in
                abs(a.boundingBox.midY - b.boundingBox.midY) > 0.01 ? a.boundingBox.midY > b.boundingBox.midY : a.boundingBox.minX < b.boundingBox.minX
            }
            .compactMap { $0.topCandidates(1).first?.string }
        text = lines.joined(separator: "\n")
    }
    let obj: [String: String] = ["file": path, "text": text]
    if let data = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: data, encoding: .utf8) {
        print(s)
    }
}
