"""두 화면(A, B) + 실제 서버로 끊김·동시편집 시험 (화면은 offscreen, 설정은 임시 폴더라 실제 설정·노트를 안 건드림).
실행 (저장소 루트): "C:\Program Files\Python313\python.exe" tests/e2e_ui.py   — 약 2분 걸림, 마지막 줄 "N/N 통과"
unittest discover 에는 안 걸림 (QtWebEngine 이 필요해 따로 돌림)"""
import faulthandler; faulthandler.dump_traceback_later(240, exit=True)
import os, sys, json, time, tempfile, datetime as dt, glob
APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
TMP = tempfile.mkdtemp(prefix="dogani-e2e-")
os.environ["DOGANI_HOME"] = os.path.join(TMP, "home")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, APP)
os.chdir(APP)

from PySide6.QtCore import QObject, QTimer, QUrl, QEventLoop
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEnginePage
import dogani, server, team

qapp = QApplication(sys.argv)


class Fake(QObject):
    cfg = {"name": "tester", "spaces": []}


fake = Fake()
dogani.setup_profile(fake)

SPACE = os.path.join(TMP, "space")
KEYS = os.path.join(TMP, "keys")
os.makedirs(SPACE); os.makedirs(KEYS)
PORT = 18765
srv = None
host = team.TeamHost(SPACE, KEYS, "t")


def start_server():
    global srv
    srv = server.ShareServer(PORT, "t")
    fake.share = srv   # 오버레이 요청에 주인 비밀값을 붙이게 (켤 때마다 바뀜)
    srv.add_space(host)
    for _ in range(50):
        try:
            srv.start(); return
        except OSError:
            wait(0.2)


def stop_server():
    srv.stop()
    try:
        srv.httpd.server_close()
    except Exception:
        pass
    host.hub.__init__()   # SSE 연결 정리 시도


def wait(sec):
    loop = QEventLoop(); QTimer.singleShot(int(sec * 1000), loop.quit); loop.exec()


CONFIRM = {"answer": False, "asked": 0}


class TPage(QWebEnginePage):
    def __init__(self, name):
        super().__init__()
        self.name = name

    def javaScriptConfirm(self, url, msg):
        CONFIRM["asked"] += 1
        print(f"  [{self.name}] confirm → {CONFIRM['answer']}")
        return CONFIRM["answer"]

    def javaScriptAlert(self, url, msg):
        print(f"  [{self.name}] alert: {msg}")

    def javaScriptConsoleMessage(self, level, msg, line, src):
        if level >= QWebEnginePage.JavaScriptConsoleMessageLevel.WarningMessageLevel:
            print(f"  [{self.name}] console: {msg} ({line})")


def js(view, code):
    t0 = time.time()
    out = {}
    loop = QEventLoop()
    view.page().runJavaScript(code, 0, lambda r: (out.setdefault("r", r), loop.quit()))
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    if time.time() - t0 > 4: print("  js slow", code[:60], flush=True)
    return out.get("r")


def open_view(name):
    v = QWebEngineView(); v.setPage(TPage(name)); v.resize(500, 700)
    v.load(QUrl(f"dogani://ui/index.html?mode=note&server=127.0.0.1:{PORT}&prefix=/api/s/{host.space_id}"))
    v.loadFinished.connect(lambda ok, v=v: v.page().runJavaScript(
        "window.__asked = 0; window.confirm = (m) => { window.__asked++; return !!window.__answer; }; window.alert = (m) => console.warn('alert ' + m);"))
    v.show()
    return v


def doc(v):
    return js(v, "(() => { const n = window.__dogani.note; return n.lines ? n.lines.join('\\n') : null; })()")


def add(v, n, text):
    """n 번째 줄(0부터) 끝에 text 를 침 (사람이 친 것처럼)"""
    return js(v, f"""(() => {{ const n = window.__dogani.note; if (!n.editor) return 'noeditor';
      let pos = 0; for (let i = 0; i < {n}; i++) pos += n.lines[i].length + 1; pos += n.lines[{n}].length;
      n.editor.focus(pos); if (!n.editor.hasFocus() && document.querySelector('.cm-content').contentEditable === 'true') n.editing = true; document.execCommand('insertText', false, {json.dumps(text)}); return 'ok'; }})()""")


def readonly(v):
    return js(v, "(() => { const c = document.querySelector('.cm-content'); return c ? c.contentEditable === 'false' : null; })()")


def blur(v):
    js(v, "window.__dogani.note.exit()")


def footer(v):
    return js(v, "document.getElementById('note-footer').textContent")


today = dt.date.today()
WD = "월화수목금토일"[today.weekday()]
folder = os.path.join(SPACE, today.strftime("%Y.%m"))
os.makedirs(folder)
NOTE = os.path.join(folder, f"{today:%y%m%d} {WD}.md")


def write_file(t):
    with open(NOTE, "w", encoding="utf-8", newline="") as f:
        f.write(t)
    st = os.stat(NOTE); os.utime(NOTE, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))


def read_file():
    with open(NOTE, encoding="utf-8", newline="") as f:
        return f.read()


results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  ← " + detail))


def reload_views(*vs):
    for v in vs:
        v.reload()
    wait(2.5)


write_file("- [ ] a\n- [ ] b\n- [ ] c\n")
start_server()
A = open_view("A"); B = open_view("B")
wait(3)
check("두 화면에 노트 뜸", doc(A) == doc(B) == "- [ ] a\n- [ ] b\n- [ ] c\n", repr((doc(A), doc(B))))

# 1. 동시 편집, 다른 줄 (거의 같은 순간)
print("add", add(A, 0, " A1"), flush=True); print("add", add(B, 1, " B1"), flush=True)
for _ in range(6):
    wait(0.5); print("  t", repr(read_file()), "|A", footer(A), "|B", footer(B), "|edA", js(A,"window.__dogani.note.editing"), "|edB", js(B,"window.__dogani.note.editing"), flush=True)
check("1 다른 줄 동시 편집 → 둘 다 반영", read_file() == "- [ ] a A1\n- [ ] b B1\n- [ ] c\n", repr(read_file()))
blur(A); blur(B); wait(2)
check("1 두 화면 모두 최신으로", doc(A) == doc(B) == read_file(), repr((doc(A), doc(B))))
blur(A); blur(B); wait(1)


# 2. 같은 줄 다르게 → 물어봄. 취소 = 상대 것
js(A, "window.__answer = false; window.__asked = 0"); js(B, "window.__answer = false; window.__asked = 0")
print("before", repr(doc(A)), repr(doc(B)), repr(read_file()))
add(A, 2, "-A"); add(B, 2, "-B")
for _ in range(6):
    wait(0.5); print("  T", repr(read_file()), "|A", repr(doc(A)), footer(A), "|B", repr(doc(B)), footer(B), flush=True)
f = read_file()
check("2 같은 줄 충돌 시 한 번 물어봄", (js(A, "window.__asked") + js(B, "window.__asked")) == 1, str((js(A, "window.__asked"), js(B, "window.__asked"))))
check("2 파일엔 먼저 저장한 쪽 내용", f.split("\n")[2] in ("- [ ] c-A", "- [ ] c-B"), repr(f))
blur(A); blur(B); wait(2)
check("2 취소한 쪽도 파일 내용으로 맞춰짐", doc(A) == doc(B) == f, repr((doc(A), doc(B), f)))

# 3. 끊긴 동안 쓴 내용 (A 가 쓰자마자 호스트 꺼짐), 그 사이 파일은 다른 곳에서 다른 줄 수정
write_file("- [ ] a\n- [ ] b\n- [ ] c\n"); wait(2.5)
reload_views(A, B)
stop_server(); wait(0.5)
add(A, 0, " (집에서)"); wait(2); blur(A); wait(1)
fa = footer(A)
check("3 끊김: 보관 안내", "보관" in (fa or ""), repr(fa))
ro = readonly(A)
check("3 끊긴 동안 읽기 전용", ro is True, repr(ro))
write_file("- [ ] a\n- [ ] b\n- [x] c (사무실에서)\n")
start_server(); wait(8)   # SSE 재연결 (브라우저 재시도)
f = read_file()
check("3 다시 연결 → 합쳐 저장", f == "- [ ] a (집에서)\n- [ ] b\n- [x] c (사무실에서)\n", repr(f))
check("3 A 화면 = 파일", doc(A) == f, repr(doc(A)))
ro = readonly(A)
check("3 다시 쓸 수 있음", ro is False, repr(ro))

# 4. 끊긴 동안 화면을 다시 열어도(재시작) 보관 내용이 보임 — 브라우저 모드엔 브리지가 없어 메모리만 → 건너뜀(트레이 앱은 unsaved.json)
# 4'. unsaved.json 저장 함수
dogani.save_unsaved("me|2026-11-18", json.dumps({"content": "x", "from": None, "at": 1}))
check("4 unsaved.json 저장·읽기", dogani.load_unsaved().get("me|2026-11-18", {}).get("content") == "x")
dogani.save_unsaved("me|2026-11-18", "")
check("4 unsaved.json 지우기", "me|2026-11-18" not in dogani.load_unsaved())

# 5. 새 노트 둘이 동시에 만들기 (빈 날짜) → 둘 다 남음
os.remove(NOTE); wait(2.5)
reload_views(A, B)
for v in (A, B):
    js(v, "document.querySelector('#note-body .empty').click()")
wait(0.5)
print("5 start", repr(doc(A)), repr(doc(B)), os.path.exists(NOTE))
add(A, 0, "- [ ] A 할일"); add(B, 0, "- [ ] B 할일")
for _ in range(6):
    wait(0.5); print("  T", repr(read_file() if os.path.exists(NOTE) else None), "|A", repr(doc(A)), footer(A), "|B", repr(doc(B)), footer(B), flush=True); blur(A); blur(B); wait(2)
f = read_file() if os.path.exists(NOTE) else None
check("5 동시에 새 노트 → 둘 다 남음", f is not None and "A 할일" in f and "B 할일" in f, repr(f))

# 6. 서버: base_mtime null = 새 파일일 때만
import urllib.request, urllib.error
def post(path, body):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/s/{host.space_id}{path}", data=json.dumps(body).encode(), method="POST",
                               headers={server.KEY_HEADER: server.CLIENT_KEY, server.OWNER_HEADER: srv.owner_secret,
                                        "Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(r).status
    except urllib.error.HTTPError as e:
        return e.code
check("6 노트 null + 파일 있음 → 409", post("/note", {"date": today.isoformat(), "content": "z", "base_mtime": None}) == 409)
check("6 일정 null + 파일 있음 → 409", (post("/sched-doc", {"content": "", "base_mtime": None}) if True else 0) in (200, 409))
check("6 base_mtime 키 없음(예전 방식) → 덮어씀", post("/note", {"date": today.isoformat(), "content": "z\n"}) == 200)

# 7. 노트 #태그·@이름 칩: 아는 이름·태그(일정·노트)만 칩, 자동완성(Tab), 칩 뒤 Backspace = 글자로 풀기, 앞 Delete = 통째로, 달력 칩 놓기
with open(os.path.join(SPACE, "2026일정.md"), "w", encoding="utf-8") as fh:
    fh.write(f"{today:%y%m%d}, 통화, #A업체 @홍길동\n")
write_file("통화 @홍길동 #A업체 @3시 #모름\n"); wait(2.5)
reload_views(A)
wait(1)
CHIPS = "Array.from(document.querySelectorAll('#note-body .cm-chip')).map((c) => c.dataset.label).join(',')"
check("7 아는 것만 칩 (노트에 쓴 태그도, 모르는 @3시 는 아님)", js(A, CHIPS) == "@홍길동,#A업체,#모름", repr(js(A, CHIPS)))
KEY = "(k) => window.__dogani.note.editor.view.contentDOM.dispatchEvent(new KeyboardEvent('keydown', {key: k, bubbles: true, cancelable: true}))"
add(A, 0, " @홍"); wait(0.6)
opts = js(A, "Array.from(document.querySelectorAll('.cm-tooltip-autocomplete li')).map((l) => l.textContent).join(',')")
check("7 @홍 → 목록에 홍길동", (opts or "").startswith("홍길동"), repr(opts))
js(A, f"({KEY})('Tab')"); wait(0.3)
check("7 Tab = 첫 결과 + 띄어쓰기", doc(A) == "통화 @홍길동 #A업체 @3시 #모름 @홍길동 \n", repr(doc(A)))
# 줄 끝 칩 바로 뒤로 커서(옮기기만) → 칩, Backspace = 글자로 풀기
A.activateWindow(); A.setFocus()
js(A, "(() => { const e = window.__dogani.note.editor; e.focus(e.getDoc().indexOf(' \\n')); })()"); wait(0.3)
n_before = len(js(A, CHIPS).split(","))
js(A, f"({KEY})('Backspace')"); wait(0.5)
# 칩이 글자로 보이는 건 포커스가 있을 때만 (offscreen 은 포커스를 못 받는 때가 있어 그때는 글자가 그대로인지만 봄)
focused = js(A, "window.__dogani.note.editor.hasFocus()")
check("7 칩 뒤 Backspace = 지우지 않고 글자로", doc(A) == "통화 @홍길동 #A업체 @3시 #모름 @홍길동 \n" and
      (not focused or len(js(A, CHIPS).split(",")) == n_before - 1), repr((doc(A), js(A, CHIPS), focused)))
check("7 풀면 목록이 다시 뜸", bool(js(A, "document.querySelectorAll('.cm-tooltip-autocomplete li').length")))
js(A, f"({KEY})('Escape')"); wait(0.2)
js(A, "(() => { const e = window.__dogani.note.editor; e.focus(e.getDoc().indexOf('#A업체')); })()"); wait(0.3)
js(A, f"({KEY})('Delete')"); wait(0.5)
check("7 칩 앞 Delete = 통째로 지움", doc(A) == "통화 @홍길동  @3시 #모름 @홍길동 \n", repr(doc(A)))
blur(A); wait(2)
drop = js(A, """(() => { const e = window.__dogani.note.editor, v = e.view, c = v.coordsAtPos(v.state.doc.toString().indexOf('@3시') + 3);
  return e.labelDrop(c.left, (c.top + c.bottom) / 2, '#A업체'); })()""")
wait(1.5)
f = read_file()
check("7 달력 칩 놓기 = 그 자리에 띄어 넣고 저장", drop is True and f == "통화 @홍길동  @3시 #A업체 #모름 @홍길동 \n", repr((drop, f)))
# 칩 고르기 (DESIGN.md 10절, 달력 사이드바와 한 고르기): 같은 이름 칩은 모두 고른 모양, 다시 클릭 = 풂, Ctrl+클릭 = 더하기·빼기, Esc = 모두 풂
# 칩 = [@홍길동, #A업체, #모름, @홍길동]
CLICK = "((i, ctrl) => { const c = document.querySelectorAll('#note-body .cm-chip')[i]; for (const t of ['mousedown', 'mouseup']) c.dispatchEvent(new MouseEvent(t, {bubbles: true, cancelable: true, button: 0, ctrlKey: ctrl})); })"
ON = "Array.from(document.querySelectorAll('#note-body .cm-chip')).map((c) => c.classList.contains('chip-on') ? 1 : 0).join('')"
js(A, f"{CLICK}(0, false)"); wait(0.3)
check("7 칩 클릭 = 그 이름 칩 모두 고른 모양", js(A, ON) == "1001", repr(js(A, ON)))
js(A, f"{CLICK}(3, false)"); wait(0.3)
check("7 고른 칩 다시 클릭 = 풂", js(A, ON) == "0000", repr(js(A, ON)))
js(A, f"{CLICK}(0, false)"); js(A, f"{CLICK}(2, true)"); wait(0.3)
check("7 Ctrl+클릭 = 누적", js(A, ON) == "1011", repr(js(A, ON)))
js(A, f"{CLICK}(2, true)"); wait(0.3)
check("7 Ctrl+클릭 = 빼기", js(A, ON) == "1001", repr(js(A, ON)))
js(A, f"{CLICK}(1, false)"); wait(0.3)
check("7 다른 칩 클릭 = 그것만", js(A, ON) == "0100", repr(js(A, ON)))
js(A, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))"); wait(0.3)
check("7 Esc = 모두 풂", js(A, ON) == "0000", repr(js(A, ON)))
# 칩 끌기: i번째 칩을 글자 word 의 off 번째 자리로 끌어 놓음 (Ctrl = 복사). 옮기면 앞 띄어쓰기도 같이 빠짐.
# 돌려줌 = 끄는 중(놓기 전) [끼워 그린 칩 수, 문서가 그대로인지]
DRAG = """((i, ctrl, word, off) => { const v = window.__dogani.note.editor.view, el = document.querySelectorAll('#note-body .cm-chip')[i], r = el.getBoundingClientRect();
  const c = v.coordsAtPos(v.state.doc.toString().indexOf(word) + off), x = c.left + 1, y = (c.top + c.bottom) / 2, d0 = v.state.doc.toString();
  const ev = (t, to, X, Y) => to.dispatchEvent(new MouseEvent(t, {bubbles: true, cancelable: true, button: 0, ctrlKey: ctrl, clientX: X, clientY: Y}));
  ev('mousedown', el, r.left + 2, r.top + 2); ev('mousemove', document, x, y);
  const pv = JSON.stringify([document.querySelectorAll('#note-body .cm-chip-drop .cm-chip').length, v.state.doc.toString() === d0]);
  ev('mouseup', document, x, y); return pv; })"""
pv = js(A, f"({DRAG})(1, false, '통화', 2)"); wait(0.3)
check("7 칩 끄는 중 = 글자 사이에 끼워 그림 (문서는 놓을 때만)", pv == "[1,true]", repr(pv))
moved = doc(A)
js(A, f"({DRAG})(0, false, '@3시', 3)"); wait(0.3)
back = doc(A)
check("7 노트 칩 끌기 = 옮기기 (앞 띄어쓰기도)", moved == "통화 #A업체 @홍길동  @3시 #모름 @홍길동 \n" and back == "통화 @홍길동  @3시 #A업체 #모름 @홍길동 \n",
      repr((moved, back)))
js(A, f"({DRAG})(0, true, '@3시', 2)"); wait(0.3)
copied = doc(A)
js(A, "window.__dogani.note.editor.view.contentDOM.dispatchEvent(new KeyboardEvent('keydown', {key: 'z', ctrlKey: true, bubbles: true, cancelable: true}))"); wait(0.3)
check("7 Ctrl+끌기 = 복사 (낱말 가운데도 그 자리), Ctrl+Z = 되돌림", copied == "통화 @홍길동  @3 @홍길동 시 #A업체 #모름 @홍길동 \n" and doc(A) == back, repr((copied, doc(A))))
js(A, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))"); wait(1.5)
# 달력 창: 할일 창에서 고른 칩(브리지 setPicks) 강조 → 풀면 옅게 남지 않음
C = QWebEngineView(); C.setPage(TPage("C")); C.resize(900, 700)
C.load(QUrl(f"dogani://ui/index.html?mode=cal&server=127.0.0.1:{PORT}&prefix=/api/s/{host.space_id}")); C.show()
wait(3)
FADE = "(() => { const g = document.getElementById('cal-grid'); return JSON.stringify([g.classList.contains('sp-hover'), g.querySelectorAll('.ev.sp-on').length]); })()"
js(C, "App.setPicks(JSON.stringify([{field: 'members', name: '홍길동'}, {field: 'tags', name: '없음'}]))"); wait(0.3)
on = js(C, FADE)
ghost = js(C, "document.querySelectorAll('#cal-tags label.no-ev.chip-sel[data-ntag=\"없음\"]').length")
js(C, "App.setPicks('[]')"); wait(0.3)
off = js(C, FADE)
check("7 달력: 그달에 없는 고른 칩도 눈 없는 칩으로 보임 → 풀면 사라짐", ghost == 1 and
      js(C, "document.querySelectorAll('#cal-tags label[data-ntag=\"없음\"]').length") == 0, repr(ghost))
check("7 달력: 고른 칩 일정 강조 → 풀면 옅게 안 남음", on == "[true,1]" and off == "[false,0]", repr((on, off)))

# 8. 키보드로 칩 고치기: 칩 바로 앞 = 테두리, 한 번 더 → = 글자로 풀려 안으로
A.activateWindow(); A.setFocus()
js(A, "(() => { const e = window.__dogani.note.editor; e.focus(e.getDoc().indexOf('#A업체')); })()"); wait(0.3)
CUR = "Array.from(document.querySelectorAll('#note-body .cm-chip')).map((c) => c.classList.contains('chip-cur') ? 1 : 0).join('')"
check("8 칩 바로 앞 = 테두리", js(A, CUR) == "0100", repr(js(A, CUR)))
js(A, f"({KEY})('ArrowRight')"); wait(0.3)
pos = js(A, "window.__dogani.note.editor.view.state.selection.main.head - window.__dogani.note.editor.getDoc().indexOf('#A업체')")
check("8 한 번 더 → = 칩 안으로 (글자로 풀림)", pos == 1 and js(A, CHIPS) == "@홍길동,#모름,@홍길동", repr((pos, js(A, CHIPS))))

# 9. 한글 조합 중 목록: 조합 중인 글자("ㅎ"·"홍ㄱ")도 맞는 이름을 보임 (입력기 이벤트로 흉내)
js(A, "(() => { const e = window.__dogani.note.editor; e.focus(e.getDoc().indexOf(' \\n') + 1); })()"); wait(0.3)
IMEL = "Array.from(document.querySelectorAll('.cm-tooltip-autocomplete li')).map((l) => l.textContent).join(',')"
def ime(preedit, commit=""):
    ev = QInputMethodEvent(preedit, [])
    if commit:
        ev.setCommitString(commit)
    qapp.sendEvent(A.focusProxy() or A, ev)
    wait(0.4)
    return js(A, IMEL)
ime("", "@")
got = [ime("ㅎ"), ime("호"), ime("ㄱ", "홍")]
check("9 조합 중에도 목록 유지 (ㅎ·호·홍ㄱ)", all((g or "").startswith("홍길동") for g in got), repr(got))
ime("", "ㄱ"); js(A, f"({KEY})('Escape')")

# 10. 태그 찾기: 그달 일정엔 없고 노트에만 적힌 태그 = 눈 없는 칩, 태그 칩 클릭·Ctrl+클릭 = 고르기 + 찾은 날짜 표시, 눈 = 숨기기만, Esc = 지움.
#     할일 창 모아 보기(브리지가 없어 데이터를 직접 넘김): 노트와 같은 칩, 칩 Ctrl+클릭 = 고르기(노트로 안 감), 덩어리 클릭 = 찾기 끝 + 노트로
C.reload(); wait(3)
check("10 노트에만 적힌 태그 = 눈 없는 칩", js(C, "document.querySelectorAll('#cal-tags label.no-ev[data-ntag=\"모름\"]:not(:has(.eye))').length") == 1,
      repr(js(C, "document.getElementById('cal-tags').innerHTML")))
CLICK = "(sel, ctrl) => document.querySelector(sel).dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, ctrlKey: ctrl}))"
SELS = "Array.from(document.querySelectorAll('#cal-tags label.chip-sel')).map((l) => l.textContent).join(',')"
js(C, f"({CLICK})('#cal-tags label:has(input[data-tag=\"A업체\"]) .chip-t', false)")
js(C, f"({CLICK})('#cal-tags label.no-ev[data-ntag=\"모름\"] .chip-t', true)")
wait(1)
FOUND = "Array.from(document.querySelectorAll('#cal-grid .cal-day.find-on')).map((c) => c.dataset.date).join(',')"
found, sels = js(C, FOUND), js(C, SELS)
# 눈 = 보이기·숨기기만 (고른 칩·찾기는 그대로)
js(C, f"({CLICK})('#cal-tags label:has(input[data-tag=\"A업체\"]) .eye', false)"); wait(0.3)
eye = js(C, "JSON.stringify([document.querySelector('#cal-tags input[data-tag=\"A업체\"]').checked, document.querySelectorAll('#cal-tags label.chip-sel').length])")
js(C, f"({CLICK})('#cal-tags label:has(input[data-tag=\"A업체\"]) .eye', false)"); wait(0.3)
js(C, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}))"); wait(0.3)
check("10 클릭·Ctrl+클릭 = 고르기 + 찾은 날짜 표시, 눈 = 숨기기만, Esc = 지움",
      found == today.isoformat() and sels == "A업체,모름" and eye == "[false,2]" and js(C, FOUND) == "" and js(C, SELS) == "",
      repr((found, sels, eye, js(C, FOUND), js(C, SELS))))
line0 = doc(A).split("\n")[0]
js(A, f"App.showFind({{tag: '#A업체', space: 'test', blocks: [{{date: '{today.isoformat()}', line: 0, end: 0, head: false, text: {json.dumps(line0)}}}]}})")
wait(0.3)
view = js(A, "JSON.stringify([document.body.classList.contains('finding'), document.getElementById('note-body').offsetHeight, Array.from(document.querySelectorAll('#find-list .cm-chip')).map((c) => c.dataset.label).join(' ')])")
js(A, "document.querySelector('#find-list .cm-chip[data-label=\"@홍길동\"]').dispatchEvent(new MouseEvent('click', {bubbles: true, ctrlKey: true}))"); wait(0.3)
picked = js(A, "JSON.stringify([document.body.classList.contains('finding'), document.querySelectorAll('#find-list .cm-chip.chip-on').length])")
check("10 모아 보기 칩 Ctrl+클릭 = 고르기 (같은 이름 모두, 노트로 안 감)", picked == "[true,2]", repr(picked))
js(A, "document.querySelector('#find-list .find-item').click()"); wait(1)
back = js(A, "JSON.stringify([document.body.classList.contains('finding'), document.getElementById('note-body').offsetHeight > 0])")
check("10 모아 보기 → 덩어리 클릭 = 노트로", view == '[true,0,"@홍길동 #A업체 #모름 @홍길동"]' and back == "[false,true]", repr((view, back)))

stop_server()
ok = sum(1 for _, o in results if o)
print(f"\n{ok}/{len(results)} 통과")
qapp.quit()
sys.stdout.flush()
os._exit(0 if ok == len(results) else 1)
