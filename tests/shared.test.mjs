// Python↔JS 공용 정답(fixtures/shared.json) 시험. app.js·calendar.js 에서 원본 코드를 잘라 써서 복사본이 낡을 일이 없음.
// 같은 정답 파일을 test_parse.py 가 Python 쪽에서 읽음. 실행: node --test tests/
import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
// 경계를 "\n" 으로 찾으므로 줄바꿈을 LF 로 맞춤 (Windows 에서 git 이 CRLF 로 꺼내면 못 찾음)
const read = (...p) => readFileSync(join(here, ...p), "utf8").replace(/\r\n/g, "\n");
const app = read("..", "app", "ui", "app.js");
const cal = read("..", "app", "ui", "calendar.js");
const shared = JSON.parse(read("fixtures", "shared.json"));

/** src 에서 from 부터 to 직전까지 (못 찾으면 시험을 고치라고 알림) */
function cut(src, from, to, what) {
  const a = src.indexOf(from), b = src.indexOf(to, a + 1);
  assert.ok(a > 0 && b > a, `${what} 를 찾지 못함 (코드 위치·모양이 바뀌었으면 이 시험을 고칠 것)`);
  return src.slice(a, b);
}
/** 한 줄짜리 선언 `const NAME = ...;` */
const line = (src, start) => cut(src, start, "\n", start);

// @이름 규칙(cleanName·nameKey·uniqNames)은 calendar.js 에 있고 app.js 는 CAL 에서 꺼내 씀
const names = cut(cal, "const cleanName = ", "  /**\n   * 근태", "cleanName·nameKey");
const sched = new Function(
  names + "\n" +
  cut(app, "const LIST_RE = ", "// ---- 할일(노트 체크박스 줄) 날짜", "schedLine·evToObj") + "\n" +
  line(app, "const TASK_BOX_RE = ") + "\n" + line(app, "const TASK_DATE_RE = ") + "\n" +
  "return { schedLine, evToObj, LIST_RE, WHO_RE, TASK_BOX_RE, TASK_DATE_RE };")();
const offKind = new Function(names + cut(cal, "function offKind(", "/**", "offKind") + "\nreturn offKind;")();
const nameFns = new Function(names + "\nreturn { cleanName, nameKey, uniqNames, LABEL_RE, jamo };")();
// 태그 이름 일괄 변경: 원본 정규식 줄을 그대로 실행
const tagRe = new Function("old",
  line(app, "const reEsc = ") + "\n" + line(app, "const re = new RegExp(`(^|") + "\nreturn re;");
const renameTag = (text, old, name) => text.replace(tagRe(old), `$1#${name}`);

for (const c of shared.sched) {
  test(`일정 줄 왕복: ${c.line}`, () => {
    const ev = { ...c.ev, ...(c.js || {}) };
    assert.equal(offKind(ev, c.me), c.off || "");
    ev.off = offKind(ev, c.me);
    assert.equal(sched.schedLine(sched.evToObj(ev)), c.line);
  });
}

test("@이름 비교 규칙 (Python name_key 와 같음)", () => {
  for (const c of shared.names) {
    assert.equal(nameFns.nameKey(c.in), c.key, c.in);
    assert.equal(nameFns.cleanName(c.in), c.clean, c.in);
  }
  assert.deepEqual(nameFns.uniqNames(["Kim", "kim", " 전 산", "전산", "", null, "박"]), ["Kim", "전산", "박"]);
});

test("노트 #태그·@이름 (Python LABEL_RE 와 같음)", () => {
  for (const c of shared.labels) assert.deepEqual([...c.line.matchAll(nameFns.LABEL_RE)].map((m) => m[2]), c.labels, c.line);
});

test("자동완성 한글 자모: 조합 중 글자도 이름 앞부분으로 맞음", () => {
  const { jamo } = nameFns, name = jamo("홍길동");
  for (const q of ["ㅎ", "호", "홍", "홍ㄱ", "홍기", "홍길ㄷ", "홍길도"]) assert.ok(name.startsWith(jamo(q)), q);
  assert.ok(!name.startsWith(jamo("하")));
  for (const q of ["달", "닭", "닭고"]) assert.ok(jamo("닭과").startsWith(jamo(q)), q);   // 겹받침·겹모음도 나눔 (조합 중 "달"→"닭", "닭고"→"닭과")
  assert.equal(jamo("Kim_2"), "Kim_2");
});

test("근태: 띄어 쓴 이름·대소문자 달라도 내 쉬는 날", () => {
  assert.equal(offKind({ holiday: true, members: ["Kim"] }, "kim"), "rest");
  assert.equal(offKind({ holiday: true, members: ["x"], reach: ["전 산"] }, "전산"), "rest");
  assert.equal(offKind({ holiday: true, members: ["ALL"] }, "남"), "rest");
  assert.equal(offKind({ holiday: true, members: ["박"] }, "남"), "leave");
});

test("정규식 (할일 체크 칸·목록 기호·작성자 꼬리표·할일 날짜)", () => {
  for (const c of shared.lines) {
    const t = c.text;
    const m = t.match(sched.TASK_BOX_RE);
    assert.equal(m ? m[2] : null, c.task, t);
    assert.equal((t.match(sched.LIST_RE) || [""])[0], c.list, t);
    assert.equal(sched.WHO_RE.test(t), c.who, t);
    if (c.dates) {
      const d = {};
      for (const x of t.matchAll(sched.TASK_DATE_RE)) d[x[1]] = x[2];
      assert.deepEqual(d, c.dates, t);
    }
  }
});

// 노트 할일 수 (진행 막대): Python count_tasks 와 같은 정답
const countTasks = new Function(cut(app, "function countTasks(lines) {", "\n  /** 제목은 파일명이 아니라", "countTasks") + "\nreturn countTasks;")();
test("할일 수 ([>] 나중 할일은 안 셈)", () => {
  for (const c of shared.counts) assert.deepEqual(countTasks(c.text.split("\n")), c.count, c.text);
});

// 달력 할일 체크 (편집기 toggleTaskAt 와 같은 규칙): 나중 할일은 `[X]` 로 끝내고 해제하면 다시 `[>]`
const toggleTaskLine = new Function("CAL", cut(app, "const TASK_BOX_RE = ", "  /** 줄의 날짜를 s~e 로 바꿈", "toggleTaskLine") + "\nreturn toggleTaskLine;")({ iso: () => "2026-12-03" });
test("할일 체크·해제 (나중 할일은 해제하면 [>] 로)", () => {
  assert.equal(toggleTaskLine("- [ ] 가"), "- [x] 가");
  assert.equal(toggleTaskLine("- [x] 가"), "- [ ] 가");
  assert.equal(toggleTaskLine("- [>] 가"), "- [X] 가");
  assert.equal(toggleTaskLine("- [X] 가"), "- [>] 가");
  assert.equal(toggleTaskLine("- [>] 가 📅 2026-12-05"), "- [X] 가 📅 2026-12-05 ✅ 2026-12-03");
  assert.equal(toggleTaskLine("- [X] 가 📅 2026-12-05 ✅ 2026-12-03"), "- [>] 가 📅 2026-12-05");
});

test("태그 이름 일괄 변경", () => {
  const src = "# 팀 일정\n261120, 점검, #전산 #외근\n261121, 교육, #전산팀\n261122,가,#전산,장소\n- [ ] 할일 #전산\n261123，나，#전산\n";
  const out = renameTag(src, "전산", "IT");
  assert.match(out, /#IT #외근/);
  assert.match(out, /#전산팀/);          // 앞부분만 같은 태그는 그대로
  assert.match(out, /,#IT,장소/);
  assert.match(out, /할일 #IT/);
  assert.match(out, /，#IT\n/);          // 전각 쉼표
  assert.match(out, /^# 팀 일정$/m);     // 제목 줄은 그대로
  assert.equal(renameTag("261120, a, #c++ #c", "c++", "cpp"), "261120, a, #cpp #c");   // 정규식 기호가 든 태그
});
