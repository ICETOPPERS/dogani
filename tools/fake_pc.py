"""이 PC 에서 '다른 PC' 하나를 소스로 띄움: 설정 폴더·포트·실행 확인 이름을 따로 둬서 쓰는 dogani 와 같이 뜸.

두 PC 확인(참여·보기만·그룹·동기화)을 PC 한 대로 할 때 씀. 창 두 개로 A·B 를 띄워 서로 초대·참여:
    "/c/Program Files/Python313/python.exe" tools/fake_pc.py A --port 8766
    "/c/Program Files/Python313/python.exe" tools/fake_pc.py B --port 8767
- 설정·노트는 %TEMP%\\dogani-pc-<이름>\\ 에만 (실제 %APPDATA%\\dogani·노트는 안 건드림). --fresh 면 지우고 새로
- 참여할 주소는 127.0.0.1:<상대 포트> 또는 LAN 주소:<상대 포트>. 주인 비밀값은 자기 포트로만 가므로 상대에겐 팀원으로 붙음
- 자동 실행은 막아 둠 (켜면 실제 exe 의 자동 실행 항목을 이 소스로 덮어씀)
- 같은 PC 라 방화벽·VPN·다른 IP 는 확인되지 않음 → Sandbox (tools/sandbox) 로
"""
import argparse
import os
import shutil
import sys
import tempfile

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")


def main():
    p = argparse.ArgumentParser(description="이 PC 에서 다른 PC 하나를 흉내 내 dogani 를 띄움")
    p.add_argument("name", help="흉내 낼 PC 이름 (설정 폴더·내 이름·실행 확인 이름에 씀)")
    p.add_argument("--port", type=int, default=8766, help="이 PC 의 서버 포트 (쓰는 dogani 의 8765 와 달라야 함)")
    p.add_argument("--fresh", action="store_true", help="이 PC 의 설정·노트를 지우고 새로 시작")
    a = p.parse_args()
    if a.port == 8765:
        sys.exit("8765 는 쓰는 dogani 의 포트입니다. 다른 포트를 지정해 주세요.")

    home = os.path.join(tempfile.gettempdir(), f"dogani-pc-{a.name}")
    if a.fresh:
        shutil.rmtree(home, ignore_errors=True)
    notes = os.path.join(home, "space")
    os.makedirs(notes, exist_ok=True)
    os.environ["DOGANI_HOME"] = home   # dogani import 전에: CONFIG_DIR 이 import 때 정해짐
    sys.path.insert(0, APP)
    os.chdir(APP)

    import dogani
    first = dogani.single_instance
    dogani.single_instance = lambda name="DoganiMutex": first(f"{name}-pc-{a.name}")
    dogani.set_autostart = lambda enable: None
    print(f"{a.name}: 설정 {home}, 포트 {a.port}")
    sys.argv = [sys.argv[0], "--port", str(a.port), "--name", a.name, "--dir", notes]
    dogani.main()


if __name__ == "__main__":
    main()
