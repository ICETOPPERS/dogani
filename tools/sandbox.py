"""Windows Sandbox 로 '깨끗한 다른 PC' 시험: 설치 파일 설치·실행·덮어 설치·자동 업데이트식 설치·제거, 다른 IP 에서 참여.

    "/c/Program Files/Python313/python.exe" tools/sandbox.py          설치~제거를 자동으로 돌리고 결과를 여기에 출력 (Sandbox 창은 최소화)
    "/c/Program Files/Python313/python.exe" tools/sandbox.py pc       설치해서 켜 둔 채로 둠 (참여·방화벽 확인은 직접)
    --setup <경로>   설치 파일 (기본 dist/dogani-setup.exe, 없으면 Sandbox 안에서 최신 Release 를 받음)
    --show          자동 시험에서도 Sandbox 창을 최소화하지 않음
    --keep          자동 시험이 끝나도 Sandbox 를 닫지 않음 (기본은 끝나면 닫음, 시간 초과면 열어 둠)

- Sandbox 는 '기능 켜기/끄기' 에서 Windows Sandbox 를 켜야 함. 한 번에 하나만 뜸, 닫으면 안의 것은 다 지워짐
- 망은 이 PC 를 거쳐 나감 (인터넷·LAN 됨). 사내 프록시를 직접 지정해야 하는 망이면 Sandbox 안에서도 지정해야 함
- Sandbox 는 새 윈도우라 스마트 앱 컨트롤이 켜져 있어 서명 없는 설치 파일을 막음 → 안에서 끄고 진행 (결과 첫 줄에 남김)
- pc: Sandbox 방화벽을 끔 (확인창에 답할 사람이 없으면 차단 규칙이 생겨 허용 규칙보다 앞섬). 이 PC 는 Sandbox 에서 기본 게이트웨이 주소
- 작업 폴더 %TEMP%\\dogani-sandbox 만 Sandbox 와 나눔 (저장소·실제 설정은 안 보임). 결과는 그 안 result\\
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WORK = os.path.join(tempfile.gettempdir(), "dogani-sandbox")
INSIDE = r"C:\Users\WDAGUtilityAccount\Desktop\dogani"
SANDBOX = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsSandbox.exe")
WAIT_MIN = 15


def wsb(mode):
    # LogonCommand 는 창 없이 돌 수 있어 start 로 PowerShell 창을 따로 띄움 (진행을 Sandbox 안에서도 보게)
    cmd = (f'cmd.exe /c start "dogani" powershell.exe -NoProfile -ExecutionPolicy Bypass -NoExit '
           f'-File "{INSIDE}\\run.ps1" -Mode {mode}')
    return f"""<Configuration>
  <MappedFolders>
    <MappedFolder>
      <HostFolder>{WORK}</HostFolder>
      <SandboxFolder>{INSIDE}</SandboxFolder>
      <ReadOnly>false</ReadOnly>
    </MappedFolder>
  </MappedFolders>
  <LogonCommand>
    <Command>{cmd}</Command>
  </LogonCommand>
</Configuration>
"""


def running():
    """Sandbox 는 한 번에 하나만 뜸: 이미 떠 있으면 작업 폴더가 잠겨 지우지도 못하므로 먼저 알림"""
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, errors="replace").stdout
    return "WindowsSandboxRemoteSession" in out or "WindowsSandboxClient" in out


def prepare(mode, setup):
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    if setup:
        shutil.copy2(setup, os.path.join(WORK, "dogani-setup.exe"))
    # Sandbox 의 Windows PowerShell 5.1 은 BOM 없는 UTF-8 을 ANSI 로 읽어 한글이 깨짐 → BOM 붙여 복사
    with open(os.path.join(ROOT, "tools", "sandbox_run.ps1"), encoding="utf-8") as f:
        script = f.read()
    with open(os.path.join(WORK, "run.ps1"), "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(script)
    path = os.path.join(WORK, "dogani.wsb")
    with open(path, "w", encoding="utf-8") as f:
        f.write(wsb(mode))
    return path


def keep_minimized(stop, settle=180):
    """시험이 도는 동안 Sandbox 창을 계속 내려 둠: 사용자의 작업 화면을 가리지 않게.
    처음 뜨는 창(시작 화면)과 접속 뒤 뜨는 세션 창이 따로라, 처음에 한 번만 내리면 세션 창이 위로 올라옴 →
    stop 이 설 때까지 1초마다 살핌. 처음 settle 초(뜨고 접속하는 동안)는 다시 올라온 창도 내리고,
    그 뒤로는 처음 보는 창만 내림 (사용자가 일부러 연 창은 그대로 둠).
    포커스를 뺏지 않게 SW_SHOWMINNOACTIVE. 창 제목이 윈도우 언어마다 달라("Windows Sandbox"·"Windows 샌드박스") 낱말로 찾음."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found, seen = [], set()

    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if "Sandbox" in buf.value or "샌드박스" in buf.value:
                found.append(hwnd)
        return True

    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each)
    start = time.time()
    while not stop.is_set():
        found.clear()
        user32.EnumWindows(proc, 0)
        for hwnd in found:
            if hwnd not in seen or time.time() - start < settle:
                user32.ShowWindow(hwnd, 7)   # SW_SHOWMINNOACTIVE
                seen.add(hwnd)
        stop.wait(1)


def close():
    """끝난 Sandbox 를 닫음: 결과는 작업 폴더에 남았고 창이 남아 있으면 다음 시험이 '이미 떠 있음' 으로 멈춤.
    시작 전에 running() 으로 다른 Sandbox 가 없음을 확인했으므로 떠 있는 것은 이번 시험 것뿐.
    wsb CLI(Windows 11 24H2~)로 닫고, 없거나 실패하면 프로세스를 끝냄. 안의 것은 어차피 닫으면 지워짐."""
    import json
    try:
        out = subprocess.run(["wsb", "list", "--raw"], capture_output=True, text=True, timeout=30).stdout
        for env in json.loads(out).get("WindowsSandboxEnvironments", []):
            sid = env.get("Id") or env.get("id") if isinstance(env, dict) else env
            if sid:
                subprocess.run(["wsb", "stop", "--id", str(sid)], capture_output=True, timeout=60)
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        pass
    for _ in range(15):
        if not running():
            return True
        time.sleep(1)
    for exe in ("WindowsSandboxRemoteSession.exe", "WindowsSandboxClient.exe"):
        subprocess.run(["taskkill", "/f", "/im", exe], capture_output=True)
    time.sleep(2)
    return not running()


def wait_result():
    """끝나면 True/False, 시간 안에 안 끝나면 None (Sandbox 를 열어 둔 채 사용자가 보게)"""
    done, log = os.path.join(WORK, "result", "DONE"), os.path.join(WORK, "result", "result.txt")
    shown, end = 0, time.time() + WAIT_MIN * 60
    while time.time() < end:
        if os.path.exists(log):
            with open(log, encoding="utf-8-sig", errors="replace") as f:
                lines = f.read().splitlines()
            for line in lines[shown:]:
                print(line, flush=True)
            shown = len(lines)
        if os.path.exists(done):
            with open(done, encoding="ascii", errors="replace") as f:
                return f.read().strip() == "ok"
        time.sleep(2)
    print(f"{WAIT_MIN}분 안에 끝나지 않았습니다. Sandbox 창을 확인해 주세요.")
    return None


def main():
    p = argparse.ArgumentParser(description="Windows Sandbox 로 dogani 설치·참여 시험")
    p.add_argument("mode", nargs="?", default="install", choices=["install", "pc"])
    p.add_argument("--setup", default=os.path.join(ROOT, "dist", "dogani-setup.exe"), help="설치 파일 경로")
    p.add_argument("--show", action="store_true", help="자동 시험에서도 Sandbox 창을 최소화하지 않음")
    p.add_argument("--keep", action="store_true", help="자동 시험이 끝나도 Sandbox 를 닫지 않음")
    a = p.parse_args()
    if not os.path.exists(SANDBOX):
        sys.exit("Windows Sandbox 가 없습니다. 'Windows 기능 켜기/끄기' 에서 켜 주세요.")
    if running():
        sys.exit("Windows Sandbox 가 이미 떠 있습니다. 닫은 뒤 다시 실행해 주세요.")
    setup = a.setup if os.path.exists(a.setup) else None
    print(f"설치 파일: {setup or '없음 → Sandbox 안에서 최신 Release 를 받음'}")
    path = prepare(a.mode, setup)
    subprocess.Popen([SANDBOX, path])
    print(f"Sandbox 를 띄웠습니다. 작업 폴더: {WORK}")
    if a.mode == "pc":
        print("Sandbox 창의 PowerShell 에 이 Sandbox 주소가 나옵니다.")
        return
    stop = threading.Event()
    if not a.show:
        threading.Thread(target=keep_minimized, args=(stop,), daemon=True).start()
        print("Sandbox 창은 최소화해 둡니다. 결과는 여기에 나옵니다.")
    ok = wait_result()
    stop.set()
    if ok is not None and not a.keep:
        print("Sandbox 를 닫았습니다." if close() else "Sandbox 를 닫지 못했습니다. 직접 닫아 주세요.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
