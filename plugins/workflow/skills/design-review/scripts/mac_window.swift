// /workflow:design-review macOS 도우미 — 창 찾기와 화면 크기 (CoreGraphics·AppKit만 쓴다).
//
// 사용: swift mac_window.swift window <pid>   → "<창 ID>\t<가로>\t<세로>" (그 프로세스의 화면에 보이는 일반 창 중 맨 앞 것, 포인트)
//       swift mac_window.swift screen         → "<가로>\t<세로>" (주 화면의 쓸 수 있는 영역: 메뉴 막대·Dock 제외, 포인트)
// 종료 코드: 0 성공 · 1 없음 · 2 인자 오류
// 창 목록은 앞에서 뒤 순서다. 레이어 0(일반 창)만 보고, 메뉴 막대 같은 아주 작은 창은 뺀다.
import AppKit
import CoreGraphics

let args = CommandLine.arguments
guard args.count >= 2 else { FileHandle.standardError.write("사용: window <pid> | screen\n".data(using: .utf8)!); exit(2) }

switch args[1] {
case "window":
    guard args.count == 3, let pid = Int(args[2]) else { exit(2) }
    let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    for w in list {
        guard (w[kCGWindowOwnerPID as String] as? Int) == pid,
              (w[kCGWindowLayer as String] as? Int) == 0,
              let id = w[kCGWindowNumber as String] as? Int,
              let b = w[kCGWindowBounds as String] as? [String: Any],
              let width = b["Width"] as? Double, let height = b["Height"] as? Double,
              width >= 100, height >= 100 else { continue }
        print("\(id)\t\(Int(width))\t\(Int(height))")
        exit(0)
    }
    exit(1)
case "screen":
    guard let s = NSScreen.main else { exit(1) }
    let f = s.visibleFrame
    print("\(Int(f.width))\t\(Int(f.height))")
default:
    exit(2)
}
