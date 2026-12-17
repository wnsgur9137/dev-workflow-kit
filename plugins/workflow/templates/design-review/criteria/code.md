# 코드 일관성·HIG·문구 기준 (외부 skill이 없을 때)

| 항목 | 찾는 방법 (SwiftUI 예) |
|---|---|
| 하드코딩 색 | `grep -rn "Color(red:\|Color(#\|UIColor(red:\|\.init(hex" --include=*.swift` |
| 고정 글자 크기 | `grep -rn "\.font(\.system(size:\|UIFont.systemFont(ofSize:" --include=*.swift` |
| 숫자 간격 | `grep -rnE "\.padding\([0-9]+|spacing: [0-9]+" --include=*.swift` — 토큰 값과 다르면 지적 |
| 잘림 | `lineLimit(1)`·`minimumScaleFactor`·고정 `frame(height:)`가 글자를 담은 뷰에 있음 |
| 안전 영역 | `ignoresSafeArea`가 내용(배경이 아닌)에 걸림 |
| 갈라진 컴포넌트 | 같은 이름·역할의 View가 여러 파일에 따로 구현됨 (`grep -rn "struct .*Button: View"`) |
| 표준 동작 | 커스텀 뒤로 가기·시트 닫기 제스처, 표준 `List`·`Form`을 흉내 낸 `VStack` |
| 문구 | 같은 행동의 다른 이름(저장/완료/확인), 버튼 문구가 결과를 말하지 않음("확인"), 존댓말·반말 섞임 |

UIKit·다른 프레임워크면 같은 의미의 API로 바꿔 찾는다.
