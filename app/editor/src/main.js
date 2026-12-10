/*
 * dogani 라이브 프리뷰 편집기 (CodeMirror 6)
 *
 * 라이브 프리뷰:
 *  - 노트 전체가 편집기 하나. 커서/선택이 닿은 서식만 원문 기호(**, ==, [[ ]], # ...)가 보이고 나머지는 렌더링
 *  - 체크박스·글머리표·들여쓰기 가이드·구분선은 위젯, 표는 커서가 밖에 있으면 표로
 *  - 편집기에 포커스가 없으면(읽기 전용 포함) 전부 렌더링된 상태
 *
 * 서식: 도구 막대(app.js → command(이름))·단축키(FORMAT_KEYS)·글자를 고른 채 기호 입력(wrapInput)
 *
 * window.DoganiEditor.create(parent, opts) 로 생성 (app.js 에서 사용). 빌드: app/editor/build.bat
 */
import { EditorState, EditorSelection, StateField, StateEffect, Compartment, Transaction, Prec, Facet } from "@codemirror/state";
import { EditorView, Decoration, ViewPlugin, WidgetType, keymap, drawSelection } from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentMore, indentLess, insertTab } from "@codemirror/commands";
import { autocompletion, startCompletion, acceptCompletion } from "@codemirror/autocomplete";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { syntaxTree, ensureSyntaxTree, indentUnit } from "@codemirror/language";

// ------------------------------------------------------------ 줄 강조 (달력 할일 클릭 → 그 줄을 밝게, 다른 곳 클릭하면 풀림)
const setHl = StateEffect.define();
const hlField = StateField.define({
  create: () => Decoration.none,
  update(v, tr) {
    v = v.map(tr.changes);
    for (const e of tr.effects) if (e.is(setHl)) v = e.value == null ? Decoration.none : Decoration.set([Decoration.line({ class: "cm-task-hl" }).range(e.value)]);
    return v;
  },
  provide: (f) => EditorView.decorations.from(f),
});

// ------------------------------------------------------------ focus (상태에 넣어야 표 위젯 StateField 도 반응)
const setFocus = StateEffect.define();
const focusField = StateField.define({
  create: () => false,
  update: (v, tr) => {
    for (const e of tr.effects) if (e.is(setFocus)) v = e.value;
    return v;
  },
});
const focusSync = EditorView.focusChangeEffect.of((_, focusing) => setFocus.of(focusing));

/** 선택(커서)이 [from, to] 에 닿는지. 포커스가 없으면 항상 false → 전부 렌더링 */
function toucher(state) {
  const focused = state.field(focusField, false);
  const ranges = state.selection.ranges;
  return (from, to) => focused && ranges.some((r) => r.from <= to && r.to >= from);
}

// ------------------------------------------------------------ widgets
class Checkbox extends WidgetType {
  /** later = 나중 할일 `[>]` (점선 네모) */
  constructor(checked, later) { super(); this.checked = checked; this.later = !!later; }
  eq(o) { return o.checked === this.checked && o.later === this.later; }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-task-wrap";
    s.innerHTML = `<span class="task-checkbox${this.checked ? " checked" : ""}${this.later ? " later" : ""}"></span>`;
    return s;
  }
  ignoreEvent() { return false; }
}
class Bullet extends WidgetType {
  eq() { return true; }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-bullet-wrap";
    s.innerHTML = '<span class="lp-bullet"></span>';
    return s;
  }
}
/** 목록 앞 들여쓰기(탭/스페이스) → 단계마다 고정 폭 + 가이드선 */
class Indent extends WidgetType {
  /** cont[k] = k 단계 세로선이 이 줄 아래로 이어짐(뒤에 같은 단계 형제 있음). 마지막 단계는 ╰ 꺾임 */
  constructor(lvl, cont) { super(); this.lvl = lvl; this.cont = cont; }
  eq(o) { return o.lvl === this.lvl && o.cont.join() === this.cont.join(); }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-indent";
    s.style.width = `calc(${this.lvl} * var(--ind))`;
    for (let k = 0; k < this.lvl; k++) {
      const last = k === this.lvl - 1;
      if (this.cont[k]) s.insertAdjacentHTML("beforeend", `<span class="cm-guide${last ? " below" : ""}" style="--k:${k}"></span>`);
      if (last) s.insertAdjacentHTML("beforeend", `<span class="cm-guide cm-elbow" style="--k:${k}"></span>`);
    }
    return s;
  }
}
class Rule extends WidgetType {
  eq() { return true; }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-hr";
    return s;
  }
}
class Label extends WidgetType {
  constructor(text, cls) { super(); this.text = text; this.cls = cls; }
  eq(o) { return o.text === this.text && o.cls === this.cls; }
  toDOM() {
    const s = document.createElement("span");
    s.className = this.cls;
    s.textContent = this.text;
    return s;
  }
}
class Table extends WidgetType {
  constructor(text, html, from) { super(); this.text = text; this.html = html; this.from = from; }
  eq(o) { return o.text === this.text; }
  toDOM(view) {
    const d = document.createElement("div");
    d.className = "cm-table-widget";
    d.innerHTML = this.html(this.text.split("\n"));
    d.addEventListener("mousedown", (e) => {
      if (!view.state.facet(EditorView.editable) || e.target.closest("a")) return;
      e.preventDefault();
      view.dispatch({ selection: { anchor: this.from } });
      view.focus();
    });
    return d;
  }
  ignoreEvent() { return true; }
}

// 나중 할일 `- [>]`: 점선 네모, 할일 수에 안 셈 (server.py count_tasks·app.js countTasks 와 같은 규칙)
const LATER = ">";
const LATER_RE = /^[ \t]+\[>\](?:[ \t]+|$)/;   // 목록 기호 바로 뒤

const SUB_RE = /^([ \t]*)-#[ \t]+/;   // 작은 설명 줄. 들여 써도 됨 (할일 밑 설명)

const hide = Decoration.replace({});
const line = (cls, attrs) => Decoration.line({ class: cls, attributes: attrs });
const mark = (cls, attrs) => Decoration.mark({ class: cls, attributes: attrs });

// ------------------------------------------------------------ frontmatter
function frontmatterEnd(doc) {
  if (doc.lines < 2 || doc.line(1).text !== "---") return -1;
  for (let n = 2; n <= doc.lines; n++) if (doc.line(n).text === "---") return doc.line(n).to;
  return -1;
}

// ------------------------------------------------------------ inline (lezer 가 모르는 확장 문법)
const OBS_INLINE = [
  // %%주석%%: 커서가 닿을 때만 흐리게 보임
  { re: /%%.*?%%/g, run: (d, m, f, t, touched) => d.push((touched(f, t) ? mark("cm-comment") : hide).range(f, t)) },
  // ==하이라이트==
  { re: /==(?=\S)(.+?)==/g, run: (d, m, f, t, touched) => {
    d.push(mark("cm-highlight").range(f, t));
    if (!touched(f, t)) d.push(hide.range(f, f + 2), hide.range(t - 2, t));
  } },
  // [[위키링크|별칭]] / ![[임베드]]
  { re: /(!?)\[\[([^\]|]+?)(?:\|([^\]]+?))?\]\]/g, run: (d, m, f, t, touched) => {
    const embed = !!m[1];
    const cls = embed ? "cm-embed" : "cm-ilink";
    if (touched(f, t)) {
      d.push(mark(cls).range(f, t));
      return;
    }
    const open = f + m[1].length + 2;
    const textFrom = m[3] ? open + m[2].length + 1 : open;
    d.push(hide.range(f, textFrom), mark(cls, { title: m[2] }).range(textFrom, t - 2), hide.range(t - 2, t));
  } },
];

// ------------------------------------------------------------ #태그·@이름 칩
// 앱이 opts.labels = { re, chipOf(토큰), options(기호, 찾는 글자), onClick(토큰, ctrl), picked(토큰) } 로 줌 (app.js noteLabels).
// 고른 칩은 앱이 정함 (달력 사이드바·모아 보기와 한 고르기): 같은 토큰 칩은 모두 고른 모양
// 아는 태그·이름만 칩(한 덩어리): 화살표로 칩 바로 앞·뒤에 오면 칩에 테두리, 한 번 더 누르면 글자로 풀려 안으로 들어감(키보드로 고치기),
// 앞에서 Del = 통째로 지움, 뒤에서 Backspace = 글자로 풀고 목록을 다시 띄움, 클릭 = 고르기(달력 강조, 커서는 안 들어감). 모르는 #태그는 글자 색만, 모르는 @글자는 그냥 글자.
// 치는 중(마지막 입력이 그 끝에서 일어남)에는 글자 그대로 → 한글 조합이 끊기지 않고, 커서가 떠나면 칩이 됨
const labelsFacet = Facet.define({ combine: (v) => v[0] || null });
const TAG_ONLY_RE = /(^|\s)(#[\p{L}\p{N}_\-/]*[\p{L}_\-/][\p{L}\p{N}_\-/]*)/gu;   // 칩 정보가 없는 편집기(일정 파일): #태그 색만
const setLabels = StateEffect.define();   // 칩 정보가 바뀜 (일정을 다시 받음) → 다시 그리기만
const setTyping = StateEffect.define();
/** 마지막으로 글자를 넣거나 지운 커서 자리 (-1 = 그 뒤 커서만 옮김) */
const typingField = StateField.define({
  create: () => -1,
  update(v, tr) {
    for (const e of tr.effects) if (e.is(setTyping)) return e.value;
    if (tr.docChanged) return tr.isUserEvent("input") || tr.isUserEvent("delete") ? tr.state.selection.main.head : -1;
    return tr.selection ? -1 : v;
  },
});
const setPin = StateEffect.define();
/** 이 노트에서 누른 칩 자리들 = 고른 칩을 끌 때 같이 옮길 것 (고른 모양은 토큰 기준 opts.labels.picked). 글자가 바뀌면 따라감 */
const pinField = StateField.define({
  create: () => [],
  update(v, tr) {
    for (const e of tr.effects) if (e.is(setPin)) return e.value;
    return !v.length || !tr.docChanged ? v : v.map((p) => tr.changes.mapPos(p, 1));
  },
});
const setDragPreview = StateEffect.define();
/** 칩을 끄는 동안의 미리 보기 장식 (원래 칩 감추기 + 놓일 자리에 끼운 칩). 문서가 바뀌면 걷음. 칩 그림보다 앞서야 감춰짐 */
const dragPreviewField = StateField.define({
  create: () => Decoration.none,
  update(v, tr) {
    for (const e of tr.effects) if (e.is(setDragPreview)) return e.value;
    return tr.docChanged ? Decoration.none : v;
  },
  provide: (f) => Prec.highest(EditorView.decorations.from(f)),
});
/** 놓일 자리에 끼워 그리는 칩들. parts = 글자(띄어쓰기) 또는 Chip */
class DropChips extends WidgetType {
  constructor(parts) { super(); this.parts = parts; this.key = parts.map((p) => (typeof p === "string" ? p : p.token + (p.on ? "*" : ""))).join("\u0000"); }
  eq(o) { return o.key === this.key; }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-chip-drop";
    for (const p of this.parts) s.append(typeof p === "string" ? p : p.toDOM());
    return s;
  }
}
class Chip extends WidgetType {
  /** c = chipOf 결과 { text, cls, color, icon(svg 글자) }, on = 고른 칩, cur = 커서가 바로 앞·뒤 (한 번 더 화살표 = 안으로) */
  constructor(c, token, on, cur) { super(); this.c = c; this.token = token; this.on = on; this.cur = cur; }
  eq(o) { return o.token === this.token && o.on === this.on && o.cur === this.cur && o.c.text === this.c.text && o.c.cls === this.c.cls && o.c.color === this.c.color; }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-chip " + (this.c.cls || "") + (this.on ? " chip-on" : "") + (this.cur ? " chip-cur" : "");
    s.dataset.label = this.token;
    if (this.c.color) s.style.setProperty("--tc", this.c.color);
    if (this.c.icon) s.insertAdjacentHTML("afterbegin", this.c.icon);
    s.append(this.c.text);
    return s;
  }
  ignoreEvent() { return false; }   // mousedown 을 편집기 처리기(domEventHandlers)로
}
/** 칩으로 그리지 않고 글자로 둘 때: 커서가 안에 있음, 선택이 걸침, 방금 그 끝에서 침 */
function chipEditing(state, f, t) {
  if (!state.field(focusField, false)) return false;
  const typing = state.field(typingField, false);
  return state.selection.ranges.some((r) => (r.empty
    ? (r.head > f && r.head < t) || (r.head === t && typing === t)
    : r.from < t && r.to > f && !(r.from <= f && r.to >= t)));
}
/** 줄 하나의 #태그·@이름 → 칩·글자 색 (skip = 코드·링크 등 건너뛸 범위) */
function buildLabels(state, l, skip, decos, atomic, chips) {
  const lab = state.facet(labelsFacet);
  const re = lab ? lab.re : TAG_ONLY_RE, pins = state.field(pinField, false) || [];
  const sel = state.selection.main, near = state.field(focusField, false) && sel.empty ? sel.head : -1;
  re.lastIndex = 0;
  let m;
  while ((m = re.exec(l.text))) {
    const f = l.from + m.index + m[1].length, t = f + m[2].length;
    if (inRanges(skip, f, t, false)) continue;
    const c = lab && lab.chipOf(m[2]);
    if (c && !chipEditing(state, f, t)) {
      const on = lab.picked ? lab.picked(m[2]) : pins.includes(f);
      decos.push(Decoration.replace({ widget: new Chip(c, m[2], on, near === f || near === t) }).range(f, t));
      atomic.push([f, t]);
      chips.push([f, t]);
    } else if (m[2][0] === "#") {
      decos.push(mark("cm-tag").range(f, t));
    } else if (c) {
      decos.push(mark("cm-mention").range(f, t));
    }
  }
}
/** 칩 바로 앞·뒤에서 칩 쪽 화살표 = 칩을 글자로 풀고 커서를 안으로 (키보드로 고치기. 마우스로는 안 들어감) */
function chipEnter(dir) {
  return (view) => {
    const sel = view.state.selection.main, p = view.plugin(livePreview);
    const c = sel.empty && p && p.chips.find(([f, t]) => (dir > 0 ? f : t) === sel.head);
    if (!c) return false;
    view.dispatch({ selection: { anchor: sel.head + dir }, scrollIntoView: true, userEvent: "select" });
    return true;
  };
}
/** 칩 바로 뒤 Backspace = 지우지 않고 글자로 풀어 목록을 띄움 (다른 이름 고르기·이어서 지우기) */
function chipBackspace(view) {
  const sel = view.state.selection.main, p = view.plugin(livePreview);
  if (!sel.empty || !p || !p.chips.some(([, t]) => t === sel.head)) return false;
  view.dispatch({ effects: setTyping.of(sel.head) });
  startCompletion(view);
  return true;
}
/** 자동완성: `#`·`@` 뒤 글자 (앞이 줄 처음·공백일 때만). 고르면 토큰 + 띄어쓰기 */
function labelSource(ctx) {
  const lab = ctx.state.facet(labelsFacet);
  const m = lab && ctx.matchBefore(/[#@][\p{L}\p{N}_\-/#]*$/u);
  if (!m) return null;
  const line = ctx.state.doc.lineAt(m.from);
  if (m.from > line.from && !/\s/.test(ctx.state.sliceDoc(m.from - 1, m.from))) return null;
  const list = lab.options(m.text[0], m.text.slice(1));
  if (!list.length) return null;
  return {
    from: m.from,
    filter: false,   // 순서·거르기는 앱이 (실제 멤버 → 최근 쓴 것, nameKey 앞부분 → 가운데)
    options: list.map((o) => ({
      label: o.token, displayLabel: o.text, detail: o.detail || undefined,
      apply: (view, _c, from, to) => {
        const sp = view.state.sliceDoc(to, to + 1) === " ";
        const ins = o.token + (sp ? "" : " ");
        view.dispatch({ changes: { from, to, insert: ins }, selection: { anchor: from + ins.length + (sp ? 1 : 0) }, userEvent: "input.complete" });
      },
    })),
  };
}
/** 칩을 끌어 놓을 자리: 마우스가 가리킨 글자 사이 그대로 (낱말 가운데여도. 앞뒤는 dropInsert 가 띄움), 할일 줄 날짜(🛫📅✅)·블록 id 뒤면 그 앞 */
function labelDropPos(doc, pos) {
  const l = doc.lineAt(pos);
  const tail = l.text.search(/\s*(?:\u{1F6EB}|\u{1F4C5}|✅|\^[\w-]+\s*$)/u);
  if (tail >= 0 && pos > l.from + tail) return l.from + tail;
  return pos;
}

const HEADINGS = { ATXHeading1: 1, ATXHeading2: 2, ATXHeading3: 3, ATXHeading4: 4, ATXHeading5: 5, ATXHeading6: 6 };
const INLINE_CLS = { Emphasis: "cm-em", StrongEmphasis: "cm-strong", Strikethrough: "cm-strike", InlineCode: "cm-inline-code" };
const INLINE_MARKS = { Emphasis: "EmphasisMark", StrongEmphasis: "EmphasisMark", Strikethrough: "StrikethroughMark", InlineCode: "CodeMark" };
const CALLOUT = /^\s*>\s*\[!([\w-]+)\][+-]?[ \t]*/;

function build(view) {
  const { state } = view;
  const doc = state.doc;
  const touched = toucher(state);
  const lineTouched = (pos) => { const l = doc.lineAt(pos); return touched(l.from, l.to); };
  const decos = [];
  const atomic = [];
  const chips = [];         // 칩으로 그린 #태그·@이름 범위 (Backspace 로 풀기)
  const skip = [];          // 정규식 인라인을 적용하지 않을 범위 (코드, 표, URL ...)
  const fm = frontmatterEnd(doc);

  if (fm > 0) {
    skip.push([0, fm]);
    for (let p = 0; p <= fm;) { const l = doc.lineAt(p); decos.push(line("cm-fm").range(l.from)); p = l.to + 1; }
  }

  for (const { from, to } of view.visibleRanges) {
    syntaxTree(state).iterate({
      from, to,
      enter(node) {
        const name = node.name;
        if (name === "Document") return;
        if (node.to <= fm) return false;

        if (HEADINGS[name]) {
          const l = doc.lineAt(node.from);
          decos.push(line(`cm-h cm-h${HEADINGS[name]}`).range(l.from));
          if (!touched(l.from, l.to)) {
            const c = node.node.cursor();
            let first = true;
            if (c.firstChild()) do {
              if (c.name !== "HeaderMark") continue;
              // 앞쪽 "## " 은 공백까지, 뒤쪽 닫는 " ##" 은 앞 공백까지
              if (first) decos.push(hide.range(c.from, Math.min(c.to + 1, l.to)));
              else decos.push(hide.range(Math.max(l.from, c.from - 1), c.to));
              first = false;
            } while (c.nextSibling());
          }
          return;
        }
        if (name === "SetextHeading1" || name === "SetextHeading2") {
          const l = doc.lineAt(node.from);
          decos.push(line(`cm-h cm-h${name.endsWith("1") ? 1 : 2}`).range(l.from));
          return;
        }

        if (INLINE_CLS[name]) {
          decos.push(mark(INLINE_CLS[name]).range(node.from, node.to));
          if (name === "InlineCode") skip.push([node.from, node.to]);
          if (!touched(node.from, node.to)) {
            const c = node.node.cursor();
            if (c.firstChild()) do { if (c.name === INLINE_MARKS[name]) decos.push(hide.range(c.from, c.to)); } while (c.nextSibling());
          }
          return;
        }

        if (name === "Link" || name === "Image") {
          const url = node.node.getChild("URL");
          if (!url) return;      // [x] 같은 참조 링크 모양은 그대로
          const href = doc.sliceString(url.from, url.to);
          skip.push([node.from, node.to]);
          const marks = node.node.getChildren("LinkMark");
          if (marks.length < 2) return false;
          const textFrom = marks[0].to, textTo = marks[1].from;
          if (touched(node.from, node.to)) {
            decos.push(mark("cm-link").range(textFrom, Math.max(textFrom, textTo)));
          } else if (name === "Image") {
            decos.push(Decoration.replace({ widget: new Label(doc.sliceString(textFrom, textTo) || "이미지", "cm-embed") }).range(node.from, node.to));
          } else if (textTo > textFrom) {
            decos.push(hide.range(node.from, textFrom),
              mark("cm-link cm-link-rendered", { "data-href": href, title: href }).range(textFrom, textTo),
              hide.range(textTo, node.to));
          }
          return false;
        }
        if (name === "URL") {
          // 맨 URL (자동 링크)
          skip.push([node.from, node.to]);
          decos.push(mark("cm-link cm-url", { "data-href": doc.sliceString(node.from, node.to) }).range(node.from, node.to));
          return;
        }

        if (name === "HorizontalRule") {
          if (!lineTouched(node.from)) decos.push(Decoration.replace({ widget: new Rule() }).range(node.from, node.to));
          return;
        }

        if (name === "Blockquote") {
          if (node.node.parent && node.node.parent.name !== "Document" && hasAncestor(node.node, "Blockquote")) return;
          const first = doc.lineAt(node.from);
          const c = first.text.match(CALLOUT);
          const type = c && c[1].toLowerCase();
          for (let p = node.from; p <= node.to;) {
            const l = doc.lineAt(p);
            const depth = (l.text.match(/^(\s*>\s?)+/) || [""])[0].split(">").length - 1;
            const cls = type ? "cm-callout" + (l.number === first.number ? " cm-callout-title" : "") : "cm-quote";
            decos.push(line(cls, { style: `--q:${Math.max(depth, 1)}`, ...(type ? { "data-callout": type } : {}) }).range(l.from));
            p = l.to + 1;
          }
          if (type && !touched(first.from, first.to)) {
            const start = first.from + c[0].length;
            if (start >= first.to) {
              decos.push(Decoration.replace({ widget: new Label(type.charAt(0).toUpperCase() + type.slice(1), "") }).range(first.from, first.to));
            } else {
              decos.push(hide.range(first.from, start));
            }
          }
          return;
        }
        if (name === "QuoteMark") {
          if (!lineTouched(node.from)) {
            const next = doc.sliceString(node.to, node.to + 1);
            decos.push(hide.range(node.from, next === " " ? node.to + 1 : node.to));
          }
          return;
        }

        if (name === "ListItem") {
          const l = doc.lineAt(node.from);
          const lvl = listDepth(node.node);
          const ws = l.text.match(/^[ \t]*/)[0].length;
          const quote = /^\s*>/.test(l.text);
          if (!quote) {
            if (ws) {
              decos.push(Decoration.replace({ widget: new Indent(lvl, guideCont(node.node, lvl)) }).range(l.from, l.from + ws));
              atomic.push([l.from, l.from + ws]);
            }
            const kids = node.node.getChild("BulletList") || node.node.getChild("OrderedList");
            decos.push(line("cm-li" + (kids ? " has-kids" : ""), { style: `--lvl:${lvl}` }).range(l.from));
          }
          const markNode = node.node.getChild("ListMark");
          const task = node.node.getChild("Task");
          const tm = task && task.getChild("TaskMarker");
          // 나중 할일 `- [>]`: 파서는 [ ]·[x] 만 할일로 알아서 글자로 직접 찾음
          const later = markNode && !tm && doc.sliceString(markNode.to, l.to).match(LATER_RE);
          if (later) {
            const end = markNode.to + later[0].length;
            decos.push(line("cm-task is-later").range(l.from));
            if (!touched(markNode.from, end)) decos.push(Decoration.replace({ widget: new Checkbox(false, true) }).range(markNode.from, end));
            if (end < l.to) decos.push(mark("cm-later-text").range(end, l.to));   // 오늘 할일보다 한 단계 옅게
          } else if (markNode && tm) {
            const checked = doc.sliceString(tm.from + 1, tm.to - 1) !== " ";
            const end = doc.sliceString(tm.to, tm.to + 1) === " " ? tm.to + 1 : tm.to;
            decos.push(line("cm-task" + (checked ? " is-checked" : "")).range(l.from));
            if (!touched(markNode.from, end)) {
              decos.push(Decoration.replace({ widget: new Checkbox(checked) }).range(markNode.from, end));
            }
            if (checked && end < l.to) decos.push(mark("cm-checked-text").range(end, l.to));
          } else if (markNode) {
            const ordered = /\d/.test(doc.sliceString(markNode.from, markNode.to));
            const end = doc.sliceString(markNode.to, markNode.to + 1) === " " ? markNode.to + 1 : markNode.to;
            if (ordered) decos.push(mark("cm-num").range(markNode.from, markNode.to));
            else if (!touched(markNode.from, end)) decos.push(Decoration.replace({ widget: new Bullet() }).range(markNode.from, end));
            if (!quote) decos.push(line(ordered ? "cm-li-ol" : "cm-li-ul").range(l.from));
          }
          return;
        }

        // 들여 쓴 작은 설명만 있는 덩어리는 파서가 들여쓰기 코드로 보지만 글자 줄로 둠 (탭으로 들여 쓰면 풀리던 것)
        if (name === "CodeBlock" && subOnly(doc, node.from, node.to)) return false;
        if (name === "FencedCode" || name === "CodeBlock") {
          skip.push([node.from, node.to]);
          const active = touched(node.from, node.to);
          const firstL = doc.lineAt(node.from).number, lastL = doc.lineAt(node.to).number;
          for (let n = firstL; n <= lastL; n++) {
            const l = doc.line(n);
            let cls = "cm-codeblock";
            if (n === firstL) cls += " cm-codeblock-begin";
            if (n === lastL) cls += " cm-codeblock-end";
            const fence = name === "FencedCode" && (n === firstL || (n === lastL && /^\s*(```|~~~)/.test(l.text)));
            if (fence) {
              cls += " cm-fence";
              if (!active && l.to > l.from) {
                const info = n === firstL ? l.text.replace(/^\s*(`{3,}|~{3,})\s*/, "") : "";
                decos.push(Decoration.replace(info ? { widget: new Label(info, "cm-code-info") } : {}).range(l.from, l.to));
              }
            }
            decos.push(line(cls).range(l.from));
          }
          return false;
        }

        if (name === "Table") {
          skip.push([node.from, node.to]);
          for (let p = node.from; p <= node.to;) { const l = doc.lineAt(p); decos.push(line("cm-table-raw").range(l.from)); p = l.to + 1; }
          return false;
        }
        if (name === "HTMLBlock" || name === "CommentBlock") {
          skip.push([node.from, node.to]);
          return false;
        }
      },
    });

    // 확장 인라인 문법: 줄 단위 정규식
    for (let p = from; p <= to;) {
      const l = doc.lineAt(p);
      p = l.to + 1;
      if (!l.text || inRanges(skip, l.from, l.to, true)) continue;
      // `-# 글자` = 작은 설명 글자. 다른 편집기에선 그냥 글자 줄로 보여 깨지지 않음
      const sub = l.text.match(SUB_RE);
      if (sub) {
        const f = l.from + sub[1].length, t = l.from + sub[0].length;   // 들여쓰기는 남기고 `-# ` 만 숨김
        decos.push(line("cm-sub").range(l.from));
        if (!touched(f, t)) decos.push(hide.range(f, t));
      }
      for (const rule of OBS_INLINE) {
        rule.re.lastIndex = 0;
        let m;
        while ((m = rule.re.exec(l.text))) {
          const f = l.from + m.index, t = f + m[0].length;
          if (!m[0].length) { rule.re.lastIndex++; continue; }
          if (inRanges(skip, f, t, false)) continue;
          rule.run(decos, m, f, t, touched);
          if (rule.re === OBS_INLINE[0].re) skip.push([f, t]);
        }
      }
      buildLabels(state, l, skip, decos, atomic, chips);
    }
  }

  return { decorations: Decoration.set(decos, true), atomic: Decoration.set(atomic.map(([f, t]) => hide.range(f, t)), true), chips };
}

/** from~to 의 글자 있는 줄이 모두 작은 설명 줄인지 */
function subOnly(doc, from, to) {
  for (let n = doc.lineAt(from).number, last = doc.lineAt(to).number; n <= last; n++) {
    const t = doc.line(n).text;
    if (t.trim() && !SUB_RE.test(t)) return false;
  }
  return true;
}
function inRanges(ranges, from, to, whole) {
  return ranges.some(([f, t]) => (whole ? f <= from && to <= t : f < to && from < t));
}
function hasAncestor(node, name) {
  for (let p = node.parent; p; p = p.parent) if (p.name === name) return true;
  return false;
}
/** 단계별 세로선 이어짐: 자신·조상 ListItem 뒤에 형제 ListItem 이 있으면 그 단계 선이 아래로 계속 */
function guideCont(item, lvl) {
  const cont = [];
  let n = item;
  for (let k = lvl - 1; k >= 0 && n; k--) {
    cont[k] = n.nextSibling?.name === "ListItem";
    n = n.parent?.parent;
    while (n && n.name !== "ListItem") n = n.parent;
  }
  return cont;
}
function listDepth(node) {
  let d = 0;
  for (let p = node.parent; p; p = p.parent) if (p.name === "ListItem") d++;
  return d;
}

const livePreview = ViewPlugin.fromClass(class {
  constructor(view) { Object.assign(this, build(view)); }
  update(u) {
    if (u.docChanged || u.viewportChanged || u.selectionSet || u.focusChanged ||
        u.transactions.some((tr) => tr.effects.some((e) => e.is(setFocus) || e.is(setLabels) || e.is(setTyping) || e.is(setPin))) ||
        syntaxTree(u.startState) !== syntaxTree(u.state)) {
      Object.assign(this, build(u.view));
    }
  }
}, {
  decorations: (v) => v.decorations,
  provide: (p) => EditorView.atomicRanges.of((view) => (view.plugin(p) ? view.plugin(p).atomic : Decoration.none)),
});

// ------------------------------------------------------------ table (블록 위젯은 StateField 에서만 가능)
function tableField(html) {
  const make = (state) => {
    const touched = toucher(state);
    const tree = ensureSyntaxTree(state, state.doc.length, 200) || syntaxTree(state);
    const decos = [];
    tree.iterate({
      enter(node) {
        if (node.name !== "Table") return;
        const from = state.doc.lineAt(node.from).from, to = state.doc.lineAt(node.to).to;
        if (!touched(from, to)) {
          decos.push(Decoration.replace({ widget: new Table(state.doc.sliceString(from, to), html, from), block: true }).range(from, to));
        }
        return false;
      },
    });
    return Decoration.set(decos, true);
  };
  return StateField.define({
    create: make,
    update: (v, tr) => (tr.docChanged || tr.selection || tr.effects.some((e) => e.is(setFocus)) ? make(tr.state) : v),
    provide: (f) => EditorView.decorations.from(f),
  });
}

// ------------------------------------------------------------ commands
// 목록·작은 설명 줄의 Tab = 줄 통째 들여쓰기 (커서 자리에 탭 글자를 넣으면 `-# ` 앞에 들어가 모양이 풀림)
const isListLine = (state) => {
  const t = state.doc.lineAt(state.selection.main.head).text;
  return /^\s*(?:>\s*)*([-*+]|\d+[.)])(\s|$)/.test(t) || SUB_RE.test(t);
};
const tab = (view) => (isListLine(view.state) || !view.state.selection.main.empty ? indentMore(view) : insertTab(view));

function toggleTaskAt(view, pos) {
  const l = view.state.doc.lineAt(pos);
  const m = l.text.match(/^((?:[ \t]{0,3}>[ \t]?)*[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[)(.)\]/);
  if (!m) return false;
  // 나중 할일 `[>]` 도 누르면 바로 완료. 이때 `[X]`(대문자)로 적어 두어 해제하면 다시 `[>]` 로 돌아감
  // (다른 편집기에서도 `[X]` 는 완료. app.js toggleTaskLine 과 같은 규칙)
  const at = l.from + m[1].length, box = m[2], checking = box === " " || box === LATER;
  const insert = checking ? (box === LATER ? "X" : "x") : (box === "X" ? LATER : " ");
  const changes = [{ from: at, to: at + 1, insert }];
  // 날짜(🛫/📅) 붙은 할일: 체크 = 줄 끝(블록 id 앞)에 `✅ 오늘`, 해제 = ✅ 날짜 뺌 (이모지 날짜 형식, app.js toggleTaskLine 과 같은 규칙)
  for (const d of l.text.matchAll(/\s*✅️?\s*\d{4}-\d{2}-\d{2}/gu)) changes.push({ from: l.from + d.index, to: l.from + d.index + d[0].length, insert: "" });
  if (checking && /(🛫|📅)️?\s*\d{4}-\d{2}-\d{2}/u.test(l.text)) {
    const body = l.text.trimEnd(), id = body.match(/\s\^[\w-]+$/), n = new Date();
    const today = `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(n.getDate()).padStart(2, "0")}`;
    changes.push({ from: l.from + body.length - (id ? id[0].length : 0), insert: " ✅ " + today });
  }
  view.dispatch({ changes, userEvent: "input.toggle" });
  return true;
}

/** 체크 네모 우클릭: 안 끝난 할일 `[ ]` ↔ 나중 할일 `[>]`. 끝난 할일은 그대로 */
function toggleLaterAt(view, pos) {
  const l = view.state.doc.lineAt(pos);
  const m = l.text.match(/^((?:[ \t]{0,3}>[ \t]?)*[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[)([ >])\]/);
  if (!m) return false;
  const at = l.from + m[1].length;
  view.dispatch({ changes: { from: at, to: at + 1, insert: m[2] === LATER ? " " : LATER }, userEvent: "input.toggle" });
  return true;
}

// ------------------------------------------------------------ 서식 명령 (도구 막대·단축키·선택 감싸기)
/** 인라인 서식: [기호, lezer 노드 이름]. 하이라이트는 확장 문법이라 노드가 없어 정규식으로 찾음 */
const MARKS = {
  bold: ["**", "StrongEmphasis"], italic: ["*", "Emphasis"], strike: ["~~", "Strikethrough"],
  code: ["`", "InlineCode"], highlight: ["==", null],
};

/** pos 에서 dir(-1 왼쪽, 1 오른쪽) 으로 글자 ch 가 몇 개 이어지는지 */
function runOf(doc, pos, dir, ch) {
  let n = 0;
  for (let p = dir < 0 ? pos - 1 : pos; p >= 0 && p < doc.length && doc.sliceString(p, p + 1) === ch; p += dir) n++;
  return n;
}
/** 양쪽 기호 개수 b·a 가 서식 mk 로 감싼 모양인지. `*` 는 `**`(굵게) 와 섞이므로 홀수(1·3)만 기울임 */
function wrapped(mk, b, a) {
  if (b < mk.length || a < mk.length) return false;
  return mk !== "*" || (b % 2 === 1 && a % 2 === 1);
}
/** 선택 r 을 둘러싼 같은 서식 범위 [from, to, 앞 기호 끝, 뒤 기호 시작] (없으면 null) */
function enclosing(state, r, kind) {
  const [mk, name] = MARKS[kind];
  if (!name) {
    const l = state.doc.lineAt(r.from);
    for (const m of l.text.matchAll(/==(?=\S)(.+?)==/g)) {
      const f = l.from + m.index, t = f + m[0].length;
      if (f <= r.from && r.to <= t) return [f, t, f + mk.length, t - mk.length];
    }
    return null;
  }
  for (let n = syntaxTree(state).resolveInner(r.from, 1); n; n = n.parent) {
    if (n.name !== name || n.to < r.to) continue;
    const a = n.firstChild, b = n.lastChild;
    if (!a || !b || a === b || !/Mark$/.test(a.name) || !/Mark$/.test(b.name)) return null;
    return [n.from, n.to, a.to, b.from];
  }
  return null;
}

/** 굵게·기울임 등 켜고 끄기: 선택 바깥·안쪽 끝에 기호가 있거나 커서가 그 서식 안이면 풂, 아니면 감쌈 (빈 선택 = 기호 쌍 사이에 커서) */
function toggleMark(view, kind) {
  const { state } = view, doc = state.doc, mk = MARKS[kind][0], n = mk.length, ch = mk[0];
  const strip = (r, cuts) => { const cs = state.changes(cuts); return { changes: cs, range: r.map(cs) }; };
  view.dispatch(state.changeByRange((r) => {
    if (wrapped(mk, runOf(doc, r.from, -1, ch), runOf(doc, r.to, 1, ch)))
      return strip(r, [{ from: r.from - n, to: r.from }, { from: r.to, to: r.to + n }]);
    const text = doc.sliceString(r.from, r.to);
    if (text.length > 2 * n && wrapped(mk, runOf(doc, r.from, 1, ch), runOf(doc, r.to, -1, ch)))
      return strip(r, [{ from: r.from, to: r.from + n }, { from: r.to - n, to: r.to }]);
    const enc = enclosing(state, r, kind);
    if (enc) return strip(r, [{ from: enc[0], to: enc[2] }, { from: enc[3], to: enc[1] }]);
    return {
      changes: [{ from: r.from, insert: mk }, { from: r.to, insert: mk }],
      range: EditorSelection.range(r.anchor + n, r.head + n),
    };
  }), { userEvent: "input.format", scrollIntoView: true });
  return true;
}

/** 링크: 선택 글자 → [글자](|), 선택이 주소면 [|](주소), 빈 선택 → [|]() */
function insertLink(view) {
  const { state } = view;
  view.dispatch(state.changeByRange((r) => {
    const text = state.doc.sliceString(r.from, r.to);
    const url = /^(https?:\/\/|www\.)\S+$/.test(text);
    const insert = url ? `[](${text})` : `[${text}]()`;
    const at = url || !text ? r.from + 1 : r.from + text.length + 3;
    return { changes: { from: r.from, to: r.to, insert }, range: EditorSelection.cursor(at) };
  }), { userEvent: "input.format", scrollIntoView: true });
  return true;
}

/** 선택이 걸친 줄 번호들 (선택 끝이 줄 맨 앞이면 그 줄은 뺌) */
function selectedLines(state) {
  const out = new Set();
  for (const r of state.selection.ranges) {
    const a = state.doc.lineAt(r.from).number;
    let b = state.doc.lineAt(r.to).number;
    if (b > a && state.doc.line(b).from === r.to) b--;
    for (let k = a; k <= b; k++) out.add(k);
  }
  return [...out].sort((x, y) => x - y).map((k) => state.doc.line(k));
}

/** 줄 머리: 1 들여쓰기, 2 목록 기호(뒤 공백 포함), 3 체크 칸 글자 */
const HEAD_RE = /^([ \t]*)(?:((?:[-*+]|\d+[.)])[ \t]+)(?:\[(.)\](?:[ \t]+|$))?)?/;

/**
 * 줄마다 머리를 바꿈: fn(줄 머리 match, 몇 번째 줄, 모두 같은 모양인지 all) → 새 머리 (undefined = 그대로).
 * test(match) = 이미 그 모양인지 → 모든 줄이 그렇면 all = true (끄기)
 */
function editHeads(view, test, fn) {
  const { state } = view, lines = selectedLines(state);
  const ms = lines.map((l) => l.text.match(HEAD_RE));
  const all = ms.every(test);
  const changes = [];
  lines.forEach((l, i) => {
    const insert = fn(ms[i], i, all, l.text);
    if (insert !== undefined && insert !== ms[i][0]) changes.push({ from: l.from, to: l.from + ms[i][0].length, insert });
  });
  if (!changes.length) return true;
  const cs = state.changes(changes);
  // 빈 줄·줄 맨 앞 커서도 새 머리 뒤로 (assoc 1)
  view.dispatch({ changes: cs, selection: state.selection.map(cs, 1), userEvent: "input.format", scrollIntoView: true });
  return true;
}
const bulletOf = (m) => (m[2] && !/\d/.test(m[2]) ? m[2] : "- ");
const markOf = (m) => m[2] || "- ";   // 할일 칸은 번호 목록에도 붙임 (번호 그대로)
/** 목록·할일 모양 바꾸기. 모든 줄이 이미 그 모양이면 끔 (나중 할일을 끄면 오늘 할일 `[ ]` 로) */
const LIST_CMDS = {
  ul: [(m) => !!m[2] && !/\d/.test(m[2]) && m[3] === undefined, (m, i, all) => m[1] + (all ? "" : bulletOf(m))],
  ol: [(m) => !!m[2] && /\d/.test(m[2]) && m[3] === undefined, (m, i, all) => m[1] + (all ? "" : `${i + 1}. `)],
  task: [(m) => m[3] !== undefined && m[3] !== LATER,
    (m, i, all) => m[1] + markOf(m) + (all ? "" : `[${m[3] !== undefined && m[3] !== LATER ? m[3] : " "}] `)],
  later: [(m) => m[3] === LATER, (m, i, all) => m[1] + markOf(m) + (all ? "[ ] " : `[${LATER}] `)],
};
const listCmd = (kind) => (view) => editHeads(view, LIST_CMDS[kind][0], LIST_CMDS[kind][1]);

/** 인용: 모든 줄이 `>` 로 시작하면 뺌, 아니면 붙임 */
function toggleQuote(view) {
  const { state } = view, lines = selectedLines(state);
  const all = lines.every((l) => /^\s*>/.test(l.text));
  const changes = lines.map((l) => {
    if (!all) return { from: l.from, insert: "> " };
    const m = l.text.match(/^(\s*)> ?/);
    return { from: l.from + m[1].length, to: l.from + m[0].length };
  });
  const cs = state.changes(changes);
  view.dispatch({ changes: cs, selection: state.selection.map(cs, 1), userEvent: "input.format" });
  return true;
}

/** 제목: level 1~6 = 그 단계 (이미 그 단계면 끔), 0 = 첫 줄 기준으로 # → ## → ### → 없음 차례. 목록 기호는 뺌 */
const setHeading = (level) => (view) => {
  const { state } = view, lines = selectedLines(state);
  const cur = headingLevel(lines[0].text);
  const to = level ? (lines.every((l) => headingLevel(l.text) === level) ? 0 : level) : (cur >= 3 ? 0 : cur + 1);
  const changes = lines.map((l) => {
    const m = l.text.match(/^ {0,3}#{1,6}(?:[ \t]+|$)/) || l.text.match(HEAD_RE);
    return { from: l.from, to: l.from + m[0].length, insert: to ? "#".repeat(to) + " " : "" };
  });
  const cs = state.changes(changes);
  view.dispatch({ changes: cs, selection: state.selection.map(cs, 1), userEvent: "input.format", scrollIntoView: true });
  return true;
};

/** 작은 설명 `-# `: 모든 줄이 이미 그렇면 뺌, 아니면 제목·목록 기호를 빼고 붙임. 들여쓰기는 그대로 */
function toggleSub(view) {
  const { state } = view, lines = selectedLines(state);
  const all = lines.every((l) => SUB_RE.test(l.text));
  const changes = lines.map((l) => {
    if (all) { const m = l.text.match(SUB_RE); return { from: l.from + m[1].length, to: l.from + m[0].length, insert: "" }; }
    const m = l.text.match(/^ {0,3}#{1,6}(?:[ \t]+|$)/) || l.text.match(SUB_RE) || l.text.match(HEAD_RE);
    return { from: l.from, to: l.from + m[0].length, insert: (m[1] || "") + "-# " };
  });
  const cs = state.changes(changes);
  view.dispatch({ changes: cs, selection: state.selection.map(cs, 1), userEvent: "input.format" });
  return true;
}

/** 가로줄: 빈 줄이면 그 자리에, 아니면 다음 줄에. 바로 위가 글자면 빈 줄을 띄움 (안 띄우면 위 줄이 제목이 됨) */
function insertRule(view) {
  const { state } = view, l = state.doc.lineAt(state.selection.main.head);
  let from = l.to, insert = "\n\n---\n";
  if (!l.text.trim()) {
    from = l.from;
    insert = (l.number > 1 && state.doc.line(l.number - 1).text.trim() ? "\n" : "") + "---\n";
  }
  view.dispatch({ changes: { from, to: from === l.from ? l.to : from, insert }, selection: { anchor: from + insert.length },
    userEvent: "input.format", scrollIntoView: true });
  return true;
}

/** Ctrl+Enter: 할일 줄이면 체크 켜고 끄기, 아니면 할일로 만듦 */
function checkOrTask(view) {
  const head = view.state.selection.main.head;
  return toggleTaskAt(view, head) || listCmd("task")(view);
}

/** 나중 할일 줄에서 Enter = 다음 줄도 나중 할일, 빈 나중 할일에서 Enter = 목록 끝 (편집기 기본 이어 쓰기는 [ ]·[x] 만 앎) */
function enterLater(view) {
  const { state } = view, r = state.selection.main;
  if (state.selection.ranges.length > 1 || !r.empty) return false;
  const l = state.doc.lineAt(r.head);
  const m = l.text.match(/^([ \t]*(?:>[ \t]?)*[ \t]*)([-*+]|(\d+)([.)]))([ \t]+)\[>\](?:[ \t]+|$)/);
  if (!m || r.head - l.from < m[0].length) return false;
  if (!l.text.slice(m[0].length).trim()) {
    view.dispatch({ changes: { from: l.from, to: l.to }, userEvent: "delete" });
    return true;
  }
  const mark = m[3] ? Number(m[3]) + 1 + m[4] : m[2];   // 번호 목록은 다음 번호
  view.dispatch(state.replaceSelection("\n" + m[1] + mark + m[5] + "[>] "), { userEvent: "input", scrollIntoView: true });
  return true;
}

/** 글자를 고른 채 기호를 치면 지우지 않고 감쌈: ** 두 번 = 굵게, == 두 번 = 하이라이트, [ 두 번 = 위키링크 */
const WRAP = { "*": "*", _: "_", "=": "=", "~": "~", "`": "`", "[": "]" };
const wrapInput = EditorView.inputHandler.of((view, from, to, text) => {
  const close = WRAP[text];
  if (!close || view.composing || view.state.selection.ranges.every((r) => r.empty)) return false;
  view.dispatch(view.state.changeByRange((r) => (r.empty
    ? { changes: { from: r.from, insert: text }, range: EditorSelection.cursor(r.from + 1) }
    : { changes: [{ from: r.from, insert: text }, { from: r.to, insert: close }], range: EditorSelection.range(r.anchor + 1, r.head + 1) })),
  { userEvent: "input.type" });
  return true;
});

/** 도구 막대 단추 이름 → 명령 (app.js 의 data-cmd 와 같음) */
const COMMANDS = {
  bold: (v) => toggleMark(v, "bold"), italic: (v) => toggleMark(v, "italic"), strike: (v) => toggleMark(v, "strike"),
  highlight: (v) => toggleMark(v, "highlight"), code: (v) => toggleMark(v, "code"), link: insertLink,
  h1: setHeading(1), h2: setHeading(2), h3: setHeading(3), h4: setHeading(4), h5: setHeading(5), h6: setHeading(6),
  sub: toggleSub, ul: listCmd("ul"), ol: listCmd("ol"), task: listCmd("task"), later: listCmd("later"),
  quote: toggleQuote, hr: insertRule,
};
const FORMAT_KEYS = [
  { key: "Mod-b", run: COMMANDS.bold },
  { key: "Mod-i", run: COMMANDS.italic },
  { key: "Mod-Shift-s", run: COMMANDS.strike },
  { key: "Mod-Shift-h", run: COMMANDS.highlight },
  { key: "Mod-e", run: COMMANDS.code },
  { key: "Mod-k", run: COMMANDS.link },
  { key: "Mod-1", run: setHeading(1) },
  { key: "Mod-2", run: setHeading(2) },
  { key: "Mod-3", run: setHeading(3) },
  { key: "Mod-4", run: setHeading(4) },
  { key: "Mod-5", run: setHeading(5) },
  { key: "Mod-6", run: setHeading(6) },
  { key: "Mod-Enter", run: checkOrTask },
  { key: "Mod-Shift-Enter", run: COMMANDS.later },
];

// ------------------------------------------------------------ 줄 손잡이 (노션 블록처럼 보이게: 줄 = 블록, 들여쓴 아래 줄 = 자식)
const indentOf = (t) => { let w = 0; for (const c of t) { if (c === " ") w++; else if (c === "\t") w += 4; else break; } return w; };

const headingLevel = (t) => { const m = t.match(/^ {0,3}(#{1,6})(?:[ \t]|$)/); return m ? m[1].length : 0; };
const HR_RE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const FENCE_RE = /^\s*(```|~~~)/;

/**
 * 줄 n(1부터)과 딸린 줄들 → [첫 줄, 끝 줄].
 * 제목 줄 = 목차처럼 다음 같은·큰 제목이나 가로줄 앞까지 (제목만 따로 옮길 일은 드물어서). 끝 빈 줄은 두고 감
 * 그 밖 = 아래 더 들여쓴 줄들 (빈 줄에서 끊음)
 */
function blockLines(doc, n) {
  const h = headingLevel(doc.line(n).text);
  if (h) {
    let e = n, fence = false;
    while (e < doc.lines) {
      const t = doc.line(e + 1).text;
      if (FENCE_RE.test(t)) fence = !fence;
      else if (!fence && (HR_RE.test(t) || (headingLevel(t) && headingLevel(t) <= h))) break;
      e++;
    }
    while (e > n && !doc.line(e).text.trim()) e--;
    return [n, e];
  }
  const base = indentOf(doc.line(n).text);
  let e = n;
  while (e < doc.lines) {
    const t = doc.line(e + 1).text;
    if (!t.trim() || indentOf(t) <= base) break;
    e++;
  }
  return [n, e];
}

/**
 * h 단계 제목 묶음을 놓을 수 있는 자리 (줄 번호, lines+1 = 맨 끝): 같은·큰 제목 앞, 가로줄 앞뒤, 문서 맨 앞(머리말 뒤)·맨 끝.
 * 일반 줄 사이나 작은 제목 앞에 놓으면 남의 묶음을 쪼개거나 뒤 작은 제목들을 제 묶음으로 빨아들임
 */
function sectionTargets(doc, h) {
  const fm = frontmatterEnd(doc);
  const first = fm > 0 ? doc.lineAt(fm).number + 1 : 1;
  const out = new Set([first, doc.lines + 1]);
  let fence = false;
  for (let n = first; n <= doc.lines; n++) {
    const t = doc.line(n).text;
    if (FENCE_RE.test(t)) { fence = !fence; continue; }
    if (fence) continue;
    const k = headingLevel(t);
    if (k && k <= h) out.add(n);
    else if (HR_RE.test(t)) out.add(n).add(n + 1);
  }
  return [...out].filter((n) => n <= doc.lines + 1).sort((x, y) => x - y);
}

/** 줄 a~b 를 줄 to 앞으로 옮김 (to = 1..lines+1, lines+1 = 맨 끝). 제자리면 false */
function moveLines(view, a, b, to) {
  const doc = view.state.doc;
  if (to >= a && to <= b + 1) return false;
  const from = doc.line(a).from, end = doc.line(b).to, text = doc.sliceString(from, end);
  const changes = [b < doc.lines ? { from, to: end + 1 } : { from: from - 1, to: end }];
  changes.push(to <= doc.lines ? { from: doc.line(to).from, insert: text + "\n" } : { from: doc.length, insert: "\n" + text });
  view.dispatch({ changes, userEvent: "move.line" });
  return true;
}

/** 끄는 중인 손잡이 (창마다 하나뿐) → 휠을 그 편집기로 (DoganiEditor.dragWheel) */
let dragging = null;
const EDGE = 48, EDGE_MAX = 18;  // 위아래 가장자리 이 높이 안에서 자동 스크롤, 끝에 붙을수록 빠르게 (px/프레임)

const DOTS = '<svg viewBox="0 0 10 16" aria-hidden="true">' +
  [3, 8, 13].map((y) => `<circle cx="3" cy="${y}" r="1.4"/><circle cx="7" cy="${y}" r="1.4"/>`).join("") + "</svg>";

/**
 * 마우스를 올린 줄(블록)을 옅게 강조하고 왼쪽에 ⋮⋮ 손잡이. 손잡이를 끌어 놓으면 줄 옮기기(하위 줄 같이).
 * 다른 창(달력)에 놓을 때 데이터 = opts.dragData(줄 번호 0부터, 줄 글자) 가 주면 그것, 아니면 줄 글자
 */
function blockHandle(call) {
  return ViewPlugin.fromClass(class {
    constructor(view) {
      this.view = view;
      this.line = 0;
      this.drag = null;
      this.auto = 0;
      const mk = (cls) => { const el = document.createElement("div"); el.className = cls; el.hidden = true; view.scrollDOM.appendChild(el); return el; };
      this.hl = mk("cm-block-hl");
      this.mark = mk("cm-drop-mark");
      this.h = mk("cm-block-handle");
      this.h.draggable = true;
      this.h.innerHTML = DOTS;
      this.on = [
        [view.scrollDOM, "mousemove", (e) => this.hover(e)],
        [view.scrollDOM, "mouseleave", () => { if (!this.drag) this.hide(); }],
        [view.dom, "keydown", () => { if (!this.drag) this.hide(); }],
        [view.dom, "dragover", (e) => this.over(e), true],
        [view.dom, "drop", (e) => this.drop(e), true],
        // 위 머리말로 나가도 자동 스크롤이 이어지게 문서 전체에서 마우스 위치를 받음, 창 밖으로 나가면 멈춤
        [document, "dragover", (e) => this.track(e), true],
        [document, "dragleave", (e) => { if (this.drag && !e.relatedTarget) this.drag.inside = false; }, true],
        [this.h, "dragstart", (e) => this.start(e)],
        [this.h, "dragend", () => this.end()],
      ];
      for (const [el, t, f, cap] of this.on) el.addEventListener(t, f, !!cap);
      // 창 크기 바뀜 → 줄바꿈이 달라져 강조 높이가 어긋나므로 다시 잼 (CodeMirror 높이 갱신 뒤에)
      this.ro = new ResizeObserver(() => this.refresh());
      this.ro.observe(view.scrollDOM);
    }
    refresh() {
      if (this.drag || this.h.hidden) return;
      const n = this.line;
      this.view.requestMeasure({ read: () => {}, write: () => {
        if (this.drag || this.h.hidden || this.line !== n) return;
        if (!n || n > this.view.state.doc.lines || !this.view.state.doc.line(n).text.trim()) this.hide(); else this.show(n);
      } });
    }
    /** 창 크기·글자 크기가 바뀌어 줄 높이(줄바꿈)가 달라지면 떠 있는 강조·손잡이 위치를 다시 잡음 */
    update(u) {
      if (this.drag) return;
      if (u.docChanged) this.hide();  // 줄 번호가 바뀔 수 있음 → 다음 마우스 이동 때 다시
      else if (u.geometryChanged || u.heightChanged) this.refresh();  // 글자 크기(Ctrl+휠)·줄바꿈 변화
    }
    lineAtY(y) {
      const v = this.view, b = v.lineBlockAtHeight(y - v.documentTop);
      return v.state.doc.lineAt(b.from);
    }
    /** 문서 위치 → scrollDOM 안 좌표 */
    rel(top, left) {
      const v = this.view, sr = v.scrollDOM.getBoundingClientRect();
      return [top + v.documentTop - sr.top + v.scrollDOM.scrollTop, left - sr.left + v.scrollDOM.scrollLeft];
    }
    /** mousemove 는 프레임보다 자주 옴 → 프레임당 한 번, 줄이 바뀔 때만 잼 (크기 변화는 update·ResizeObserver 의 refresh 가 맡음) */
    hover(e) {
      if (this.drag || !this.view.state.facet(EditorView.editable) || this.h.contains(e.target)) return;
      this.y = e.clientY;
      if (this.raf) return;
      this.raf = requestAnimationFrame(() => {
        this.raf = 0;
        if (this.drag) return;
        const ln = this.lineAtY(this.y);
        if (!ln.text.trim()) { this.hide(); return; }
        if (ln.number === this.line && !this.h.hidden) return;
        this.show(ln.number);
      });
    }
    show(n) {
      const v = this.view, doc = v.state.doc, ln = doc.line(n), [, b] = blockLines(doc, n);
      const first = v.lineBlockAt(ln.from), last = v.lineBlockAt(doc.line(b).from);
      // 손잡이는 들여쓰기(하위 할일)·헤더·가로줄 상관없이 같은 x (본문 왼쪽 여백 안), 강조 블록이 손잡이까지 감쌈
      const dom = v.domAtPos(ln.from).node, lineEl = dom && (dom.nodeType === 1 ? dom : dom.parentElement).closest(".cm-line");
      const cr = v.contentDOM.getBoundingClientRect(), padL = parseFloat(getComputedStyle(v.contentDOM).paddingLeft) || 0;
      const [top, left] = this.rel(first.top, cr.left + padL);
      // 첫 줄 높이: 헤더·가로줄은 글자 좌표가 숨은 기호 자리라 어긋나서 줄 요소 기준
      const c = /^\s*(#{1,6}\s|[-*+]\s\[.\]|[-*_](\s*[-*_]){2,}\s*$)/.test(ln.text) ? null : v.coordsAtPos(ln.from + ln.text.match(/^\s*/)[0].length, 1);
      let lh = c ? c.bottom - c.top : lineEl ? parseFloat(getComputedStyle(lineEl).lineHeight) || lineEl.getBoundingClientRect().height : v.defaultLineHeight;
      // 한 줄짜리(줄 상자 높이 < 1.5줄)면 줄 상자 전체 높이 가운데에 (패딩 포함)
      const boxH = lineEl ? lineEl.getBoundingClientRect().height : 0;
      if (boxH && boxH < lh * 1.5) lh = boxH;
      lh = Math.min(lh, first.height);
      this.line = n;
      Object.assign(this.h.style, { top: top + (lh - 18) / 2 + "px", left: Math.max(0, left - 18) + "px" });
      Object.assign(this.hl.style, { top: top + "px", left: Math.max(0, left - 20) + "px", height: last.bottom - first.top + "px" });
      this.h.hidden = this.hl.hidden = false;
    }
    hide() { this.line = 0; this.h.hidden = this.hl.hidden = this.mark.hidden = true; }
    start(e) {
      const v = this.view, doc = v.state.doc;
      if (!this.line || this.line > doc.lines) { e.preventDefault(); return; }
      const [a, b] = blockLines(doc, this.line), h = headingLevel(doc.line(a).text);
      // 제목 묶음은 제목 경계에만 놓임 (targets), 그 밖 줄은 아무 줄 사이
      this.drag = { a, b, to: 0, moved: false, targets: h ? sectionTargets(doc, h) : null, y: e.clientY, inside: true };
      dragging = this;
      call("onDragStart");
      const text = doc.sliceString(doc.line(a).from, doc.line(b).to);
      e.dataTransfer.effectAllowed = "copyMove";
      const data = call("dragData", a - 1, doc.line(a).text);
      e.dataTransfer.setData("text/plain", data || text);
      if (data) e.dataTransfer.setData("application/x-dogani-cal", "1");  // 달력에 놓을 수 있는 줄(할일·장식) 표시 (내용은 drop 때만 읽힘)
      const dom = v.domAtPos(doc.line(a).from + 1).node;
      const lineEl = dom && (dom.nodeType === 1 ? dom : dom.parentElement).closest(".cm-line");
      if (lineEl) e.dataTransfer.setDragImage(lineEl, 0, 8);
    }
    over(e) {
      if (!this.drag) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = "move";
      this.place(e.clientY);
    }
    /** 마우스 y 에 놓일 자리(drag.to)와 표시선. 스크롤한 뒤에도 같은 y 로 다시 부름 */
    place(clientY) {
      const v = this.view, doc = v.state.doc, ln = this.lineAtY(clientY), blk = v.lineBlockAt(ln.from);
      const below = clientY - v.documentTop > blk.top + blk.height / 2;
      let to = below ? ln.number + 1 : ln.number;
      const d = this.drag;
      if (d.targets) {
        // 마우스에서 가장 가까운 제목 경계로 붙임 (제 묶음 안쪽은 빼고, 제자리 a·b+1 은 둠 → 표시 없음)
        const my = clientY - v.documentTop;
        const yOf = (t) => (t <= doc.lines ? v.lineBlockAt(doc.line(t).from).top : v.lineBlockAt(doc.line(doc.lines).from).bottom);
        to = d.targets.filter((t) => t <= d.a || t > d.b)
          .reduce((best, t) => (Math.abs(yOf(t) - my) < Math.abs(yOf(best) - my) ? t : best));
      }
      this.drag.to = to;
      const ok = !(to >= this.drag.a && to <= this.drag.b + 1);
      const y = to <= doc.lines ? v.lineBlockAt(doc.line(to).from).top : v.lineBlockAt(doc.line(doc.lines).from).bottom;
      const [top, left] = this.rel(y, v.contentDOM.getBoundingClientRect().left);
      Object.assign(this.mark.style, { top: top - 1 + "px", left: left + 12 + "px" });
      this.mark.hidden = !ok;
    }
    track(e) {
      if (!this.drag) return;
      this.drag.y = e.clientY;
      this.drag.inside = true;
      if (!this.auto) this.auto = requestAnimationFrame(() => this.autoStep());
    }
    /** 가장자리 자동 스크롤 한 프레임. 마우스가 멈춰 있어도(dragover 가 안 와도) 스스로 이어 감 */
    autoStep() {
      this.auto = 0;
      const d = this.drag;
      if (!d || !d.inside) return;
      const r = this.view.scrollDOM.getBoundingClientRect(), z = Math.min(EDGE, r.height / 4);
      const k = d.y < r.top + z ? -(r.top + z - d.y) / z : d.y > r.bottom - z ? (d.y - r.bottom + z) / z : 0;
      if (!k) return;
      if (!this.scroll(Math.sign(k) * Math.ceil(EDGE_MAX * Math.min(1, Math.abs(k)) ** 2))) return;  // 끝에 닿음
      this.auto = requestAnimationFrame(() => this.autoStep());
    }
    /** 끄는 중 스크롤 + 같은 마우스 자리로 표시선 다시. 움직였으면 true */
    scroll(dy) {
      const sc = this.view.scrollDOM, before = sc.scrollTop;
      sc.scrollTop += dy;
      if (sc.scrollTop === before) return false;
      this.place(Math.min(Math.max(this.drag.y, sc.getBoundingClientRect().top), sc.getBoundingClientRect().bottom - 1));
      return true;
    }
    /** 휠 한 번(120) = 세 줄. 창 밖에서 굴린 휠은 무시 */
    wheel(delta) {
      if (!this.drag || !this.drag.inside) return false;
      return this.scroll(-delta / 120 * 3 * this.view.defaultLineHeight);
    }
    drop(e) {
      if (!this.drag) return;
      e.preventDefault();
      e.stopPropagation();
      const d = this.drag;
      if (d.to) d.moved = moveLines(this.view, d.a, d.b, d.to);
      this.mark.hidden = true;
    }
    end() {
      const moved = !!(this.drag && this.drag.moved);
      this.drag = null;
      if (dragging === this) dragging = null;
      cancelAnimationFrame(this.auto);
      this.auto = 0;
      this.hide();
      call("onDragEnd", moved);
    }
    destroy() {
      if (dragging === this) dragging = null;
      cancelAnimationFrame(this.raf);
      cancelAnimationFrame(this.auto);
      this.ro.disconnect();
      for (const [el, t, f, cap] of this.on) el.removeEventListener(t, f, !!cap);
      this.h.remove(); this.hl.remove(); this.mark.remove();
    }
  });
}

/** 탭/스페이스 들여쓰기 중 노트가 이미 쓰고 있는 것 */
function detectIndent(text) {
  if (/^\t+\S/m.test(text)) return "\t";
  if (/^ {4}(?:[-*+]|\d+[.)])\s/m.test(text)) return "    ";
  if (/^ {2}(?:[-*+]|\d+[.)])\s/m.test(text)) return "  ";
  return "\t";
}

// ------------------------------------------------------------ public
function create(parent, opts) {
  const ro = new Compartment();
  const ind = new Compartment();
  const readOnlyExt = (r) => [EditorState.readOnly.of(r), EditorView.editable.of(!r)];
  const call = (name, ...a) => opts[name] && opts[name](...a);
  const table = tableField(opts.tableHtml || ((l) => l.join("<br>")));
  const handle = blockHandle(call);

  const extensions = (text, r) => [
    focusField, focusSync, hlField,
    history(),
    drawSelection(),
    EditorView.lineWrapping,
    markdown({ base: markdownLanguage }),
    ind.of(indentUnit.of(detectIndent(text))),
    EditorState.tabSize.of(4),
    labelsFacet.of(opts.labels || null),
    typingField, pinField, dragPreviewField,
    // #·@ 자동완성: 목록이 떠 있으면 Tab·Enter = 고르기 (아래 Enter·Tab 보다 먼저), 칩 뒤 Backspace = 글자로 풀기
    opts.labels ? [
      Prec.highest(keymap.of([{ key: "Tab", run: acceptCompletion }, { key: "Backspace", run: chipBackspace },
        { key: "ArrowRight", run: chipEnter(1) }, { key: "ArrowLeft", run: chipEnter(-1) }])),
      autocompletion({ override: [labelSource], icons: false, maxRenderedOptions: 30 }),
    ] : [],
    Prec.highest(keymap.of([{ key: "Enter", run: enterLater }])),   // 마크다운 기본 Enter(Prec.high) 보다 먼저
    wrapInput,
    keymap.of([
      ...FORMAT_KEYS,
      { key: "Mod-s", run: () => { call("onSave"); return true; } },
      { key: "Escape", run: (v) => { unpin(); v.contentDOM.blur(); return true; } },
      { key: "Tab", run: tab, shift: indentLess },
      ...historyKeymap,
      ...defaultKeymap,
    ]),
    livePreview,
    table,
    handle,
    ro.of(readOnlyExt(r)),
    EditorView.updateListener.of((u) => {
      if (u.docChanged && !u.transactions.some((tr) => tr.isUserEvent("dogani.merge"))) call("onChange", u.state.doc.toString(), u.transactions.some((tr) => tr.isUserEvent("input.toggle")));
      if (u.focusChanged) call(u.view.hasFocus ? "onFocus" : "onBlur");
    }),
    EditorView.domEventHandlers({
      mousedown(e, view) {
        // 칩 고르기 (DESIGN.md 「누르기 규칙」): 클릭 = 그것만, 고른 칩 다시 클릭 = 풂, Ctrl+클릭 = 더하기·빼기, 다른 곳 클릭·Esc = 모두 풂.
        // 커서는 안 옮기고 앱에 알림 (규칙·달력 강조·태그 찾기는 앱이). 끌기일 수 있어 떼고 나서 정함
        const chip = e.target.closest(".cm-chip");
        if (chip && e.button === 0) chipDown(e, view.posAtDOM(chip));
        else unpin();
        if (chip) {
          e.preventDefault();
          return true;
        }
        const box = e.target.closest(".cm-task-wrap");
        if (box) {
          e.preventDefault();
          // 우클릭 = 점선(나중) ↔ 실선(오늘) 바꾸기, 그 밖 = 체크
          if (view.state.facet(EditorView.editable)) (e.button === 2 ? toggleLaterAt : toggleTaskAt)(view, view.posAtDOM(box));
          return true;
        }
        const link = e.target.closest("[data-href]");
        if (link && e.button === 0 && (link.classList.contains("cm-link-rendered") || e.ctrlKey || !view.state.facet(EditorView.editable))) {
          e.preventDefault();
          call("openUrl", link.dataset.href);
          return true;
        }
        return false;
      },
    }),
  ];

  let readOnly = !!opts.readOnly;
  /** 고른 칩 모두 풀기 (앱에도: 고른 것이 없으면 앱이 그냥 넘어감) */
  const unpin = () => {
    if (view.state.field(pinField).length) view.dispatch({ effects: setPin.of([]) });
    if (opts.labels) opts.labels.onClick(null);
  };
  /** 누른 자리 중 아직 고른 칩인 것 (다른 창에서 풀었으면 빠짐) */
  function livePins() {
    const p = view.plugin(livePreview), lab = opts.labels, pins = view.state.field(pinField);
    return (p ? p.chips : []).filter(([f, t]) => pins.includes(f) && (!lab || !lab.picked || lab.picked(view.state.sliceDoc(f, t)))).map(([f]) => f);
  }
  /** at 의 칩을 클릭: 앱이 고르기 규칙대로 바꾸고 다시 그림 → 끌 때 같이 옮길 자리도 맞춤 */
  function pickChip(at, ctrl) {
    const p = view.plugin(livePreview), c = p && p.chips.find(([f]) => f === at);
    if (!c || !opts.labels) return;
    const tok = view.state.sliceDoc(c[0], c[1]);
    opts.labels.onClick(tok, ctrl);
    const on = opts.labels.picked ? opts.labels.picked(tok) : true, rest = livePins().filter((x) => x !== at);
    view.dispatch({ effects: setPin.of(on ? (ctrl ? [...rest, at] : [at]) : rest) });
  }
  const view = new EditorView({ parent, state: EditorState.create({ doc: opts.doc || "", extensions: extensions(opts.doc || "", readOnly) }) });
  // 글자 크기(Ctrl+휠, --fz)만 바뀌면 편집기 크기는 그대로라 CodeMirror 가 줄 높이를 다시 안 잼 → 옛 높이로 강조·클릭 위치가 어긋남
  const remeasure = () => { if (!view.dom.isConnected) return; view.viewState.mustMeasureContent = "refresh"; view.requestMeasure(); };  // 글꼴 로드 때 CodeMirror 가 쓰는 방식 그대로
  window.addEventListener("dogani-fz", remeasure);
  // 달력 칩을 끌어 올 때 놓일 자리 (setState 로 문서를 바꿔도 scrollDOM 은 그대로라 한 번만 만듦)
  const dropCaret = document.createElement("div");
  dropCaret.className = "cm-chip-caret";
  dropCaret.hidden = true;
  view.scrollDOM.appendChild(dropCaret);
  /** 놓일 자리 pos 에 세로 막대 (null = 지움) */
  const caretAt = (pos) => {
    const c = pos == null ? null : view.coordsAtPos(pos);
    dropCaret.hidden = !c;
    if (!c) return;
    const r = view.scrollDOM.getBoundingClientRect();
    dropCaret.style.left = c.left - r.left + view.scrollDOM.scrollLeft + "px";
    dropCaret.style.top = c.top - r.top + view.scrollDOM.scrollTop + "px";
    dropCaret.style.height = c.bottom - c.top + "px";
  };
  /** 자리 pos 에 text 를 앞뒤 띄어 넣는 변경 (앞뒤 글자는 바꾸기 전 문서 기준) */
  const dropInsert = (doc, pos, text) => {
    const l = doc.lineAt(pos);
    const before = pos > l.from && !/\s/.test(doc.sliceString(pos - 1, pos)) ? " " : "";
    const after = pos < l.to && !/\s/.test(doc.sliceString(pos, pos + 1)) ? " " : "";
    return { from: pos, insert: before + text + after, lead: before.length };
  };

  // ---- 노트 칩 끌어 옮기기 (DESIGN.md 「누르기 규칙」): 끌기 = 옮기기, Ctrl+끌기 = 복사, 고른 칩을 끌면 고른 칩 모두.
  // HTML5 drag 대신 마우스 이벤트 (크롬 커서·반투명 그림이 안 뜨고, 끄는 동안 휠 스크롤도 그대로 됨)
  let chipDrag = null;
  function chipDown(e, at) {
    // 고르기는 떼고 나서 (태그를 고르면 모아 보기로 바뀌어 끌 수 없음). 안 고른 칩을 끌면 그것만 옮김
    chipDrag = { x: e.clientX, y: e.clientY, at, copy: e.ctrlKey, group: livePins().includes(at), on: false };
    document.addEventListener("mousemove", chipMove, true);
    document.addEventListener("mouseup", chipUp, true);
    document.addEventListener("keydown", chipKey, true);
  }
  /** 끌 칩 범위들: 누른 칩이 고른 칩이면 고른 칩 모두, 아니면 그것만 (문서 순서) */
  function chipItems(at) {
    const p = view.plugin(livePreview), pins = livePins();
    const chips = p ? p.chips : [];
    const pick = pins.includes(at) ? chips.filter(([f]) => pins.includes(f)) : chips.filter(([f]) => f === at);
    return pick.sort((a, b) => a[0] - b[0]);
  }
  /** 옮길 때 지울 범위: 칩 + 앞 띄어쓰기 하나(줄 처음이면 뒤 하나). 붙은 것은 합치고, 줄 처음에 남는 띄어쓰기도 지움 */
  function chipCuts(doc, items) {
    const sp = (a) => /[ \t]/.test(doc.sliceString(a, a + 1));
    const cuts = [];
    for (const [f, t] of items) {
      const l = doc.lineAt(f);
      const r = f > l.from && sp(f - 1) ? [f - 1, t] : t < l.to && sp(t) ? [f, t + 1] : [f, t];
      const last = cuts[cuts.length - 1];
      if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]); else cuts.push(r);
    }
    for (const c of cuts) {
      const l = doc.lineAt(c[0]);
      if (c[0] === l.from && c[1] < l.to && sp(c[1])) c[1]++;
    }
    return cuts;
  }
  /** 마우스 x,y 에 놓일 자리 (편집기 밖 = null). 옮기는 칩 제자리(지울 범위 안)면 그 범위 처음 + same */
  function chipDropPos(d, x, y) {
    const r = view.scrollDOM.getBoundingClientRect();
    if (x < r.left || x > r.right || y < r.top || y > r.bottom) return null;
    const raw = view.posAtCoords({ x, y }, false);
    if (raw == null) return null;
    const pos = labelDropPos(view.state.doc, raw);
    if (d.copy) return d.items.some(([f, t]) => pos > f && pos < t) ? null : { pos };
    const cut = d.cuts.find(([a, b]) => pos >= a && pos <= b);
    return cut ? { pos: cut[0], same: true } : { pos };
  }
  /**
   * 끄는 동안 미리 보기: 문서는 그대로 두고 장식으로만 원래 칩(지울 범위)을 감추고 놓일 자리에 칩을 끼워 그림
   * → 글자가 비켜나며 그 자리에 들어간 것처럼 보임. 감춘 범위·끼운 칩은 위치 0 짜리라 posAtCoords 가 흔들리지 않음
   */
  function chipPreview(d) {
    const decos = [], at = d.drop;
    if (!d.copy) for (const [a, b] of d.cuts) decos.push(Decoration.replace({}).range(a, b));
    if (at) {
      const lab = view.state.facet(labelsFacet), doc = view.state.doc;
      const ins = dropInsert(doc, at.pos, d.toks.join(" "));
      const parts = [ins.insert.slice(0, ins.lead)];
      d.toks.forEach((t, i) => {
        if (i) parts.push(" ");
        const c = lab && lab.chipOf(t);
        parts.push(c ? new Chip(c, t, !d.copy, false) : t);
      });
      parts.push(ins.insert.slice(ins.lead + d.toks.join(" ").length));
      decos.push(Decoration.widget({ widget: new DropChips(parts), side: 1 }).range(at.pos));
    }
    view.dispatch({ effects: setDragPreview.of(Decoration.set(decos, true)) });
  }
  function chipMove(e) {
    const d = chipDrag;
    if (!d.on) {
      if (readOnly || Math.abs(e.clientX - d.x) + Math.abs(e.clientY - d.y) < 5) return;
      d.items = chipItems(d.at);
      if (!d.items.length) return chipEnd();
      d.on = true;
      d.cuts = chipCuts(view.state.doc, d.items);
      d.toks = d.items.map(([f, t]) => view.state.sliceDoc(f, t));
      document.body.classList.add("cal-grabbing");
    }
    e.preventDefault();
    const drop = chipDropPos(d, e.clientX, e.clientY);
    if (d.drop === undefined || (drop && drop.pos) !== (d.drop && d.drop.pos)) {
      d.drop = drop;
      chipPreview(d);
    }
  }
  function chipUp(e) {
    const d = chipDrag;
    chipEnd();
    if (!d.on) {
      // 끌지 않음 = 클릭 (Ctrl = 더하기·빼기)
      pickChip(d.at, d.copy);
      return;
    }
    // 놓는 자리 = 마지막으로 미리 보인 자리 (미리 보기를 걷으면 글자가 돌아와 좌표로 다시 찾으면 어긋남)
    if (!d.drop || d.drop.same || readOnly) return;
    const doc = view.state.doc, toks = d.toks, pos = d.drop.pos;
    const ins = dropInsert(doc, pos, toks.join(" "));
    const cs = view.state.changes([...(d.copy ? [] : d.cuts.map(([a, b]) => ({ from: a, to: b }))), ins]);
    // 고른 칩들을 옮겼으면 새 자리에서도 같이 끌 수 있게 (고른 모양은 토큰 기준이라 그대로)
    let at = cs.mapPos(pos, -1) + ins.lead;
    const pins = toks.map((t) => { const p = at; at += t.length + 1; return p; });
    view.dispatch({ changes: cs, effects: [setTyping.of(-1), ...(d.copy || !d.group ? [] : [setPin.of(pins)])], userEvent: d.copy ? "input.drop" : "move.drop" });
  }
  function chipKey(e) {
    if (e.key !== "Escape" || !chipDrag || !chipDrag.on) return;
    e.preventDefault();
    e.stopPropagation();
    chipEnd();
  }
  function chipEnd() {
    const d = chipDrag;
    chipDrag = null;
    document.removeEventListener("mousemove", chipMove, true);
    document.removeEventListener("mouseup", chipUp, true);
    document.removeEventListener("keydown", chipKey, true);
    if (!d || !d.on) return;
    document.body.classList.remove("cal-grabbing");
    if (view.state.field(dragPreviewField).size) view.dispatch({ effects: setDragPreview.of(Decoration.none) });
  }

  return {
    view,
    getDoc: () => view.state.doc.toString(),
    /** 문서 통째로 교체 (날짜 이동·외부 변경). 실행 취소 기록도 새로 */
    setDoc(text, keepScroll) {
      const top = view.scrollDOM.scrollTop;
      view.setState(EditorState.create({ doc: text, extensions: extensions(text, readOnly) }));
      view.scrollDOM.scrollTop = keepScroll ? top : 0;
    },
    /** 다른 곳에서 고친 내용을 합쳐 넣음: 바뀐 구간만 바꿔 커서·스크롤·실행 취소 기록 유지 (onChange 안 부름) */
    mergeDoc(text) {
      const cur = view.state.doc.toString();
      if (cur === text) return;
      let a = 0;
      while (a < cur.length && a < text.length && cur[a] === text[a]) a++;
      let b = 0;
      while (b < cur.length - a && b < text.length - a && cur[cur.length - 1 - b] === text[text.length - 1 - b]) b++;
      view.dispatch({
        changes: { from: a, to: cur.length - b, insert: text.slice(a, text.length - b) },
        annotations: [Transaction.addToHistory.of(false), Transaction.userEvent.of("dogani.merge")],
      });
    },
    setReadOnly(r) {
      readOnly = !!r;
      view.dispatch({ effects: ro.reconfigure(readOnlyExt(readOnly)) });
    },
    focus(pos) {
      const at = pos === undefined ? view.state.doc.length : Math.min(pos, view.state.doc.length);
      view.dispatch({ selection: { anchor: at }, scrollIntoView: true });
      view.focus();
    },
    blur() { view.contentDOM.blur(); },
    /** 도구 막대 명령 (COMMANDS 이름). 읽기 전용이면 안 함 */
    command(name) {
      if (readOnly || !COMMANDS[name]) return false;
      COMMANDS[name](view);
      view.focus();
      return true;
    },
    /** n번째 줄(0부터)을 강조하고 가운데로 스크롤. null = 강조 풀기 */
    highlightLine(n) {
      if (n == null) { if (view.state.field(hlField).size) view.dispatch({ effects: setHl.of(null) }); return; }
      if (n < 0 || n >= view.state.doc.lines) return;
      const at = view.state.doc.line(n + 1).from;
      view.dispatch({ effects: [setHl.of(at), EditorView.scrollIntoView(at, { y: "center" })] });
    },
    hasFocus: () => view.hasFocus,
    /** 한글 등 조합 중 (이때 문서를 바꾸면 조합 글자가 깨짐) */
    composing: () => view.composing,
    /** 칩 정보(opts.labels 의 결과)가 바뀜 → 다시 그림 */
    refreshLabels() { view.dispatch({ effects: setLabels.of(null) }); },
    unpin,
    /** 달력 칩을 끌어 오는 중: 창 안 좌표 x,y 에 놓일 자리를 세로 막대로 표시. x == null 이면 지움 */
    labelDragOver(x, y) {
      const pos = readOnly || x == null ? null : view.posAtCoords({ x, y }, false);
      caretAt(pos == null ? null : labelDropPos(view.state.doc, pos));
    },
    /** 달력 칩을 놓음: 그 자리에 text("#태그 @이름") 를 앞뒤 띄어 넣음. 넣었으면 true */
    labelDrop(x, y, text) {
      dropCaret.hidden = true;
      if (readOnly || !text) return false;
      const raw = view.posAtCoords({ x, y }, false);
      if (raw == null) return false;
      const pos = labelDropPos(view.state.doc, raw), ins = dropInsert(view.state.doc, pos, text);
      view.dispatch({ changes: { from: pos, insert: ins.insert }, selection: { anchor: pos + ins.insert.length }, userEvent: "input.drop" });
      return true;
    },
  };
}

// dragWheel: 끄는 동안 Windows 가 휠을 먹으므로 파이썬(DragWheel)이 대신 넘겨 줌
window.DoganiEditor = { create, dragWheel: (delta) => !!dragging && dragging.wheel(delta) };
