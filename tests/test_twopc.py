"""두 PC 흉내 시험: PC A(호스트)·PC B(참여) 가 각자 ShareServer 를 띄우고, B 는 앱이 실제로 쓰는
dogani.http_json·host_proof·find_host 로 A 에 붙는다 (test_sync 는 서버만, 여기는 참여하는 PC 쪽 코드까지).

CHECKSHEET "직접 확인 필요" 의 두 PC 항목 가운데 네트워크·화면 없이 되는 것을 옮겨 옴.
실제 망(방화벽·VPN·다른 IP)은 Sandbox 시험(tools/sandbox) 으로 따로 본다.
실행 (저장소 루트에서):  "C:\\Program Files\\Python313\\python.exe" -m unittest discover -s tests -v
"""
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_HOME = tempfile.mkdtemp(prefix="dogani-home-")
os.environ.setdefault("DOGANI_HOME", _HOME)   # import 때 정해지는 경로가 실제 설정을 가리키지 않게
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(HERE, "..", "app"))

import dogani  # noqa: E402
import team  # noqa: E402
from server import CLIENT_KEY, KEY_HEADER, TOKEN_HEADER, ShareServer  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Pc:
    """PC 한 대: 자기 스페이스(TeamHost) + 자기 ShareServer"""

    def __init__(self, tmp, name):
        root, keys = os.path.join(tmp, name, "space"), os.path.join(tmp, name, "keys")
        os.makedirs(root)
        os.makedirs(keys)
        self.host = team.TeamHost(root, keys, name)
        self.share = ShareServer(free_port(), name)
        self.share.add_space(self.host)
        self.share.start()
        self.addr = f"127.0.0.1:{self.share.port}"
        self.sid = self.host.space_id


class TwoPcTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dogani-test-")
        self.a, self.b = Pc(self.tmp, "A"), Pc(self.tmp, "B")
        self.a.host.set_default_perm("write")
        st, res = self.join_a("동료")
        self.assertEqual(st, 200, res)
        self.token, self.mid = res["token"], res["id"]

    def tearDown(self):
        for pc in (self.a, self.b):
            pc.share.stop()
        time.sleep(0.05)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------ 도우미
    def join_a(self, name, instance=None):
        """B 의 참여 창이 보내는 것과 같은 요청 (dogani.join_space)"""
        body = {"code": self.a.host.create_invite(), "name": name,
                "instance": self.b.share.instance_id if instance is None else instance}
        return dogani.http_json(self.a.addr, "/api/join", body)

    def b_call(self, path, body=None, token=None):
        return dogani.http_json(self.a.addr, f"/api/s/{self.a.sid}{path}", body,
                                token=self.token if token is None else token, name="동료")

    def b_write(self, line):
        d = self.b_call("/sched-doc")[1]
        return self.b_call("/sched-doc", {"content": d["content"] + line, "base_mtime": d["mtime"]})[0]

    def listen(self, event="schedule"):
        """B 화면의 알림 연결 → 그 이벤트가 오면 set 되는 Event"""
        req = urllib.request.Request(f"http://{self.a.addr}/api/s/{self.a.sid}/events",
                                     headers={KEY_HEADER: CLIENT_KEY, TOKEN_HEADER: self.token})
        got, ready = threading.Event(), threading.Event()

        def run():
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    ready.set()
                    for line in r:
                        if line.strip() == f"event: {event}".encode():
                            got.set()
                            return
            except OSError:
                ready.set()

        threading.Thread(target=run, daemon=True).start()
        ready.wait(3)
        time.sleep(0.2)   # 서버가 연결을 hub 에 올릴 틈
        return got

    # ------------------------------------------------------------ 참여
    def test_join_answer(self):
        """참여 응답에 B 가 저장하는 값이 다 있고, 그 토큰으로 /me 가 됨 (트레이 팀원 목록)"""
        st, res = self.join_a("다른동료")
        self.assertEqual(st, 200, res)
        for k in ("token", "id", "space", "pub", "team", "pc"):
            self.assertTrue(res.get(k), k)
        self.assertEqual((res["space"], res["pub"]), (self.a.sid, self.a.host.pub))
        st, me = dogani.http_json(self.a.addr, f"/api/s/{self.a.sid}/me", token=res["token"])
        self.assertEqual(st, 200)
        self.assertEqual(me["me"]["name"], "다른동료")
        self.assertIn("동료", [m["name"] for m in me["members"]])

    def test_join_own_space(self):
        """A 가 자기 LAN 주소로 자기 초대장을 쓰면 거부되고 초대장은 남음"""
        code = self.a.host.create_invite()
        st, res = dogani.http_json(self.a.addr, "/api/join",
                                   {"code": code, "name": "나", "instance": self.a.share.instance_id})
        self.assertEqual((st, res.get("error")), (400, "own_space"))
        self.assertTrue(self.a.host.has_invite(code))

    def test_not_member(self):
        """토큰 없음·남의 스페이스 토큰·내보낸 팀원 → 401, 앱이 띄우는 문구도 확인"""
        self.assertEqual(self.b_call("/sched-doc", token="")[0], 401)
        st, res = self.join_b_space()
        self.assertEqual(st, 200, res)
        self.assertEqual(self.b_call("/sched-doc", token=res["token"])[0], 401)   # B 스페이스 토큰을 A 에
        self.a.host.kick(self.mid)
        self.assertEqual(self.b_call("/me")[0], 401)
        ok, msg = dogani.doganiApp.team_request_result(self.a.addr, 0, {})
        self.assertFalse(ok)
        self.assertIn("연결하지 못했습니다", msg)

    def join_b_space(self):
        code = self.b.host.create_invite()
        return dogani.http_json(self.b.addr, "/api/join",
                                {"code": code, "name": "A사람", "instance": self.a.share.instance_id})

    # ------------------------------------------------------------ 권한·그룹이 B 에 바로 반영
    def test_view_only_pushed(self):
        """A 가 보기만으로 바꾸면 B 화면에 알림이 가고, 다음 저장은 막힘"""
        self.assertEqual(self.b_write("261201, 전\n"), 200)
        got = self.listen()
        self.a.host.set_perm(self.mid, "read")
        self.assertTrue(got.wait(3), "권한 변경 알림을 받지 못함")
        self.assertFalse(self.b_call("/schedule")[1]["writable"])
        self.assertEqual(self.b_write("261201, 후\n"), 403)

    def test_group_pushed(self):
        """그룹 만들기·넣기·이름 바꾸기·삭제마다 B 에 알림, @그룹 쉬는 날은 그 그룹원에게만 펼쳐짐"""
        for step in ("create", "add", "rename", "delete"):
            got = self.listen()
            if step == "create":
                gid = self.a.host.create_group("전산", "write")
            elif step == "add":
                self.a.host.set_member_group(self.mid, gid, True)
                self.assertEqual(self.b_write("==261202==, 교육, @전산\n"), 200)
            elif step == "rename":
                ev = self.deco("교육")
                self.assertEqual((ev["members"], ev["reach"]), (["전산"], ["동료"]))
                self.a.host.rename_group(gid, "IT")
            else:
                self.assertEqual(self.deco("교육")["members"], ["IT"])
                self.a.host.delete_group(gid)
            self.assertTrue(got.wait(3), f"{step} 알림을 받지 못함")

    def deco(self, title):
        sch = self.b_call("/schedule")[1]
        return next(e for e in sch["decos"] + sch["events"] if e["title"] == title)

    def test_member_rename(self):
        """@팀원 은 저장 때 ~id 가 붙고, 그 팀원이 이름을 바꾸면(B 의 sync_name) 달력에 새 이름"""
        self.assertEqual(self.b_write("261203, 회의, @동료\n"), 200)
        st, d = dogani.http_json(self.a.addr, f"/api/s/{self.a.sid}/sched-doc", token=self.token)
        self.assertIn("@동료~" + self.mid, d["content"])
        self.assertEqual(self.b_call("/profile", {"name": "새이름"}), (200, {"name": "새이름"}))
        self.assertEqual(self.deco("회의")["members"], ["새이름"])

    # ------------------------------------------------------------ 호스트 IP 바뀜
    def test_host_proof(self):
        """서명 확인: A 의 공개키로만 A 임이 확인됨 (B 가 A 인 척 못 함)"""
        self.assertTrue(dogani.host_proof(self.a.addr, self.a.host.pub, self.a.sid)[0])
        self.assertFalse(dogani.host_proof(self.a.addr, self.b.host.pub, self.a.sid)[0])
        self.assertFalse(dogani.host_proof(self.b.addr, self.a.host.pub, self.b.sid)[0])
        self.assertFalse(dogani.host_proof(self.a.addr, "", self.a.sid)[0])

    def test_find_host(self):
        """예전 주소가 죽으면 PC 이름으로 새 IP 를 찾되, 서명이 맞는 A 일 때만"""
        port = self.a.share.port
        old = f"192.0.2.1:{port}"   # 쓰지 않는 문서용 주소 = 예전 IP
        self.assertEqual(dogani.find_host("localhost", old, self.a.host.pub, self.a.sid), f"127.0.0.1:{port}")
        self.assertIsNone(dogani.find_host("localhost", old, self.b.host.pub, self.a.sid))   # 공개키가 다름
        self.assertIsNone(dogani.find_host("localhost", f"192.0.2.1:{self.b.share.port}",
                                           self.a.host.pub, self.a.sid))   # 그 포트엔 B 가 있음
        self.assertIsNone(dogani.find_host("localhost", self.a.addr, self.a.host.pub, self.a.sid))   # 같은 주소는 건너뜀


if __name__ == "__main__":
    unittest.main()
