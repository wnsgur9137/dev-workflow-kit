"""오래된 스캔 리포트 삭제 — $DATA/reports/<run-id>/ 중 보관 기간(기본 30일, 미결정 사항 Q10)이 지난 것.

나이는 폴더 이름의 시각(run-id = YYYYMMDD-HHMMSS-<code|app|web>[-n], 로컬 시각)으로 정한다 — 수정 시각은 복사·백업으로 바뀐다.
이 형식에 맞는 **실제 폴더**만 지운다. 심볼릭 링크·파일·다른 이름은 건드리지 않는다 (사용자가 둔 것일 수 있다).
reports 자체가 링크면 그 실제 폴더를 정리한다 — 스캔도 그 링크를 따라 쓰므로 (PR #38 리뷰 W4). 실제 경로를 한 번 해석해
폴더 fd 로 고정하고 그 안에서만 찾고 지운다 (중간에 경로가 바뀌어도 다른 곳을 지우지 않게, 리뷰 S3).

  python3 -I cleanup_reports.py <reports 폴더> [--days N] [--days-file 경로] [--dry-run]
  보관 기간: --days N > 환경변수 DWK_SECURITY_RETENTION_DAYS > --days-file 의 값 > 30 (1~3650)
    --days-file: 설정 폴더의 retention-days (common.sh 가 넘김). 첫 줄(빈 줄·# 주석 제외)의 정수. 없으면 건너뜀,
    값이 잘못되면(일반 파일 아님·읽기 실패 포함) 아무것도 지우지 않고 종료코드 1 —
    환경변수는 Claude Code 를 다시 시작해야 전달되지만 파일은 다음 스캔부터 바로 적용된다 (이슈 #39 R2-W1)
  stdout: 첫 줄 "days=<N>", 이어서 지운(--dry-run 이면 지울) run-id 한 줄씩. 경고는 "!warn <내용>", 실패는 "!fail <내용>"
          (run-id 는 '!' 로 시작할 수 없어 섞이지 않는다 — 호출하는 쪽이 남는 임시 파일 없이 한 흐름으로 읽는다, 이슈 #39)
  stderr: 인자 오류·예상 못 한 예외만
  종료코드 0 정상 · 1 일부 실패 · 2 인자 오류
"""

import datetime as _dt
import os
import re
import shutil
import stat
import sys

DEFAULT_DAYS = 30
MAX_DAYS = 3650
ENV_DAYS = "DWK_SECURITY_RETENTION_DAYS"
# sec_new_run 이 만드는 이름만: ASCII 숫자, 접미사는 -2 ~ -1000 (리뷰 S2)
RUN_ID = re.compile(r"([0-9]{8})-([0-9]{6})-(?:code|app|web)(?:-(?:[2-9]|[1-9][0-9]{1,2}|1000))?")
DAYS = re.compile(r"[0-9]{1,4}")
FUTURE_SLACK = _dt.timedelta(days=1)
DAYS_FILE_MAX = 4096


def run_time(name: str):
    m = RUN_ID.fullmatch(name)
    if not m:
        return None
    try:
        return _dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def parse_days(v):
    if v is None or not DAYS.fullmatch(v) or not 1 <= int(v) <= MAX_DAYS:
        return None
    return int(v)


def read_days_file(path):
    """(값, 경고) — 파일이 없으면 (None, None). 일반 파일이 아니거나 값이 잘못되면 (None, 경고)."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None, None
    except OSError as e:
        return None, f"보관 기간 설정 파일을 읽을 수 없습니다: {path} ({e.__class__.__name__})"
    if not stat.S_ISREG(st.st_mode):          # FIFO 등에서 읽기가 멈추지 않게
        return None, f"보관 기간 설정 파일이 일반 파일이 아닙니다: {path}"
    try:
        with open(path, "rb") as f:
            raw = f.read(DAYS_FILE_MAX + 1)
    except OSError as e:
        return None, f"보관 기간 설정 파일을 읽을 수 없습니다: {path} ({e.__class__.__name__})"
    value = None
    if len(raw) <= DAYS_FILE_MAX:
        for line in raw.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                value = line
                break
    days = parse_days(value)
    if days is None:
        return None, f"보관 기간 설정 파일의 값이 잘못됐습니다(1~{MAX_DAYS} 정수 한 줄): {path}"
    return days, None


def expired(names, is_dir, days: int, now=None, warn=None):
    """보관 기간이 지난 run-id 목록 (이름순). 정확히 기간과 같은 시각은 남긴다 (경계: 'days 일보다 오래된 것')."""
    now = now or _dt.datetime.now()
    limit = now - _dt.timedelta(days=days)
    out, future = [], []
    for name in sorted(names):
        t = run_time(name)
        if t is None:
            continue
        if t > now + FUTURE_SLACK:
            future.append(name)
        if t < limit and is_dir(name):
            out.append(name)
    if future and warn:
        # 시계가 앞서 있을 때 만든 리포트는 시각이 지날 때까지 남는다 — 한 줄로 묶어 알린다 (리뷰 S1, 이슈 #39)
        warn(f"이름의 시각이 현재보다 미래인 리포트 {len(future)}개 — 시계를 확인하세요 (예: {future[0]})")
    return out


def _gone_ok(func, path, exc_info):
    # 다른 스캔이 같은 run 을 동시에 지우는 중이면 이미 사라진 항목은 성공으로 친다 (리뷰 W2)
    e = exc_info[1] if isinstance(exc_info, tuple) else exc_info
    if isinstance(e, FileNotFoundError):
        return
    raise e


def _remove(fd, name):
    if sys.version_info >= (3, 12):
        shutil.rmtree(name, dir_fd=fd, onexc=_gone_ok)
        return
    if sys.version_info >= (3, 11):
        shutil.rmtree(name, dir_fd=fd, onerror=_gone_ok)
        return
    # 3.8~3.10: dir_fd 를 받지 못한다 — 연 폴더(fd)로 들어가 상대 경로로 지운다. 경로를 다시 해석하지 않으므로
    # 그 사이 root 가 바뀌어도 다른 곳을 지우지 않는다 (이슈 #39, PR #38 2차 R2-S2). 끝나면 원래 폴더로 돌아온다
    # 원래 폴더 기억: 작업 폴더를 읽을 수 없으면(실행 권한만 있는 폴더) fd 대신 경로로 돌아간다 — 그래야 삭제 자체가
    # 작업 폴더 권한 때문에 실패하지 않는다 (PR #47 리뷰 S1)
    try:
        here, saved = os.open(".", os.O_RDONLY), None
    except OSError:
        here, saved = None, os.getcwd()
    try:
        os.fchdir(fd)
        shutil.rmtree(name, onerror=_gone_ok)
    finally:
        try:
            if here is not None:
                os.fchdir(here)
            else:
                os.chdir(saved)
        except OSError:
            pass
        finally:
            if here is not None:
                os.close(here)


def main(argv, now=None, environ=None):
    environ = os.environ if environ is None else environ
    args, days, dry, days_file = [], None, False, None
    it = iter(argv)
    for a in it:
        if a == "--dry-run":
            dry = True
        elif a == "--days":
            v = next(it, "")
            days = parse_days(v)
            if days is None:
                print(f"--days 는 1~{MAX_DAYS} 사이의 정수입니다: {v!r}", file=sys.stderr)
                return 2
        elif a == "--days-file":
            days_file = next(it, "")
            # 값이 없거나 옵션이면 거부한다 — '--days-file --dry-run' 이 --dry-run 을 경로로 먹으면 실제로 지운다 (PR #65 리뷰)
            if not days_file or days_file.startswith("-"):
                print(f"--days-file 에 경로가 없습니다: {days_file!r}", file=sys.stderr)
                return 2
        elif a.startswith("-"):
            print(f"알 수 없는 인자: {a}", file=sys.stderr)
            return 2
        else:
            args.append(a)
    if len(args) != 1:
        print("사용: cleanup_reports.py <reports 폴더> [--days N] [--dry-run]", file=sys.stderr)
        return 2
    warns = []
    if days is None:
        env = environ.get(ENV_DAYS)
        if env is not None:
            days = parse_days(env)
            if days is None:
                warns.append(f"{ENV_DAYS} 값이 잘못됐습니다(1~{MAX_DAYS} 정수): {env!r} — 기본 {DEFAULT_DAYS}일로 정리합니다")
                days = DEFAULT_DAYS
    if days is None and days_file:
        days, w = read_days_file(days_file)
        if w:
            # 파일은 보관 기간을 늘리려고 쓰는 것이라, 잘못된 값이면 짧은 기본값으로 지우지 않고 정리를 건너뛴다 (fail-closed, PR #65 리뷰)
            print("days=?")
            for x in warns:
                print("!warn " + x)
            print(f"!fail {w} — 리포트를 지우지 않았습니다. 1~{MAX_DAYS} 정수 한 줄로 고치세요")
            return 1
    if days is None:
        days = DEFAULT_DAYS
    print(f"days={days}")
    for w in warns:
        print("!warn " + w)
    if not os.path.lexists(args[0]):
        return 0          # 아직 스캔한 적 없음
    root = os.path.realpath(args[0])
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        print(f"!fail 리포트 폴더를 열 수 없습니다: {root} ({e.__class__.__name__})")
        return 1
    rc = 0
    try:
        def is_dir(name):
            try:
                return stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
            except OSError:
                return False
        warn = lambda m: print("!warn " + m)  # noqa: E731
        for name in expired(os.listdir(fd), is_dir, days, now, warn):
            if not dry:
                try:
                    _remove(fd, name)
                except OSError as e:
                    print(f"!fail 지우지 못했습니다: {name} ({e.__class__.__name__}: {e.strerror or e})")
                    rc = 1
                    continue
            print(name)
    finally:
        os.close(fd)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
