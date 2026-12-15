#!/usr/bin/env python3
"""/security:scan-web 대상 허용목록 검사 · egress-proxy(tinyproxy) 필터 생성 · 프록시 차단 로그 해석.

표준 라이브러리만 쓴다. docs/security/03 워크플로/scan-web.md · docs/security/04 보안/네트워크 격리.md

사용:
  web_target.py check <허용목록 파일> <URL>
      허용목록과 URL 의 scheme+host+port 를 정확히 비교한다 (와일드카드 없음). 통과하면 stdout 에
        url\t<정규화한 URL>
        origin\t<scheme://host:port>
        filter\t<tinyproxy ERE 한 줄>     (여러 줄일 수 있다)
      를 쓰고 0 으로 끝난다. 거부하면 stderr 에 사유를 쓰고 1 로 끝난다.
  web_target.py denied <프록시 로그 파일>
      tinyproxy 로그의 'Proxying refused on filtered url "..."' 줄에서 막은 요청을 모아 JSON 으로 쓴다.

원칙
  - 허용목록은 사용자가 직접 관리한다 (Claude 는 권한으로 수정 금지 — examples/settings.permissions.json).
    그룹·다른 사용자가 쓸 수 있는 파일이면 거부한다.
  - '# prod' 처럼 prod 라고 표시한 줄은 허용목록에 있어도 거부한다 (ADR-005, 운영 대상 점검 금지).
  - 프록시에는 허용목록 전체가 아니라 **이번 대상의 출처(scheme+host+port) 하나만** 연다.
  - 프록시 로그의 URL 은 스캐너가 대상 페이지의 링크를 따라 만든 값이다 — 신뢰하지 않는 데이터로 다룬다.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
import sys
import urllib.parse

DEFAULT_PORTS = {"http": 80, "https": 443}
URL_MAX = 2000
# RFC 1123 호스트 이름 (점으로 구분한 라벨) — IPv4 주소와 그 16진 변형 표기(0x7f000001)도 이 모양에 맞으므로
# _check_host 가 숫자·16진 라벨만으로 된 이름을 따로 거른다
_HOST_RE = re.compile(r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
_ENTRY_RE = re.compile(r"(https?)://([^/:\s]+)(?::(\d{1,5}))?/?")
_PROD_RE = re.compile(r"(?i)(?<![a-z0-9])prod(?:uction)?(?![a-z0-9])")
# 컨테이너 안에서 localhost 는 컨테이너 자신이다 — 호스트의 개발 서버는 호스트 주소로 접근해야 한다
_LOOPBACK_NAMES = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback")
_HOST_HINT = ("호스트에서 띄운 개발 서버는 컨테이너에서 host.docker.internal(Docker Desktop·OrbStack·Colima) 또는 "
              "host.lima.internal(Colima) 로 접근합니다. 예: http://host.docker.internal:3000")


class TargetError(Exception):
    pass


def _check_host(host: str, where: str) -> str:
    h = host.lower().rstrip(".") if host else ""
    if not h:
        raise TargetError(f"{where}: 호스트가 없습니다")
    if h.startswith("[") or ":" in h:
        raise TargetError(f"{where}: IPv6 주소는 지원하지 않습니다 ({host}) — 호스트 이름이나 IPv4 주소를 쓰세요")
    if not _HOST_RE.fullmatch(h):
        raise TargetError(f"{where}: 호스트 이름 형식이 아닙니다 ({host})")
    loop = h in _LOOPBACK_NAMES or h.endswith(".localhost")
    try:
        ip = ipaddress.ip_address(h)
        loop = loop or ip.is_loopback or ip.is_unspecified
    except ValueError:
        # 10진·8진·16진(0x…) 라벨만으로 된 이름은 inet_aton 이 IPv4 로 해석한다 (0x7f.1 = 127.0.0.1) — 받지 않는다
        if all(re.fullmatch(r"[0-9]+|0x[0-9a-f]*", lab) for lab in h.split(".")):
            raise TargetError(f"{where}: IPv4 주소 형식이 아닙니다 ({host}) — 점 네 개로 된 10진 표기만 받습니다") from None
    if loop:
        raise TargetError(f"{where}: {host} 는 컨테이너 자신을 가리킵니다. {_HOST_HINT}")
    return h


def _check_port(port: str | None, scheme: str, where: str) -> int:
    if port is None or port == "":
        return DEFAULT_PORTS[scheme]
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise TargetError(f"{where}: 포트가 1~65535 범위가 아닙니다 ({port})")
    return int(port)


def parse_allowlist(path: str):
    """허용목록 → [(scheme, host, port, prod여부, 줄 번호)]. 형식이 틀린 줄이 하나라도 있으면 전체를 거부한다
    (사용자의 의도를 추측해 일부만 받아들이지 않는다)."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        raise TargetError(
            f"허용목록이 없습니다: {path}\n"
            "  점검할 대상(직접 소유·운영하는 개발 서버나 스테이징)을 한 줄에 하나씩 직접 적으세요. 예:\n"
            "    http://host.docker.internal:3000\n"
            "    https://staging.my-app.example\n"
            "  파일은 사용자만 쓸 수 있게 두세요 (chmod 600). Claude 는 이 파일을 고칠 수 없습니다.") from None
    if not stat.S_ISREG(st.st_mode):
        raise TargetError(f"허용목록이 일반 파일이 아닙니다: {path}")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise TargetError(f"허용목록을 그룹·다른 사용자가 쓸 수 있습니다: {path} — chmod 600 으로 고친 뒤 다시 실행하세요")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise TargetError(f"허용목록의 소유자가 현재 사용자가 아닙니다: {path}")
    entries, errors = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for no, line in enumerate(f, 1):
            body, _, comment = line.partition("#")
            body = body.strip()
            if not body:
                continue
            m = _ENTRY_RE.fullmatch(body)
            if not m:
                errors.append(f"{no}번째 줄: scheme://host[:port] 형식이 아닙니다 (경로·와일드카드·사용자 정보 불가)")
                continue
            scheme = m.group(1)
            try:
                host = _check_host(m.group(2), f"{no}번째 줄")
                port = _check_port(m.group(3), scheme, f"{no}번째 줄")
            except TargetError as e:
                errors.append(str(e))
                continue
            entries.append((scheme, host, port, bool(_PROD_RE.search(comment)), no))
    if errors:
        raise TargetError("허용목록 형식 오류 — 고친 뒤 다시 실행하세요:\n  " + "\n  ".join(errors[:20]))
    if not entries:
        raise TargetError(f"허용목록에 대상이 없습니다: {path}")
    return entries


def parse_target(url: str):
    """점검 URL → (scheme, host, port, 정규화한 URL). 사용자 정보·제어문자·공백·조각은 받지 않는다."""
    if not url or len(url) > URL_MAX:
        raise TargetError(f"URL 이 비었거나 너무 깁니다 (최대 {URL_MAX}자)")
    if re.search(r"[\x00-\x20\x7f\\]", url) or not url.isascii():
        raise TargetError("URL 에 공백·제어문자·역슬래시·ASCII 밖 문자가 있습니다 (퍼센트 인코딩해서 넘기세요)")
    try:
        u = urllib.parse.urlsplit(url)
        port_raw = u.netloc.rpartition(":")[2] if ":" in u.netloc.rpartition("]")[2] else None
    except ValueError as e:
        raise TargetError(f"URL 을 해석할 수 없습니다: {e}") from None
    scheme = u.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        raise TargetError(f"http·https URL 만 점검합니다 (받은 scheme: {u.scheme or '없음'})")
    if "@" in u.netloc:
        raise TargetError("URL 에 사용자 정보(user@host)를 넣을 수 없습니다")
    if u.netloc.count(":") > 1:
        raise TargetError(f"URL 의 호스트·포트를 해석할 수 없습니다 ({u.netloc}) — ':' 는 포트 앞에 하나만 씁니다")
    host = _check_host(u.hostname or "", "URL")
    port = _check_port(port_raw, scheme, "URL")
    path = u.path or "/"
    norm = f"{scheme}://{host}:{port}{path}" + (f"?{u.query}" if u.query else "")
    return scheme, host, port, norm


def match(entries, scheme, host, port):
    for e in entries:
        if (e[0], e[1], e[2]) == (scheme, host, port):
            return e
    return None


def display_url(norm: str) -> str:
    """로그·리포트에 남기는 점검 URL — 질의 문자열 값·조각을 가린다 (ZAP 에는 원문을 넘긴다, PR #34 리뷰 W1)."""
    return _redact_url(norm)


def prod_like_host(host: str) -> bool:
    """호스트 이름의 라벨이 prod·production 이면 운영 대상일 수 있다 (경고만, PR #34 리뷰 S7)."""
    return any(lab in ("prod", "production") or lab.startswith(("prod-", "production-")) or lab.endswith(("-prod", "-production"))
               for lab in host.split("."))


def proxy_filters(scheme: str, host: str, port: int):
    """tinyproxy(FilterType ere, FilterURLs On) 필터 — 요청 URL 전체에 맞춘다.
    http 는 'http://host[:port]/…', https 는 CONNECT 의 'host:port' 로 들어온다 (tinyproxy 1.11.3 실측).
    대소문자는 tinyproxy 기본값(FilterCaseSensitive No)으로 무시된다.
    http 는 출처 바로 뒤에 '/' 나 끝만 허용한다 — tinyproxy 는 첫 '/' 앞을 호스트 부분으로 보고 그 안의 '@' 앞을 버리므로,
    'http://허용:3000?@다른곳:3000/' 처럼 '?' 를 허용하면 필터는 통과하고 '다른곳'으로 접속한다 (PR #34 리뷰 C1, 1.11.3 실측)."""
    # 호스트 이름은 [a-z0-9.-] 만 남는다(_check_host). POSIX ERE 에서 '\-' 같은 이스케이프는 정의되지 않으므로 '.' 만 이스케이프한다
    h = host.replace(".", "\\.")
    if scheme == "https":
        return [f"^{h}:{port}$"]
    p = f"(:{port})?" if port == DEFAULT_PORTS[scheme] else f":{port}"
    return [f"^http://{h}{p}(/|$)"]


# 텍스트 안의 URL — 따옴표·꺾쇠·괄호·공백으로 나눈 토큰마다 본다 (정규식 되돌림 없이 길이에 선형, 길이 상한 없음).
# 상한을 두면 2000자 넘는 URL 의 꼬리(뒤쪽 질의값)가 URL 로 다시 잡히지 않고 남는다 (PR #34 3차 리뷰 R3-W2)
_TOKEN = re.compile(r"[^\s\"'<>()`]+")
_URL_START = re.compile(r"(?i)(?:https?:)?//")
# '/' 없는 상대 URL 의 경로 매개변수·조각 값('cb;jsessionid=…', 'cb#access_token=…', 4차 리뷰 R4-S4) — 문자 클래스가 구분자를 빼서 선형
_PARAM_HINT = re.compile(r";[^=;]*=|#[^#]*=")
# 쿠키 헤더 이름 — 값은 _mask_cookies 가 한 글자씩 읽는다(정규식 반복 그룹은 'cookie:' 반복에서 이차 시간, 5차 리뷰 R5-S1).
# 단어 중간('xcookie:')은 잡지 않되 'X-Session-Cookie:' 와 이스케이프된 줄바꿈('\r\nSet-Cookie:') 뒤는 잡는다.
# 'Set-Cookie:' 안쪽 'Cookie:' 는 바깥 매치가 먼저 소비한다
# JSON 의 공백 제어문자 이스케이프('\u000a' 등) 뒤도 머리로 본다 — _JSON_U 는 제어문자를 풀지 않는다 (6차 리뷰 R6-S1)
_COOKIE_HDR = re.compile(r"(?i)(?:(?<!\w)|(?<=\\[rn])|(?<=\\u000[9adAD]))(set-cookie|cookie):")
# 쿠키 이름이 끝나는 글자 — ',' 는 넣지 않는다(쌍 사이 ',' 는 _cookie_pairs 가 따로 건너뛴다, 7차 리뷰 R7-S2)
_NAME_END = re.compile(r"[=; \t\r\n\\]")
_NOT_BLANK = re.compile(r"[^ \t]")
# JSON 의 ASCII 유니코드 이스케이프('\u002f'·'\u0026'·'\u003d', R4-S4) — '\/' 와 같이 미리 푼다
_JSON_U = re.compile(r"\\u00([2-7][0-9a-fA-F])")   # 인쇄 가능한 ASCII 만 — 제어문자는 풀지 않는다 (R5 NITPICK)
DECODE_MAX = 3   # 인코딩 풀기 단계 — 세 번 인코딩된 중첩 URL 까지 (R4-S4, 이슈 #36)
# Set-Cookie 속성 이름 — 접힌 Set-Cookie('…; Path=/, sid=…')에서 ',' 뒤가 속성이 아니면 새 쿠키로 본다 (이슈 #36)
_SET_COOKIE_ATTRS = {"expires", "max-age", "domain", "path", "secure", "httponly", "samesite", "priority", "partitioned"}
# 헤더 한 줄의 끝 — 실제 줄바꿈 또는 이스케이프된 줄바꿈('\r'·'\n')
_LINE_END = re.compile(r"[\r\n]|\\[rn]")
# 쿠키 값이 끝나는 곳(따옴표 없는 값) — 구분자 또는 이스케이프된 줄바꿈·따옴표. ',' 는 넣지 않는다(값 안 ',' 에서 끊으면 뒤쪽이 이름 후보로 밀려 노출된다)
_VALUE_END = re.compile(r'[; \t\r\n]|\\[rn"]')
_DQ = re.compile('"')
_ESC_DQ = re.compile(r'\\"')
# 쌍 뒤 다음 쌍 후보까지 건너뛸 글자가 끝나는 곳 — 캐시해서 긴 공백 꼬리를 헤더마다 다시 읽지 않는다 (이슈 #36 R3-S1)
_PAIR_GAP_END = re.compile(r"[^ \t;,]")
# 값 안의 URL 단서 — 값이 이것을 담으면 구분자(';')를 넘어 URL 토큰 끝까지 가린다 (이슈 #36, PR #46 1차 S3)
_URL_HINT = re.compile(r"//|\?")
# URL 토큰이 끝나는 곳 — _TOKEN 이 받지 않는 글자, 또는 JSON 이스케이프 따옴표('\\"', 백슬래시를 가림에 넣지 않게).
# 이스케이프된 줄바꿈('\\r\\n')에서는 멈추지 않는다 — _TOKEN 은 거기서 끊기지 않으므로, 멈추면 같은 토큰의 나머지가
# URL 단서를 잃고 남는다 (PR #66 퍼즈)
_TOKEN_END = re.compile(r"[\s\"'<>()`]|\\\"")
# 헤더 이름이 토큰의 시작인가 — 앞이 _TOKEN 경계 글자거나 이스케이프된 줄바꿈·공백 제어문자. 토큰 중간에 붙은 헤더('…?x;Cookie:a=…')의
# 값을 URL 끝까지 넓히면 앞쪽 토큰의 URL 단서('?'·';')를 먹어 URL 가림이 그 토큰을 놓친다 (PR #66 퍼즈)
# 이스케이프된 줄바꿈 뒤는 _TOKEN 경계가 아니라 넣지 않는다 (PR #66 퍼즈)
_TOKEN_EDGE = re.compile(r"(?:^|[\s\"'<>()`])$")


def _redact_token(tok: str, depth: int = 0) -> str:
    if depth < DECODE_MAX and "%" in tok:
        # 인코딩된 중첩 URL('http%3A%2F%2Fh%2Fcb%3Fcode%3D…') — 풀어서 가릴 것이 있으면 푼 모양으로 가린다 (3차 리뷰 R3-S2)
        d = urllib.parse.unquote(tok)
        if d != tok:
            r = _redact_token(d, depth + 1)
            if r != d:
                return r
    m = _URL_START.search(tok)
    if m:
        pre = tok[:m.start()]
        # 앞부분이 상대 URL 이면('/authorize?code=…&redirect_uri=https://…') 뒤의 절대 URL 은 그 질의값이다 — 토큰 전체를 URL 로 본다
        # (4차 리뷰 R4-W1). 그렇지 않으면 앞부분(예: 'url=')은 그대로 둔다
        if "?" in pre or "#" in pre or ";" in pre:
            return _redact_url(tok)
        return pre + _redact_url(tok[m.start():])
    # 상대 URL: 질의가 있거나, 경로에 조각·경로 매개변수가 붙었다 ('cb?code=…', '../cb?…', '/cb;jsessionid=…', 'cb;jsessionid=…')
    if "?" in tok or ("/" in tok and ("#" in tok or ";" in tok)) or _PARAM_HINT.search(tok):
        return _redact_url(tok)
    return tok


class _NextFinder:
    """t 의 j 위치부터 정규식이 처음 맞는 곳 — 직전 결과 구간 [시작, 끝] 안의 j 는 같은 답이라 다시 찾지 않는다.
    'cookie:' 반복처럼 헤더 여럿이 같은 이름·같은 공백에서 끝나는 입력에서도 전체가 선형이고 메모리는 상수다
    (5차 R5-S1·6차 R6-S2·7차 R7-S1·R7-N1)."""

    def __init__(self, t: str, pattern):
        self.t, self.p, self.lo, self.hi = t, pattern, -1, -1

    def __call__(self, j: int) -> int:
        if not (self.lo <= j <= self.hi):
            m = self.p.search(self.t, j)
            self.lo, self.hi = j, (m.start() if m else len(self.t))
        return self.hi


def _cookie_pairs(t: str, name_end, not_blank, i: int, first_only: bool, finders, url_ok: bool = False, memo=None):
    """t[i:] 의 'name=value; name=value' 를 읽어 가릴 값의 (시작, 끝) 목록과 읽은 끝 위치를 돌려준다.
    공백은 이름·'='·';' 앞뒤에 허용, 쌍 구분은 ';'·공백(과 그 사이 ',', 빈 쌍 ';;' 은 건너뜀) — 다음 'name=' 이 아니면 거기서 멈춘다
    (6차 R6-W1: 'a=1 b=…'·'a=1, b=…'). 값은 따옴표(또는 JSON 이스케이프 '\\"') 통째, 아니면 구분자·이스케이프 줄바꿈·'\\"' 앞까지
    (5차 R5-S2)."""
    n, spans = len(t), []
    val_end, dq_end, edq_end, gap_end, url_hint, tok_end = finders

    def skip(j):
        # 쌍 시작·'=' 뒤의 짧은 공백 — not_blank 찾기를 쓰면 이름 끝 뒤 조회와 번갈아 캐시가 깨져 이차가 된다
        while j < n and t[j] in " \t":
            j += 1
        return j
    seen = []        # 이번에 읽은 쌍 시작 위치 — 끝나면 memo 에 읽은 끝을 적는다
    resume = -1      # URL 로 넓힌 가림의 끝 — 원래 값 끝부터 읽은 쌍 문법이 그 앞에서 멈추면 여기서 이어 읽는다

    def done(end):
        if memo is not None:
            for p in seen:
                memo[p] = end
        return spans, end
    while True:
        # 다른 헤더가 이미 이 위치부터 읽었으면 멈춘다 — 그 뒤 구간은 그때 모았다. 박힌 헤더에서 다시 찾을 때 같은 꼬리
        # (값 없는 토큰 'x;' 반복 등)를 헤더마다 다시 읽지 않아 선형이다 (PR #66 리뷰)
        if memo is not None:
            if i in memo:
                return done(memo[i])
            seen.append(i)
        j = skip(i)
        ne = name_end(j)
        k = not_blank(ne)            # 이름 끝 뒤 공백까지 건너뛴 곳
        if k >= n or t[k] != "=":
            # Cookie 의 값 없는 토큰('x;'·'x,')은 건너뛰고 다음 쌍을 본다 — 그 뒤의 'sid=…' 가 남지 않게 (이슈 #36)
            if not first_only and ne > j and (t[ne - 1] == "," or (k < n and t[k] in ";,")):
                i = k + 1 if k < n and t[k] in ";," else k
                continue
            if resume > i:
                # 'a=http://h/?c=1;SECRET b=2' — ';' 뒤가 쌍이 아니어도 넓힌 가림 뒤의 'b=2' 를 읽는다 (PR #66)
                i, resume = gap_end(resume), -1
                if i < n and i > j:
                    continue
            return done(i)
        v = skip(k + 1)
        # 값 끝은 캐시한 찾기로 구한다 — 같은 긴 값 안에서 시작하는 헤더 여럿이 같은 끝을 다시 한 글자씩 읽지 않아 선형이다.
        # 값을 다음 헤더 앞에서 끊지 않는다 — 값에 'cookie:' 글자가 정당하게 들어가면 꼬리와 뒤 쌍이 노출된다 (PR #46 2차 리뷰 R2-W1)
        if t.startswith('"', v) or t.startswith('\\"', v):
            q = '"' if t[v] == '"' else '\\"'
            e = (dq_end if q == '"' else edq_end)(v + len(q))
            e = n if e >= n else e + len(q)
        else:
            # ',' 는 값에 남긴다(_VALUE_END 에 없음) — 값 안 ','(비표준)에서 끊으면 뒤쪽이 이름 후보로 밀려 노출된다.
            # 'a=1, b=…' 은 공백 구분으로 잡힌다
            e = val_end(v)
            # 값이 URL 이면(';' 가 질의 구분자일 수 있다) URL 토큰 끝까지 가린다 — 'a=http://h/cb?code=1;SECRET' 의 꼬리가
            # 쿠키 가림 뒤 URL 문맥을 잃어 남지 않게 (이슈 #36, PR #46 1차 S3). 찾기는 캐시해 선형이다
            # 가림 구간만 넓히고 다음 쌍은 원래 값 끝부터 읽는다 — 'a=http://h/?c=1;sid="S"' 의 sid 를 놓치지 않게 (PR #66 리뷰)
            if url_ok and url_hint(v) < e:
                x = max(e, tok_end(v))
                spans.append((v, x))
                if first_only:
                    return spans, e
                resume = max(resume, x)
                i = gap_end(e)
                if i == e or i >= n:
                    i = gap_end(x)
                    if i == x or i >= n:
                        return done(x)
                continue
        spans.append((v, e))
        if first_only:
            return spans, e
        i = gap_end(e)            # 다음 쌍 후보 — 'name=' 이 아니면 위에서 멈춘다 (캐시: 긴 공백 꼬리를 다시 읽지 않음)
        if i == e or i >= n:
            return done(e)


def _folded_cookies(t: str, name_end, not_blank, line_end, next_hdr, i: int, finders, url_ok: bool = False):
    """접힌 Set-Cookie('a=1; Path=/, sid=…') — 같은 헤더 줄에서 ',' 뒤의 'name=' 이 속성이 아니면 새 쿠키의 값으로 가린다.
    Expires 값 안의 ','('Wed, 21 Oct …')는 뒤가 'name=' 이 아니라 건너뛴다 (이슈 #36, PR #34 7차 R7-N3).
    가릴 구간 목록을 돌려준다."""
    # 다음 쿠키 헤더 앞에서 멈춘다 — 한 줄에 헤더가 반복돼도 각 헤더가 자기 구간만 훑어 선형이다
    end, spans = min(line_end(i), next_hdr(i)), []
    while True:
        c = t.find(",", i, end)
        if c < 0:
            return spans
        j = c + 1
        while j < end and t[j] in " \t":
            j += 1
        ne = name_end(j)
        if ne > j and ne < end and t[ne] == "=" and t[j:ne].strip().lower() not in _SET_COOKIE_ATTRS:
            got, e = _cookie_pairs(t, name_end, not_blank, j, True, finders, url_ok)
            spans += [s for s in got if s[0] < end]   # 다음 헤더 이름에서 시작하는 값은 그 헤더가 처리한다
            i = max(e, c + 1)
        else:
            i = c + 1


def _mask_cookies(t: str) -> str:
    """Cookie 는 모든 쌍, Set-Cookie 는 첫 쌍(뒤는 Path=/ 같은 속성)과 접힌 새 쿠키의 값을 가린다.
    쌍 문법이 끝나면 멈춰 줄 나머지를 남긴다."""
    m = _COOKIE_HDR.search(t)
    if not m:
        return t
    name_end, not_blank, line_end = _NextFinder(t, _NAME_END), _NextFinder(t, _NOT_BLANK), _NextFinder(t, _LINE_END)
    next_hdr = _NextFinder(t, _COOKIE_HDR)
    finders = (_NextFinder(t, _VALUE_END), _NextFinder(t, _DQ), _NextFinder(t, _ESC_DQ), _NextFinder(t, _PAIR_GAP_END),
               _NextFinder(t, _URL_HINT), _NextFinder(t, _TOKEN_END))
    found, pos, memo = [], 0, {}
    while m:
        is_set = m.group(1).lower() == "set-cookie"
        # 바로 앞 한 글자만 본다 — 상수 시간
        url_ok = bool(_TOKEN_EDGE.search(t, max(0, m.start() - 1), m.start()))
        spans, pos = _cookie_pairs(t, name_end, not_blank, m.end(), is_set, finders, url_ok, None if is_set else memo)
        if is_set and spans:
            # 첫 값의 시작부터 본다 — 'a=1, sid=…' 처럼 ',' 가 첫 값에 들어가도 접힌 쿠키를 찾게 (PR #46 리뷰 S2)
            # 훑기는 다음 헤더 앞에서 멈춘다 — 첫 값의 끝부터 보면 공백 없이 이어진 헤더('Set-Cookie:a=Set-Cookie:a=…')가
            # 모두 같은 값 끝 뒤의 긴 꼬리를 다시 훑어 이차 시간이 된다 (PR #46 3차 리뷰 R3-N1)
            spans += _folded_cookies(t, name_end, not_blank, line_end, next_hdr, spans[0][0], finders, url_ok)
        elif is_set:
            # 첫 쌍이 'name=' 이 아니어도('Set-Cookie: x, sid=…', 깨진 헤더) 접힌 쿠키를 찾는다 (이슈 #36, PR #46 리뷰 후속)
            spans = _folded_cookies(t, name_end, not_blank, line_end, next_hdr, m.end(), finders, url_ok)
        # Set-Cookie 는 다음 헤더를 첫 값의 시작부터 찾는다 — 값에 공백 없이 붙은 헤더('a=Set-Cookie: sid=…')를 건너뛰지 않게
        # (이슈 #36 R8-S1). 값 끝을 캐시하므로 다시 훑어도 선형이다. Cookie 는 뒤 쌍을 모두 읽으므로 읽은 끝부터 찾는다
        if is_set and spans:
            pos = spans[0][0]
        elif spans and next_hdr(spans[-1][0]) < spans[-1][1]:
            # Cookie 의 마지막 값 안에 헤더가 박혀 있으면 거기서 다시 찾는다 — 'a=x-cookie:b=\\"SECRET\\"' 처럼 바깥 값이
            # 안쪽 헤더의 값보다 먼저 끝나면 그 꼬리가 남는다 (이슈 #36, PR #46 리뷰 R3-S1). 앞 값에 박힌 헤더는 바깥 쌍 읽기가
            # 그 뒤를 이어 가리므로 마지막 값만 본다. 값 끝·쌍 사이 공백을 캐시해 헤더가 반복돼도 선형이다
            pos = next_hdr(spans[-1][0])
        pos = max(pos, m.end())
        found += [s for s in spans if s[1] > s[0]]
        m = _COOKIE_HDR.search(t, pos)
    # 모든 헤더의 구간을 모아 정렬·병합한 뒤 한 번에 낸다 — 헤더마다 바로 내면 나중 헤더의 구간이 이미 낸 틈에 놓일 때
    # 버려지거나 텍스트가 중복된다 (PR #46 리뷰 S1)
    # 첫 값 안의 접힘 구간·따옴표 접힘 값·재검색으로 찾은 안쪽 헤더의 구간은 겹치거나 맞닿는다 — 합친 뒤 낸다.
    # 구간은 지금 시작 위치 순으로 쌓이지만 병합의 전제라 정렬은 방어로 둔다
    # (PR #46 2차 리뷰 S1: 합치지 않으면 '[MASKED][MASKED]' 가 되거나 텍스트가 중복될 수 있다)
    merged = []
    for v, e in sorted(found):
        if merged and v <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([v, e])
    out, last = [], 0
    for v, e in merged:
        out.append(t[last:v] + "[MASKED]")
        last = e
    out.append(t[last:])
    return "".join(out)


def redact_text(text: str) -> str:
    """로그·근거 같은 자유 텍스트 안의 URL 값과 쿠키 값을 가린다 (JSON 이스케이프 '\\/' 도 풀어서 본다)."""
    t = _JSON_U.sub(lambda m: chr(int(m.group(1), 16)), str(text).replace("\\/", "/"))
    # 쿠키를 먼저 가린다 — URL 가림이 먼저 'a=1;tok=' 를 바꾸면 따옴표 값이 쌍 문법에서 빠진다 (5차 리뷰 R5-S2)
    t = _mask_cookies(t)
    return _TOKEN.sub(lambda m: _redact_token(m.group(0)), t)


# ---------------------------------------------------------------------------
# 프록시 차단 로그
# ---------------------------------------------------------------------------
_REFUSED_RE = re.compile(r'Proxying refused on filtered url "([^"\n]{0,4000})"')
# scan-web.sh 의 격리 확인이 일부러 보내는 요청 — 차단 목록에서 뺀다
ISOLATION_PROBE_HOST = "dwk-isolation-probe.invalid"
DENIED_MAX = 50
URL_SHOW_MAX = 500


def _mask_params(text: str, sep: str) -> str:
    return sep.join(p.split("=", 1)[0] + ("=[MASKED]" if "=" in p else "") for p in text.split(sep))


def _redact_url(u: str) -> str:
    """URL 에서 토큰일 수 있는 부분을 가린다 — 사용자 정보, 질의 문자열 값, 조각(#…) 전체, 경로 매개변수(;jsessionid=…) 값.
    출처와 경로·매개변수 이름만 남긴다 (PR #34 리뷰 S2: 조각 뒤 '?' 를 질의로 오인하지 않게 조각을 먼저 자른다).
    스킴 상대(//host/…)·상대 경로(/cb?code=…, cb;jsessionid=…)도 받는다. 길이는 **가린 뒤** 표시용으로만 자른다 (3차 리뷰 R3-W2)."""
    u = re.sub(r"[\x00-\x1f\x7f]", "", u)
    # 사용자 정보는 출처 부분(첫 '/' 전)의 마지막 '@' 까지 가린다 — 인코딩 안 된 '@' 가 든 비밀번호도 (2차 리뷰 NITPICK)
    u = re.sub(r"(?:(?<=://)|(?<=^//))[^/\s]*@", "[MASKED]@", u)
    u, h, _frag = u.partition("#")
    base, q, query = u.partition("?")
    # '/' 로 나눈 조각마다 경로 매개변수 값을 가린다 — 절대·스킴 상대·상대 경로 모두 같은 규칙 (3차 리뷰 R3-S2: '//h/a;jsessionid=…').
    # 호스트 조각에는 ';' 가 들어갈 수 없으므로 출처는 그대로 남는다
    path = "/".join(_mask_params(seg, ";") if ";" in seg else seg for seg in base.split("/"))
    out = path + ("?" + _mask_params(query, "&") if q else "") + ("#[MASKED]" if h else "")
    return out if len(out) <= URL_SHOW_MAX else out[:URL_SHOW_MAX] + "…[TRUNCATED]"


def denied_requests(log_text: str):
    seen, out, total = set(), [], 0
    for m in _REFUSED_RE.finditer(log_text):
        u = m.group(1)
        if ISOLATION_PROBE_HOST in u.lower():
            continue
        total += 1
        r = _redact_url(u)
        if r in seen:
            continue
        seen.add(r)
        if len(out) < DENIED_MAX:
            out.append(r)
    return {"total": total, "unique": len(seen), "urls": out}


def main(argv) -> int:
    if len(argv) == 3 and argv[0] == "check":
        try:
            entries = parse_allowlist(argv[1])
            scheme, host, port, norm = parse_target(argv[2])
            e = match(entries, scheme, host, port)
            if e is None:
                raise TargetError(
                    f"허용목록에 없는 대상입니다: {scheme}://{host}:{port}\n"
                    f"  scheme·호스트·포트가 정확히 같은 줄이 있어야 합니다 (와일드카드 없음). 허용목록: {argv[1]}\n"
                    "  직접 소유·운영하는 대상이면 사용자가 그 파일에 직접 추가하세요.")
            if e[3]:
                raise TargetError(f"허용목록 {e[4]}번째 줄이 운영(prod) 대상으로 표시돼 있어 점검하지 않습니다: "
                                  f"{scheme}://{host}:{port} (ADR-005)")
        except TargetError as ex:
            print(str(ex), file=sys.stderr)
            return 1
        print(f"url\t{norm}")
        print(f"display\t{display_url(norm)}")
        print(f"origin\t{scheme}://{host}:{port}")
        if prod_like_host(host):
            print(f"warning\t호스트 이름({host})에 prod 가 들어 있습니다 — 운영 대상이 아닌지 확인하세요. 운영이면 허용목록에서 빼거나 '# prod' 로 표시하세요")
        for f in proxy_filters(scheme, host, port):
            print(f"filter\t{f}")
        return 0
    if len(argv) == 2 and argv[0] == "redact-file":
        # 진행 로그(raw/zap.log)를 제자리에서 가린다 — 실패 메모가 이 꼬리에서 만들어진다 (2차 리뷰 W-A·S-B)
        with open(argv[1], encoding="utf-8", errors="replace") as f:
            text = f.read()
        with open(argv[1], "w", encoding="utf-8") as f:
            f.write("\n".join(redact_text(line) for line in text.split("\n")))
        return 0
    if len(argv) == 2 and argv[0] == "denied":
        with open(argv[1], encoding="utf-8", errors="replace") as f:
            print(json.dumps(denied_requests(f.read()), ensure_ascii=False))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
