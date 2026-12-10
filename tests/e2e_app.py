"""진짜 트레이 앱(doganiApp)의 두 창(달력·할일)을 브리지로 잇는 길 시험. e2e_ui.py 는 창을 따로 띄워 브리지가 없어서 여기서 봄.
화면은 offscreen, 설정·스페이스는 임시 폴더, 포트는 빈 포트라 실제 설정·노트·실행 중인 dogani 를 안 건드림 (mutex 도 안 잡음).
실행 (저장소 루트): "C:\\Program Files\\Python313\\python.exe" tests/e2e_app.py   — 30초쯤, 마지막 줄 "N/N 통과"
unittest discover 에는 안 걸림 (QtWebEngine 이 필요해 따로 돌림)"""
import faulthandler; faulthandler.dump_traceback_later(180, exit=True)
import os, sys, json, socket, tempfile, time, datetime as dt
APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
TMP = tempfile.mkdtemp(prefix="dogani-e2eapp-")
os.environ["DOGANI_HOME"] = os.path.join(TMP, "home")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, APP)
os.chdir(APP)

from PySide6.QtCore import QTimer, QEventLoop
from PySide6.QtWidgets import QApplication
import dogani

dogani.register_ui_scheme()
qapp = QApplication(sys.argv)
qapp.setQuitOnLastWindowClosed(False)


def wait(sec):
    loop = QEventLoop(); QTimer.singleShot(int(sec * 1000), loop.quit); loop.exec()


def until(cond, sec=8):
    """cond() 가 참이 될 때까지 (창 열기·페이지 읽기는 걸리는 시간이 들쭉날쭉)"""
    for _ in range(int(sec / 0.2)):
        r = cond()
        if r:
            return r
        wait(0.2)
    return cond()


def js(win, code):
    out = {}
    loop = QEventLoop()
    win.view.page().runJavaScript(code, 0, lambda r: (out.setdefault("r", r), loop.quit()))
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    return out.get("r")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  ← " + detail), flush=True)


# 스페이스: 오늘 노트에 태그·멤버, 일정에도 같은 태그·멤버 (달력 사이드바에 칩이 뜨게)
today = dt.date.today()
SPACE = os.path.join(TMP, "space")
folder = os.path.join(SPACE, today.strftime("%Y.%m"))
os.makedirs(folder)
with open(os.path.join(folder, f"{today:%y%m%d} {'월화수목금토일'[today.weekday()]}.md"), "w", encoding="utf-8") as f:
    f.write("- [ ] 통화 @홍길동 #A업체\n- [ ] 정리\n")
with open(os.path.join(SPACE, f"{today.year}일정.md"), "w", encoding="utf-8") as f:
    f.write(f"{today:%y%m%d}, 통화, #A업체 @홍길동\n")

# 네트워크 폴더 스페이스 둘: 꺼진 서버(폴더 확인 한 번에 20초 넘게 멈춤)와, 아직 없는 폴더(이 PC 관리 공유 \\127.0.0.1\C$ 로 가리킴)
DEAD = r"\\192.0.2.1\dogani-e2e"   # 문서용 주소라 늘 응답 없음
drive, rest = os.path.splitdrive(TMP)
LATER = rf"\\127.0.0.1\{drive[0]}${rest}\later" if drive else None
spaces = [{"kind": "local", "dir": SPACE}, {"kind": "local", "dir": DEAD}]
if LATER and os.path.isdir(os.path.dirname(LATER)):
    spaces.append({"kind": "local", "dir": LATER})
else:
    LATER = None   # 관리 공유가 막힌 PC 는 6번 뒤쪽을 건너뜀

cfg = dogani.load_config()
cfg.update(name="홍길동", port=free_port(), spaces=spaces)
t0 = time.time()
app = dogani.doganiApp(qapp, cfg)
check("0 꺼진 서버의 네트워크 폴더가 있어도 켤 때 안 멈춤", time.time() - t0 < 5, f"{time.time() - t0:.1f}초")
app.open_later()   # start() 가 창을 띄운 뒤 부르는 것
CLICK = "(sel, ctrl) => document.querySelector(sel).dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, ctrlKey: ctrl}))"
TAG = "#cal-tags label:has(input[data-tag=\"A업체\"]) .chip-t"
MEMBER = "#cal-members label:has(input[data-mem=\"홍길동\"])"
FOUND = "document.querySelectorAll('#cal-grid .cal-day.find-on').length"
SELS = "Array.from(document.querySelectorAll('#cal-groups label.chip-sel, #cal-members label.chip-sel, #cal-tags label.chip-sel')).map((l) => l.textContent.trim()).join(',')"
FINDING = "JSON.stringify([document.body.classList.contains('finding'), document.querySelectorAll('#find-list .find-item').length])"
IS_FINDING = "document.body.classList.contains('finding')"   # 닫은 뒤 목록은 숨긴 채 남음 → 닫힘은 이것만 봄

# 1. 할일 창이 닫힌 채 달력 태그 칩 클릭 → 할일 창이 열리며 모아 보기
cal = app.show_panel("cal")
until(lambda: js(cal, f"!!document.querySelector({json.dumps(TAG)})"))
check("1 달력 사이드바에 태그 칩", js(cal, f"!!document.querySelector({json.dumps(TAG)})") is True,
      repr(js(cal, "(document.getElementById('cal-tags') || {}).innerHTML")))
js(cal, f"({CLICK})({json.dumps(TAG)}, false)")
note = until(lambda: app.panels.get("note"))
check("1 태그 칩 클릭 → 닫혀 있던 할일 창이 열림", bool(note and until(note.isVisible)))   # 페이지를 그린 뒤에 보임 (reveal)
view = until(lambda: note and js(note, FINDING) == "[true,1]" and js(note, FINDING)) if note else None
check("1 열린 할일 창 = 모아 보기", view == "[true,1]", repr(note and js(note, FINDING)))

# 2. Ctrl+클릭으로 태그를 더하면 모아 보기가 바뀜
with open(os.path.join(folder, f"{today:%y%m%d} {'월화수목금토일'[today.weekday()]}.md"), "a", encoding="utf-8") as f:
    f.write("- [ ] 견적 #B업체\n")
with open(os.path.join(SPACE, f"{today.year}일정.md"), "a", encoding="utf-8") as f:
    f.write(f"{today:%y%m%d}, 견적, #B업체\n")
wait(2.5)
B = "#cal-tags label:has(input[data-tag=\"B업체\"]) .chip-t"
until(lambda: js(cal, f"!!document.querySelector({json.dumps(B)})"))
js(cal, f"({CLICK})({json.dumps(B)}, true)")
more = until(lambda: js(note, FINDING) == "[true,2]" and js(note, FINDING))
check("2 Ctrl+클릭으로 태그 더함 → 모아 보기도 두 태그", more == "[true,2]", repr(js(note, FINDING)))

# 3. 모아 보기 닫기(Esc) → 달력 날짜 표시·고른 태그도 풀림
js(note, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
closed = until(lambda: js(cal, FOUND) == 0 and js(cal, SELS) == "")
check("3 모아 보기 닫기 → 달력 날짜 테두리·고른 태그 풀림", bool(closed) and js(note, IS_FINDING) is False,
      repr((js(cal, FOUND), js(cal, SELS), js(note, FINDING))))

# 4. 노트 태그 칩 클릭 → 모아 보기 + 달력 날짜·사이드바 고름. 닫으면 노트로, 달력도 풀림
until(lambda: js(note, "document.querySelectorAll('#note-body .cm-chip').length") >= 2)
js(note, "document.querySelector('#note-body .cm-chip[data-label=\"#A업체\"]').dispatchEvent(new MouseEvent('mousedown', {bubbles: true, button: 0}))")
js(note, "document.dispatchEvent(new MouseEvent('mouseup', {bubbles: true, button: 0}))")
picked = until(lambda: js(cal, SELS) == "A업체" and js(cal, FOUND) > 0 and js(note, FINDING) == "[true,1]")
check("4 노트 태그 칩 클릭 → 모아 보기 + 달력 날짜·사이드바 고름", bool(picked),
      repr((js(cal, SELS), js(cal, FOUND), js(note, FINDING))))
js(note, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
back = until(lambda: js(cal, FOUND) == 0 and js(cal, SELS) == "" and js(note, "document.getElementById('note-body').offsetHeight > 0"))
check("4 닫으면 노트로 돌아오고 달력 표시도 지워짐", bool(back), repr((js(cal, FOUND), js(cal, SELS))))

# 5. 사이드바에서 멤버 고르기 → 노트의 그 멤버 칩에도 고른 표시
js(cal, f"({CLICK})({json.dumps(MEMBER + ' .chip-t')}, false)")
on = until(lambda: js(note, "document.querySelectorAll('#note-body .cm-chip.chip-on[data-label=\"@홍길동\"]').length") == 1)
check("5 사이드바 멤버 고르기 → 노트 멤버 칩도 고른 표시", bool(on),
      repr((js(cal, SELS), js(note, "Array.from(document.querySelectorAll('#note-body .cm-chip')).map((c) => c.className).join('|')"))))

# 6. 못 연 네트워크 폴더: 여는 중 → 못 엶, 폴더가 보이게 되면 다음 확인(팀 확인 주기 20초)에 저절로 열림
check("6 꺼진 서버는 여는 중으로 남음 (작업 스레드라 창은 그대로)", DEAD in app.opening, repr(app.opening))
if LATER:
    until(lambda: LATER not in app.opening)
    e = next(x for x in cfg["spaces"] if x["dir"] == LATER)
    check("6 없는 폴더 = 못 엶", LATER not in app.opening and not app.local_host(e.get("id")), repr(app.opening))
    os.makedirs(os.path.join(TMP, "later"))
    app.open_later()   # team_timer 한 번
    opened = until(lambda: app.local_host(e.get("id")))
    check("6 폴더가 보이게 되면 다음 확인에 열림", bool(opened), repr((e, app.opening)))
else:
    print(r"SKIP 6 관리 공유(\\127.0.0.1\C$)를 못 써서 '다시 열림' 은 건너뜀")

ok = sum(1 for _, o in results if o)
print(f"\n{ok}/{len(results)} 통과", flush=True)
for w in list(app.panels.values()):
    w.close()
if app.share:
    app.share.stop()
qapp.quit()
os._exit(0 if ok == len(results) else 1)
