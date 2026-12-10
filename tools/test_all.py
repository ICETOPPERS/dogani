"""시험 세 묶음(Python·JS·e2e)을 한 번에 돌리고 CHECKSHEET "시험" 에 붙일 한 줄을 출력.

명령 셋을 따로 치고 통과 개수를 눈으로 세다 틀리는 일이 잦아서 만듦. 각 묶음의 원래 출력은 그대로 흘려보내고
끝에 요약만 덧붙임. 시험이 쓰는 임시 폴더·포트 처리는 각 시험 파일이 하므로 여기선 실행만.
    "/c/Program Files/Python313/python.exe" tools/test_all.py          # Python·JS
    "/c/Program Files/Python313/python.exe" tools/test_all.py --e2e    # + 화면 2개 (1~2분)
하나라도 실패하면 종료 코드 1.
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
# PATH 의 python 은 PySide6 가 없는 버전일 수 있어 지금 돌리는 python 을 그대로 씀 (SPEC §9)
PY = sys.executable
NODE_FALLBACK = r"C:\Program Files\nodejs\node.exe"


def run(cmd):
    """명령을 돌리며 출력을 그대로 보여 주고, 요약용으로 모아 돌려줌."""
    print(f"\n=== {' '.join(cmd)}", flush=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", QT_QPA_PLATFORM="offscreen")
    p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    out = []
    for line in p.stdout:
        sys.stdout.write(line)
        out.append(line)
    return p.wait(), "".join(out)


def py_summary(code, out):
    """unittest 끝줄 'Ran N tests' + OK/FAILED 에서 (통과, 전체)."""
    m = re.search(r"Ran (\d+) tests?", out)
    if not m:
        return None
    total = int(m.group(1))
    bad = sum(int(n) for n in re.findall(r"(?:failures|errors)=(\d+)", out))
    return total - bad, total


def node_summary(code, out):
    """node --test 끝의 'ℹ pass N' · 'ℹ tests N' (tap 출력이면 '#')."""
    t, p = re.search(r"^[#ℹ] tests (\d+)", out, re.M), re.search(r"^[#ℹ] pass (\d+)", out, re.M)
    return (int(p.group(1)), int(t.group(1))) if t and p else None


def e2e_summary(code, out):
    """e2e_ui.py·e2e_app.py 끝줄 'N/M 통과'."""
    m = re.findall(r"(\d+)/(\d+) 통과", out)
    return (int(m[-1][0]), int(m[-1][1])) if m else None


def main():
    ap = argparse.ArgumentParser(description="dogani 시험 묶음 실행")
    ap.add_argument("--e2e", action="store_true", help="화면 2개 + 서버 시험도 돌림 (1~2분)")
    a = ap.parse_args()
    # 콘솔이 cp949 면 node 의 ✔ 같은 글자에서 죽으므로 못 찍는 글자는 ? 로
    sys.stdout.reconfigure(errors="replace")

    node = shutil.which("node") or NODE_FALLBACK
    suites = [("Python", [PY, "-m", "unittest", "discover", "-s", "tests", "-v"], py_summary),
              ("node", [node, "--test", "tests/"], node_summary)]
    if a.e2e:
        suites.append(("e2e", [PY, "tests/e2e_ui.py"], e2e_summary))
        suites.append(("e2e 앱", [PY, "tests/e2e_app.py"], e2e_summary))

    parts, failed = [], False
    for name, cmd, summarize in suites:
        try:
            code, out = run(cmd)
        except OSError as e:  # node 가 없을 때 등: 나머지 묶음은 계속
            code, out = 1, str(e)
        s = summarize(code, out)
        ok = code == 0 and s is not None and s[0] == s[1]
        failed |= not ok
        parts.append(f"{name} {s[0]}/{s[1]}" if s else f"{name} 결과 못 읽음")

    print(f"\n- {datetime.date.today():%m-%d} {' · '.join(parts)} {'통과' if not failed else '실패 있음'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
