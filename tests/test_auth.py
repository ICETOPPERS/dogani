"""팀 인증 시험 (서버 없이 TeamHost·JoinGate 를 직접): 초대장 만료·다시 초대·토큰·참여 시도 잠금·호스트 확인 서명 제한"""
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

import team  # noqa: E402
from server import JoinGate  # noqa: E402
from team import TeamError, TeamHost  # noqa: E402


class HostCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dogani-test-")
        root, keys = os.path.join(self.tmp, "space"), os.path.join(self.tmp, "keys")
        os.makedirs(root)
        os.makedirs(keys)
        self.host = TeamHost(root, keys, "주인")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def join(self, code, name="동료"):
        return self.host.join("192.0.2.1", code, name)

    def error(self, fn, *args):
        with self.assertRaises(TeamError) as cm:
            fn(*args)
        return cm.exception.code, cm.exception.status


class InviteTest(HostCase):
    def test_code_shape_and_input(self):
        """XXXX-XXXX-XXXX 로 보여 주고, 소문자·띄어쓰기로 넣어도 받음. 한 번 쓰면 폐기"""
        code = self.host.create_invite()
        self.assertRegex(code, r"^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
        res = self.join(" " + code.lower().replace("-", " ") + " ")
        self.assertEqual(self.host.member(res["token"]), res["id"])
        self.assertFalse(self.host.has_invite(code))
        self.assertEqual(self.error(self.join, code, "또"), ("bad_code", 401))

    def test_expired(self):
        code = self.host.create_invite()
        self.host.data["invites"][team.normalize_invite(code)]["exp"] = int(time.time()) - 1
        self.assertEqual(self.error(self.join, code), ("bad_code", 401))
        self.assertEqual(self.host.invites(), [])   # 만료된 것은 목록에서도 정리
        self.assertEqual(self.error(self.join, "SHORT"), ("bad_code", 401))

    def test_name_rules(self):
        """빈 이름·그룹 이름·all 은 거절하고 초대장은 남김. 팀원과 같은 이름(대소문자·띄어쓰기 무시)은 받음"""
        self.join(self.host.create_invite(), "Kim Lee")
        code = self.host.create_invite()
        self.assertEqual(self.error(self.join, code, "   "), ("bad_name", 400))
        self.host.create_group("전산")
        self.assertEqual(self.error(self.join, code, "전산"), ("name_taken", 409))
        self.assertEqual(self.error(self.join, code, "ALL"), ("name_taken", 409))
        self.assertTrue(self.host.has_invite(code))
        self.assertEqual(self.join(code, "  새   사람  ")["name"], "새 사람")
        self.assertEqual(self.join(self.host.create_invite(), "kimlee")["name"], "kimlee")
        self.assertEqual(self.join(self.host.create_invite(), "주인")["name"], "주인")

    def test_reinvite_min_iat(self):
        """다시 초대로 새 PC 가 참여하면 예전 PC 토큰(같은 초에 만든 것 포함)은 무효, 이름은 그대로"""
        old = self.join(self.host.create_invite(), "동료")
        same_sec = team.make_token(self.host.data["sign_key"], old["id"])
        code = self.host.create_invite(old["id"])
        self.assertEqual(self.host.invites()[0]["label"], "동료 다시 초대")
        new = self.join(code, "다른 이름")
        self.assertEqual((new["id"], new["name"]), (old["id"], "동료"))
        self.assertIsNone(self.host.member(old["token"]))
        self.assertIsNone(self.host.member(same_sec))
        self.assertEqual(self.host.member(new["token"]), old["id"])

    def test_reinvite_one_alive(self):
        """다시 초대는 한 사람당 한 장, 관리자·없는 팀원은 다시 초대 못 함, 내보내면 그 초대장도 지움"""
        mid = self.join(self.host.create_invite())["id"]
        first = self.host.create_invite(mid)
        second = self.host.create_invite(mid)
        self.assertFalse(self.host.has_invite(first))
        self.assertTrue(self.host.has_invite(second))
        self.assertEqual(self.error(self.host.create_invite, self.host.owner_id), ("not_member", 404))
        self.assertEqual(self.error(self.host.create_invite, "deadbeef"), ("not_member", 404))
        self.host.kick(mid)
        self.assertFalse(self.host.has_invite(second))

    def test_reinvite_after_kick(self):
        """초대장이 남은 채 팀원이 사라졌으면(예전 파일 등) 참여를 거절하고 그 초대장을 지움"""
        mid = self.join(self.host.create_invite())["id"]
        code = self.host.create_invite(mid)
        del self.host.data["members"][mid]
        self.assertEqual(self.error(self.join, code), ("bad_code", 404))
        self.assertFalse(self.host.has_invite(code))


class SameNameTest(HostCase):
    """같은 이름 팀원: 실제 이름은 그대로, 보일 때만 id 앞 4글자를 붙여 구분 (보는 사람 자신은 그냥 이름)"""

    def setUp(self):
        super().setUp()
        self.a, self.b = "a1b21111", "b2c40002"
        self.add(self.a, "홍길동")
        self.add(self.b, "홍 길동")   # name_key 로 같은 이름

    def add(self, mid, name):
        self.host.data["members"][mid] = {"name": name, "admin": False, "min_iat": 0, "last_seen": 0, "joined": ""}

    def labels(self, viewer=None):
        with self.host.lock:
            return self.host._labels(viewer)

    def test_mark(self):
        """같은 이름이면 id 앞 4글자, 누가 봐도 같고 자기만 그냥 이름. 그룹·나간 사람과 상관없이 그대로"""
        owner = self.host.owner_id
        self.assertEqual(self.labels(owner), {owner: "주인", self.a: "홍길동#a1b2", self.b: "홍 길동#b2c4"})
        self.assertEqual(self.labels(self.a), {owner: "주인", self.a: "홍길동", self.b: "홍 길동#b2c4"})
        self.add("0c0c0c0c", "홍길동")
        self.host.set_member_group(self.a, self.host.create_group("전산"), True)
        self.host.kick("0c0c0c0c")
        self.assertEqual((self.labels()[self.a], self.labels()[self.b]), ("홍길동#a1b2", "홍 길동#b2c4"))
        self.assertEqual(self.host.data["members"][self.b]["name"], "홍 길동")   # 실제 이름은 그대로
        self.host.update_profile(self.b, "다른이")   # 이름을 바꾸면 겹침이 풀림
        self.assertEqual(self.labels()[self.a], "홍길동")

    def test_longer_mark(self):
        """앞 4글자가 겹치거나 붙인 이름이 다른 팀원 이름과 같은 꼴이면 한 글자씩 더"""
        self.add("a1b29999", "홍길동")
        self.add("feed0000", "홍길동b2c4")   # '홍 길동#b2c4' 와 같은 꼴
        got = self.labels()
        self.assertEqual((got[self.a], got["a1b29999"], got[self.b]), ("홍길동#a1b21", "홍길동#a1b29", "홍 길동#b2c40"))

    def test_mentions(self):
        """@이름#표시 → 그 사람 ~id, 그냥 @이름 은 쓰는 사람 자신만(남이 쓰면 안 붙임). 겹침이 풀려도 @이름#표시 는 그 사람"""
        import schedule
        stamp = lambda mid, line: schedule.stamp("", line + "\n", mid, self.host.member_ids(mid))
        self.assertIn(f"@홍길동#b2c4~{self.b}", stamp(self.a, "261120, 반차, @홍길동#b2c4"))
        self.assertIn(f"@홍길동~{self.a}", stamp(self.a, "261120, 반차, @홍길동"))
        self.assertIn("@홍길동 ", stamp(self.host.owner_id, "261120, 반차, @홍길동"))
        evs = [{"members": ["홍길동"], "member_ids": [self.b], "by": self.a}]
        ev = self.host.with_authors(evs, self.b)[0]
        self.assertEqual((ev["members"], ev["who"]["by"]), (["홍 길동"], "홍길동#a1b2"))
        self.assertEqual(self.host.mention_names(self.a)[:3], ["주인", "홍길동", "홍 길동#b2c4"])
        self.assertEqual({m["id"]: m["label"] for m in self.host.members()}[self.a], "홍길동#a1b2")
        self.host.update_profile(self.b, "다른이")
        self.assertIn(f"@홍길동#a1b2~{self.a}", stamp(self.host.owner_id, "261120, 반차, @홍길동#a1b2"))

    def test_ambiguous_short_mark(self):
        """같은 이름끼리 앞 4글자가 겹치면 '이름#4글자' 로는 ~id 를 붙이지 않음 (먼저 돈 사람에게 묶이지 않게)"""
        self.add("a1b22222", "홍길동")
        ids = self.host.member_ids(self.host.owner_id)
        self.assertNotIn(team.name_key("홍길동#a1b2"), ids)
        self.assertEqual(ids[team.name_key("홍길동#a1b22")], "a1b22222")

    def test_idless_mention_is_first(self):
        """~id 없는 예전 @이름 은 그 이름의 첫 팀원: 그 사람만 '나'(그냥 이름)로 보고, 다른 같은 이름 팀원은 구분 표시로 봄"""
        evs = [{"members": ["홍길동"]}]
        self.assertEqual(self.host.with_authors(evs, self.a)[0]["members"], ["홍길동"])
        self.assertEqual(self.host.with_authors(evs, self.b)[0]["members"], ["홍길동#a1b2"])

    def test_rename_to_taken(self):
        """참여는 같은 이름을 받지만, 이름 바꾸기로 다른 팀원 이름을 쓰는 것은 거절 (자기 이름 그대로는 됨)"""
        self.assertEqual(self.error(self.host.update_profile, self.b, "주인"), ("name_taken", 409))
        self.add("c0c0c0c0", "다른이")
        self.assertEqual(self.error(self.host.update_profile, "c0c0c0c0", "홍길동"), ("name_taken", 409))
        self.host.update_profile(self.b, "홍길동")   # 이미 같은 이름(name_key)이면 띄어쓰기만 바꾸는 건 됨


class TokenTest(HostCase):
    def test_bad_tokens(self):
        res = self.join(self.host.create_invite())
        tok = res["token"]
        mid, iat, sig = tok.split(".")
        os.makedirs(os.path.join(self.tmp, "space2"))
        other = TeamHost(os.path.join(self.tmp, "space2"), os.path.join(self.tmp, "keys"), "남")
        for bad in (None, "", "a.b", tok + "0", f"{mid}.{iat}.{'0' * 128}", f"{mid}.{int(iat) + 1}.{sig}",
                    f"deadbeef.{iat}.{sig}", f"{mid}.x.{sig}", team.make_token(other.data["sign_key"], mid)):
            self.assertIsNone(self.host.member(bad), bad)
        self.assertEqual(self.host.member(tok), mid)
        self.host.kick(mid)
        self.assertIsNone(self.host.member(tok))


class ProveTest(HostCase):
    def test_hello(self):
        """nonce 서명은 그 팀 공개키로만 맞고, 모양이 틀린 nonce 는 서명하지 않음"""
        nonce = secrets.token_hex(16)
        sig = self.host.prove(nonce)
        self.assertTrue(team.verify_hello(self.host.pub, nonce, sig))
        self.assertFalse(team.verify_hello(self.host.pub, secrets.token_hex(16), sig))
        self.assertFalse(team.verify_hello("", nonce, sig))
        self.assertFalse(team.verify_hello(self.host.pub, nonce, "zz"))
        for bad in ("", None, nonce[:-1], nonce.upper(), "g" * 32):
            self.assertEqual(self.host.prove(bad), "", bad)

    def test_limit(self):
        """PROVE_WINDOW 초에 PROVE_LIMIT 번까지, 지나면 다시 됨"""
        nonce = secrets.token_hex(16)
        for _ in range(team.PROVE_LIMIT):
            self.assertTrue(self.host.prove(nonce))
        self.assertEqual(self.host.prove(nonce), "")
        self.host.proofs = [t - team.PROVE_WINDOW for t in self.host.proofs]
        self.assertTrue(self.host.prove(nonce))


class JoinGateTest(unittest.TestCase):
    def locked(self, g, ip):
        with self.assertRaises(TeamError) as cm:
            g.enter(ip)
        self.assertEqual(cm.exception.status, 429)

    def test_lock_and_reset(self):
        g, ip = JoinGate(), "192.0.2.9"
        for _ in range(team.FAIL_LIMIT):
            g.enter(ip)                                # 들어올 때 셈 (동시 요청도 한도 안)
        self.locked(g, ip)
        g.enter("192.0.2.10")                          # 다른 IP 는 따로 셈
        g.fails[ip][1] = time.time() - team.FAIL_LOCK - 1   # 잠금 시간이 지남
        g.enter(ip)                                    # 한 번은 됨
        self.locked(g, ip)                             # 그 뒤 바로 다시 잠김 (61초 간격 우회 막기)
        g.fails[ip][1] = time.time() - JoinGate.FAIL_WINDOW - 1   # 오래 조용함 → 처음부터 셈
        g.enter(ip)
        self.assertEqual(g.fails[ip][0], 1)
        g.ok(ip)
        self.assertNotIn(ip, g.fails)

    def test_refund(self):
        """이름 겹침처럼 초대장은 맞는 실패는 횟수에 넣지 않음"""
        g, ip = JoinGate(), "192.0.2.9"
        for _ in range(team.FAIL_LIMIT * 2):
            g.enter(ip)
            g.refund(ip)
        g.enter(ip)
        self.assertEqual(g.fails[ip][0], 1)

    def test_concurrent_enter(self):
        """동시에 들어온 요청도 FAIL_LIMIT 개만 통과"""
        g, ip, passed = JoinGate(), "192.0.2.9", []
        def run():
            try:
                g.enter(ip)
                passed.append(1)
            except TeamError:
                pass
        ts = [threading.Thread(target=run) for _ in range(team.FAIL_LIMIT * 4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(passed), team.FAIL_LIMIT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
