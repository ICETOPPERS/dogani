"""tools/release.py 의 글 다루기 시험 (git·gh 는 안 부름).
태그 메시지가 CHANGELOG 와 한 글자라도 어긋나면 check 가 늘 문제로 잡으므로, 만드는 규칙을 고정해 둔다.
"""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))

import release  # noqa: E402

LOG = """# CHANGELOG

## 다음 버전 (미배포)
- 아직 안 나간 것

## v26.12.02.01 (2026-12-02)
- 나중 할일 `- [>]`, 작은 설명 줄 `-# ` 추가
- 트레이 `모니터로 불러오기` 추가

## 깨진 머리줄
- 짝지을 수 없음

## v26.11.23.01 (2026-11-23)
- 하나뿐
"""


class ChangelogTest(unittest.TestCase):
    def test_parse_skips_unreleased_and_broken(self):
        got = [(v, d, len(items)) for v, d, items in release.parse_changelog(LOG)]
        self.assertEqual(got, [("v26.12.02.01", "2026-12-02", 2), ("v26.11.23.01", "2026-11-23", 1)])

    def test_tag_message_plain(self):
        # '- ' 와 백틱만 빼고 글자 그대로 (백틱 안의 '- ' 는 남음)
        self.assertEqual(release.tag_message(LOG, "v26.12.02.01"),
                         "v26.12.02.01 (2026-12-02)\n\n"
                         "나중 할일 - [>], 작은 설명 줄 -#  추가\n"
                         "트레이 모니터로 불러오기 추가\n")
        self.assertIsNone(release.tag_message(LOG, "v26.01.01.01"))

    def test_same_message_ignores_trailing_space(self):
        msg = release.tag_message(LOG, "v26.11.23.01")
        self.assertTrue(release.same_message(msg + "\n\n", msg.replace("하나뿐", "하나뿐  ")))
        self.assertFalse(release.same_message(msg, msg.replace("하나뿐", "둘")))
        self.assertFalse(release.same_message(None, msg))


class VersionTest(unittest.TestCase):
    DAY = datetime.date(2026, 12, 3)

    def test_next_version(self):
        self.assertEqual(release.next_version([], self.DAY), "v26.12.03.01")
        self.assertEqual(release.next_version(["v26.12.02.01"], self.DAY), "v26.12.03.01")
        self.assertEqual(release.next_version(["v26.12.03.01", "v26.12.03.09", "옛것"], self.DAY), "v26.12.03.10")

    def test_next_version_refuses_when_future_tag(self):
        # 업데이트는 이름 최댓값 하나만 받으므로 더 작은 이름은 동료 PC 에 안 감
        self.assertIsNone(release.next_version(["v26.12.04.01"], self.DAY))

    def test_compare_tags(self):
        self.assertEqual(release.compare_tags(["v1", "v2"], ["v2", "v3"]), (["v1"], ["v3"]))
        self.assertEqual(release.compare_tags(["v1"], ["v1"]), ([], []))


if __name__ == "__main__":
    unittest.main()
