"""배포 태그·릴리스 손작업 묶음 (배포하는 PC 에서만). 절차 전체는 /release 스킬.

    python tools/release.py next                  오늘 쓸 다음 버전 이름
    python tools/release.py msg  v26.12.03.01     CHANGELOG 절 → 태그 메시지(평문) 미리 보기
    python tools/release.py tag  v26.12.03.01 [--push]   HEAD 에 주석 태그 (점검 뒤). --push 면 main·태그 push
    python tools/release.py retag v26.12.02.01 [--push]  이미 단 태그의 메시지만 CHANGELOG 대로 바꿈 (커밋·날짜 그대로)
    python tools/release.py release v26.12.03.01  dist/dogani-setup.exe 로 Release 를 올리고 예전 Release 는 지움
    python tools/release.py check                 태그↔CHANGELOG·origin·메시지·Release 가 맞는지

태그 메시지를 CHANGELOG 에서 손으로 옮겨 적다 백틱·글자가 어긋나는 일이 잦아서 만듦.
메시지는 늘 HEAD 에 커밋된 CHANGELOG 에서 만듦: 작업 폴더만 고친 글로 태그를 달면 둘이 다시 어긋남.
"""
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

TAG_RE = re.compile(r"^v\d{2}\.\d{2}\.\d{2}\.\d{2}$")
HEAD_RE = re.compile(r"^## (v\d{2}\.\d{2}\.\d{2}\.\d{2}) \((\d{4}-\d{2}-\d{2})\)\s*$")
UNRELEASED = "## 다음 버전 (미배포)"
# Release 는 설치 파일만 담는 자리라 제목 고정·본문 없음 (앱 변경 내역은 태그 메시지에)
RELEASE_TITLE = "Installer (Windows, x64)"
SETUP = os.path.join(ROOT, "dist", "dogani-setup.exe")
GH_DEFAULT = r"C:\Program Files\GitHub CLI\gh.exe"


# ── 글 다루기 (시험 대상: git 없이 돌아감) ──────────────────────────────

def parse_changelog(text):
    """CHANGELOG 글 → [(버전, 날짜, [항목 줄])], 위에서부터. '다음 버전 (미배포)' 절은 뺌.
    깨진 머리줄(## 로 시작하지만 버전 모양이 아님)은 그 절을 통째로 건너뜀 (태그와 짝지을 수 없음)"""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("## "):
            m = HEAD_RE.match(line)
            cur = (m.group(1), m.group(2), []) if m else None
            if cur:
                out.append(cur)
        elif cur and line.strip():
            cur[2].append(line.rstrip())
    return out


def tag_message(text, tag):
    """그 버전 태그 메시지: 첫 줄 '버전 (날짜)', 빈 줄, 항목을 '- '·백틱만 뺀 평문. 절이 없으면 None"""
    for ver, date, items in parse_changelog(text):
        if ver == tag:
            body = [re.sub(r"^- ", "", s).replace("`", "") for s in items]
            return f"{ver} ({date})\n\n" + "\n".join(body) + "\n"
    return None


def next_version(tags, today):
    """오늘 날짜 + 그날 가장 큰 번호 + 1. 이미 더 큰(미래 날짜) 태그가 있으면 None (업데이트는 이름 최댓값만 받음)"""
    prefix = today.strftime("v%y.%m.%d.")
    names = [t for t in tags if TAG_RE.match(t)]
    same = [int(t[-2:]) for t in names if t.startswith(prefix)]
    ver = f"{prefix}{max(same, default=0) + 1:02d}"
    if names and max(names) >= ver:
        return None
    return ver


def compare_tags(tags, versions):
    """(CHANGELOG 에 없는 태그, 태그가 없는 CHANGELOG 버전). 1:1 이어야 함"""
    tags, versions = set(tags), set(versions)
    return sorted(tags - versions), sorted(versions - tags)


def same_message(a, b):
    """git 이 끝 빈 줄·줄 끝 공백을 다듬어 저장하므로 그만큼은 같게 봄"""
    def norm(s):
        return "\n".join(line.rstrip() for line in (s or "").strip().splitlines())
    return norm(a) == norm(b)


# ── git·gh ────────────────────────────────────────────────────────────

def git(*args, env=None):
    p = subprocess.run(["git", "-C", ROOT, *args], capture_output=True, env=env)
    if p.returncode:
        sys.exit(f"git {' '.join(args)} 실패:\n{p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout.decode("utf-8")


def gh(*args):
    exe = GH_DEFAULT if os.path.exists(GH_DEFAULT) else shutil.which("gh")
    if not exe:
        sys.exit("gh 를 찾지 못함")
    p = subprocess.run([exe, *args], capture_output=True, cwd=ROOT)
    if p.returncode:
        sys.exit(f"gh {' '.join(args)} 실패:\n{p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout.decode("utf-8")


def local_tags():
    return [t for t in git("tag", "--list", "v*").split() if TAG_RE.match(t)]


def head_changelog():
    """HEAD 에 커밋된 CHANGELOG. 작업 폴더 것과 다르면 멈춤 (커밋 안 된 글로 태그를 달지 않게)"""
    committed = git("show", "HEAD:CHANGELOG.md")
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        if f.read().replace("\r\n", "\n") != committed.replace("\r\n", "\n"):
            sys.exit("CHANGELOG.md 가 커밋되지 않은 채 바뀌어 있음. 먼저 커밋할 것")
    return committed


def stored_message(tag):
    """태그에 저장된 메시지 (서명 덩어리는 뺌)"""
    return git("for-each-ref", f"refs/tags/{tag}", "--format=%(contents:subject)%0a%0a%(contents:body)")


def check_signature(tag, rev="HEAD"):
    """rev 의 app/release.sig 가 이 태그 이름으로, 그 rev 의 SIGN_KEYS 로 맞는지. 맞으면 None, 아니면 이유"""
    import codesign
    import sign_release
    files = {}
    for entry in git("ls-tree", "-r", "-z", rev, "--", "app").split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        rel = path[len("app/"):]
        if codesign.wanted(rel) or rel == codesign.SIG_NAME:
            files[rel] = subprocess.run(["git", "-C", ROOT, "cat-file", "blob", meta.split()[2]],
                                        capture_output=True, check=True).stdout
    keys = sign_release.sign_keys(files.get("updater.py", b"").decode("utf-8", "replace"))
    if not keys:
        return "app/updater.py 에서 SIGN_KEYS 를 찾지 못함"
    return codesign.check(tag, files, keys)


def write_temp(text):
    fd, path = tempfile.mkstemp(prefix="dogani-tag-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


# ── 명령 ──────────────────────────────────────────────────────────────

def cmd_next():
    ver = next_version(local_tags(), datetime.date.today())
    if not ver:
        sys.exit(f"오늘 날짜보다 큰 태그가 이미 있음: {max(local_tags())}")
    print(ver)


def cmd_msg(tag):
    msg = tag_message(head_changelog(), tag)
    if not msg:
        sys.exit(f"CHANGELOG 에 {tag} 절이 없음")
    print(msg, end="")


def cmd_tag(tag, push):
    if not TAG_RE.match(tag):
        sys.exit(f"태그 모양이 아님: {tag}")
    tags = local_tags()
    if tag in tags:
        sys.exit(f"이미 있는 태그: {tag} (메시지만 바꾸려면 retag)")
    if tags and max(tags) >= tag:
        sys.exit(f"가장 큰 태그 {max(tags)} 보다 커야 함")
    if git("rev-parse", "--abbrev-ref", "HEAD").strip() != "main":
        sys.exit("main 브랜치에서만 태그를 닮")
    if git("status", "--porcelain", "--untracked-files=no"):
        print("주의: 커밋 안 된 변경이 있음 (태그에는 안 들어감)")
    text = head_changelog()
    first = parse_changelog(text)
    if not first or first[0][0] != tag or UNRELEASED in text:
        sys.exit(f"CHANGELOG 맨 위 절이 {tag} 가 아님 ('다음 버전 (미배포)' 를 이 버전으로 바꿔 커밋할 것)")
    subject = git("log", "-1", "--format=%s").strip()
    if not subject.startswith(tag + " "):
        sys.exit(f"HEAD 커밋 메시지가 '{tag} …' 로 시작하지 않음: {subject}")
    err = check_signature(tag)
    if err:
        sys.exit(f"HEAD 의 배포 서명이 맞지 않음: {err} (sign_release.py 를 다시 돌려 커밋할 것)")
    path = write_temp(tag_message(text, tag))
    try:
        git("tag", "-a", tag, "-F", path)
    finally:
        os.remove(path)
    print(f"{tag} 태그를 닮 ({git('rev-parse', '--short', 'HEAD').strip()})")
    if push:
        git("push", "origin", "main")
        git("push", "origin", tag)
        print("main·태그 push 함")


def cmd_retag(tag, push):
    if tag not in local_tags():
        sys.exit(f"없는 태그: {tag}")
    msg = tag_message(head_changelog(), tag)
    if not msg:
        sys.exit(f"CHANGELOG 에 {tag} 절이 없음")
    if same_message(stored_message(tag), msg):
        print(f"{tag}: 메시지가 이미 같음")
        return
    commit = git("rev-list", "-n", "1", tag).strip()
    # 태그가 가리키는 커밋은 그대로 (받은 PC·release.sig 가 그 커밋 기준), 날짜도 원래 것으로
    date = git("for-each-ref", f"refs/tags/{tag}", "--format=%(taggerdate:iso-strict)").strip()
    path = write_temp(msg)
    try:
        git("tag", "-a", "-f", tag, commit, "-F", path, env=dict(os.environ, GIT_COMMITTER_DATE=date))
    finally:
        os.remove(path)
    print(f"{tag}: 메시지 바꿈 (커밋 {commit[:7]}, 날짜 {date})")
    if push:
        # 지웠다 다시 올리지 않고 덮어씀: 그 사이 동료 PC 가 최신 태그를 못 보는 틈이 생기지 않게
        git("push", "-f", "origin", tag)
        print("origin 태그 덮어씀")


def cmd_release(tag):
    if not os.path.exists(SETUP):
        sys.exit(f"설치 파일이 없음: {SETUP} (build.bat 먼저)")
    if not git("ls-remote", "--tags", "origin", f"refs/tags/{tag}").strip():
        sys.exit(f"origin 에 {tag} 태그가 없음. 태그를 먼저 push 할 것")
    old = [line.split("\t")[0] for line in gh("release", "list", "--json", "tagName",
                                                "--jq", ".[].tagName").splitlines() if line]
    gh("release", "create", tag, SETUP, "--title", RELEASE_TITLE, "--notes", "")
    print(f"Release 올림: {tag}")
    for t in old:
        if t != tag:
            gh("release", "delete", t, "--yes")   # --cleanup-tag 금지: 태그는 남김
            print(f"예전 Release 지움: {t} (태그는 남김)")


def cmd_check():
    problems = []
    tags = local_tags()
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        text = f.read()
    versions = [v for v, _, _ in parse_changelog(text)]
    only_tag, only_log = compare_tags(tags, versions)
    problems += [f"CHANGELOG 에 없는 태그: {t}" for t in only_tag]
    problems += [f"태그가 없는 CHANGELOG 버전: {v}" for v in only_log]

    local = {}
    for line in git("for-each-ref", "refs/tags", "--format=%(objectname) %(refname:short)").splitlines():
        sha, name = line.split(" ", 1)
        if TAG_RE.match(name):
            local[name] = sha
    remote = {}
    for line in git("ls-remote", "--tags", "origin").splitlines():
        sha, ref = line.split("\t")
        name = ref[len("refs/tags/"):]
        if TAG_RE.match(name):
            remote[name] = sha
    for name in sorted(set(local) | set(remote)):
        if local.get(name) != remote.get(name):
            where = "로컬에만" if name not in remote else "origin 에만" if name not in local else "로컬·origin 이 다름"
            problems.append(f"태그 {name}: {where}")

    for tag in sorted(set(tags) & set(versions)):
        if not same_message(stored_message(tag), tag_message(text, tag)):
            problems.append(f"태그 {tag}: 메시지가 CHANGELOG 와 다름 (retag)")

    rels = gh("release", "list", "--json", "tagName,name", "--jq", '.[] | .tagName + "\t" + .name').splitlines()
    if len(rels) != 1:
        problems.append(f"Release 가 {len(rels)}개 (하나여야 함)")
    for line in rels:
        rtag, name = line.split("\t", 1)
        body = gh("release", "view", rtag, "--json", "body", "--jq", ".body").strip()
        if name != RELEASE_TITLE:
            problems.append(f"Release {rtag}: 제목이 '{name}' ('{RELEASE_TITLE}' 이어야 함)")
        if body:
            problems.append(f"Release {rtag}: 본문이 비어 있지 않음")

    for p in problems:
        print("- " + p)
    print(f"태그 {len(tags)}개 · Release {len(rels)}개 · " + ("문제 없음" if not problems else f"문제 {len(problems)}개"))
    sys.exit(1 if problems else 0)


def main(argv):
    push = "--push" in argv
    args = [a for a in argv if a != "--push"]
    if args == ["next"]:
        cmd_next()
    elif args == ["check"]:
        cmd_check()
    elif len(args) == 2 and args[0] == "msg":
        cmd_msg(args[1])
    elif len(args) == 2 and args[0] == "tag":
        cmd_tag(args[1], push)
    elif len(args) == 2 and args[0] == "retag":
        cmd_retag(args[1], push)
    elif len(args) == 2 and args[0] == "release":
        cmd_release(args[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")   # Git Bash 로 받으면 cp949 로 깨짐
    main(sys.argv[1:])
