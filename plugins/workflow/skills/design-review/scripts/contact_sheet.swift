// 여러 스크린샷을 한 장에 나란히 붙인 비교 이미지를 만든다 (같은 화면의 기기·자세·모드 비교용).
//
// 사용: swift contact_sheet.swift <출력.png> <높이px> <라벨=이미지.png>...
//   이미지는 모두 같은 높이로 줄여 왼쪽부터 한 줄로 놓고, 위에 라벨을 쓴다. 너무 넓으면 여러 줄로 접는다(폭 상한 4800px).
// GUI 세션 없이 CoreGraphics·ImageIO·CoreText만 쓴다.
import CoreGraphics
import CoreText
import Foundation
import ImageIO
import UniformTypeIdentifiers

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(1)
}

let args = CommandLine.arguments
guard args.count >= 4, let height = Int(args[2]), height >= 100, height <= 4000 else {
    fail("사용: contact_sheet.swift <출력.png> <높이px(100~4000)> <라벨=이미지.png>...")
}
let output = URL(fileURLWithPath: args[1])

struct Item { let label: String; let image: CGImage; let width: Int }
var items: [Item] = []
for spec in args[3...] {
    guard let eq = spec.firstIndex(of: "=") else { fail("라벨=경로 형식이 아닙니다: \(spec)") }
    let label = String(spec[..<eq])
    let path = String(spec[spec.index(after: eq)...])
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { fail("이미지를 읽지 못했습니다: \(path)") }
    let w = max(1, Int(Double(img.width) * Double(height) / Double(img.height)))
    items.append(Item(label: label, image: img, width: w))
}

let gap = 24, labelH = 44, maxWidth = 4800
var rows: [[Item]] = [[]]
var rowW = gap
for it in items {
    if !rows[rows.count - 1].isEmpty && rowW + it.width + gap > maxWidth {
        rows.append([]); rowW = gap
    }
    rows[rows.count - 1].append(it); rowW += it.width + gap
}
let canvasW = rows.map { $0.reduce(gap) { $0 + $1.width + gap } }.max() ?? gap
let rowH = labelH + height + gap
let canvasH = gap + rows.count * rowH

guard let space = CGColorSpace(name: CGColorSpace.sRGB),
      let ctx = CGContext(data: nil, width: canvasW, height: canvasH, bitsPerComponent: 8, bytesPerRow: 0,
                          space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { fail("캔버스를 만들지 못했습니다") }
ctx.setFillColor(CGColor(gray: 0.5, alpha: 1))  // 라이트·다크 모두 테두리가 보이게 중간 회색
ctx.fill(CGRect(x: 0, y: 0, width: canvasW, height: canvasH))

let font = CTFontCreateWithName("Helvetica-Bold" as CFString, 26, nil)
for (r, row) in rows.enumerated() {
    var x = gap
    let top = canvasH - gap - r * rowH  // CoreGraphics는 아래가 0
    for it in row {
        ctx.draw(it.image, in: CGRect(x: x, y: top - labelH - height, width: it.width, height: height))
        let attrs: [NSAttributedString.Key: Any] = [
            NSAttributedString.Key(kCTFontAttributeName as String): font,
            NSAttributedString.Key(kCTForegroundColorAttributeName as String): CGColor(gray: 1, alpha: 1),
        ]
        let line = CTLineCreateWithAttributedString(NSAttributedString(string: it.label, attributes: attrs))
        ctx.textPosition = CGPoint(x: x, y: top - labelH + 12)
        CTLineDraw(line, ctx)
        x += it.width + gap
    }
}

guard let out = ctx.makeImage(),
      let dest = CGImageDestinationCreateWithURL(output as CFURL, UTType.png.identifier as CFString, 1, nil) else { fail("이미지를 만들지 못했습니다") }
CGImageDestinationAddImage(dest, out, nil)
guard CGImageDestinationFinalize(dest) else { fail("저장하지 못했습니다: \(output.path)") }
print(output.path)
