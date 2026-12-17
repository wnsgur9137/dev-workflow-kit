#!/usr/bin/env python3
"""WCAG 2.x 대비 계산 — 색 토큰 쌍(글자색·배경색)의 대비와 AA·AAA 통과 여부.

사용:
  contrast.py <글자색> <배경색>                 한 쌍
  contrast.py --pairs=<파일.json>               여러 쌍: [{"name": "...", "fg": "#..", "bg": "#..", "large": false}, ...]
  contrast.py ... --json                         결과를 JSON으로

색 형식: #RGB, #RRGGBB, #RRGGBBAA(알파는 배경 위에 합성), rgb(r,g,b), rgba(r,g,b,a), 0xRRGGBB.
기준: 일반 글자 AA 4.5 · AAA 7, 큰 글자(18pt 이상, 굵게 14pt 이상) AA 3 · AAA 4.5.
UI 요소·그래픽(WCAG 1.4.11)은 large=true로 계산해 AA 3만 본다(AAA 기준은 없다).
종료 코드: 0 모두 AA 통과 · 1 AA 미달이 있음 · 2 입력 오류
"""
from __future__ import annotations

import json
import re
import sys

HEX = re.compile(r"^(?:#|0x)([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
RGB = re.compile(r"^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+%?)\s*)?\)$")


def parse(color: str) -> tuple[float, float, float, float]:
    c = color.strip()
    m = HEX.match(c)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return r, g, b, a
    m = RGB.match(c)
    if m:
        r, g, b = (float(m.group(i)) for i in (1, 2, 3))
        a_raw = m.group(4)
        if a_raw is None:
            a = 1.0
        elif a_raw.endswith("%"):
            a = float(a_raw[:-1]) / 100
        else:
            a = float(a_raw)
        if not all(0 <= v <= 255 for v in (r, g, b)) or not 0 <= a <= 1:
            raise ValueError(f"범위를 벗어난 색: {color}")
        return r, g, b, a
    raise ValueError(f"읽을 수 없는 색: {color}")


def composite(fg: tuple[float, float, float, float], bg: tuple[float, float, float, float]) -> tuple[float, float, float]:
    if bg[3] < 1:
        raise ValueError("배경색은 불투명해야 합니다(아래 깔린 색을 알 수 없음)")
    a = fg[3]
    return tuple(fg[i] * a + bg[i] * (1 - a) for i in range(3))  # type: ignore[return-value]


def luminance(rgb: tuple[float, float, float]) -> float:
    def ch(v: float) -> float:
        s = v / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(fg: str, bg: str) -> float:
    b = parse(bg)
    f = composite(parse(fg), b)
    l1, l2 = luminance(f), luminance(b[:3])
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def judge(fg: str, bg: str, large: bool = False, name: str = "") -> dict:
    r = ratio(fg, bg)
    aa, aaa = (3.0, 4.5) if large else (4.5, 7.0)
    # 반올림한 값으로 판정하면 4.499가 통과해 버린다 — 원래 값으로 판정하고 표시만 반올림한다
    return {"name": name, "fg": fg, "bg": bg, "large": large, "ratio": round(r, 2),
            "aa": r >= aa, "aaa": r >= aaa}


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    try:
        pairs_arg = next((a for a in args if a.startswith("--pairs=")), None)
        if pairs_arg:
            with open(pairs_arg.split("=", 1)[1]) as f:
                pairs = json.load(f)
            if not isinstance(pairs, list):
                raise ValueError("pairs 파일은 배열이어야 합니다")
            for p in pairs:
                if not isinstance(p, dict) or not isinstance(p.get("large", False), bool):
                    raise ValueError(f"쌍 형식이 잘못됐습니다(large는 true/false): {p}")
            results = [judge(p["fg"], p["bg"], p.get("large", False), str(p.get("name", ""))) for p in pairs]
        elif len(args) == 2:
            results = [judge(args[0], args[1])]
        else:
            raise ValueError("글자색과 배경색 두 개, 또는 --pairs=<파일>을 주세요")
    except (ValueError, KeyError, TypeError, OSError, json.JSONDecodeError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            label = f"{r['name']}: " if r["name"] else ""
            kind = "큰 글자" if r["large"] else "일반"
            verdict = "AAA" if r["aaa"] else ("AA" if r["aa"] else "미달")
            print(f"{label}{r['fg']} / {r['bg']} → {r['ratio']}:1 ({kind}, {verdict})")
    return 0 if all(r["aa"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
