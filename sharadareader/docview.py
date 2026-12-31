"""Document view: Word, RTF, HTML and Markdown files shown as a real document (like Microsoft
Word) in the Edge WebView2 control.

The screen reader gets true structure: headings with their level, bulleted and numbered lists
with their item count, tables with row and column, bold / italic / underline words. NVDA's
browse mode (H for headings, T for tables, L for lists, NVDA+F7 elements list), table
navigation (Ctrl+Alt+arrows) and formatting reports (NVDA+F) work as in Word.

The page is generated from the document's blocks (richhtml) and read back as blocks (with
inline runs), so saving goes through the normal exporters. Keys that belong to Sharada Reader
are caught in the page and sent to the program (WebView2 does not pass them on), browser keys
that would reload or leave the page are blocked, and every navigation away from the document
is refused, so typed text cannot be lost.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

import wx

from .document import (BOLD, HEADING, LIST_ITEM, MAX_GAP, NUMBERED, PAGE_BREAK, PARAGRAPH,
                       RUN_FLAGS, TABLE, Block, group_runs, list_starts)
from .richhtml import blocks_to_html, notes_html

log = logging.getLogger(__name__)

# Longest wait for the page to answer one script call. The window keeps working while it waits
# (events are let through), so a long limit costs nothing; it only keeps a page that never
# answers (Edge stopped, its process gone) from freezing the program for good.
SCRIPT_TIMEOUT = 60.0


class DocViewBusy(RuntimeError):
    """A call to the page made while another call, or a wait for the page, is still running.

    Such a call is refused: wx waits for a script's answer by letting events through, and a
    second wait started from one of those events can never let anything through, so the answer
    never arrives and the whole window freezes (it could not even be closed)."""


def _event_loop_yielding() -> bool:
    """True inside wx.Yield: a wait started here could not let events through."""
    try:
        loop = wx.EventLoopBase.GetActive()
        return bool(loop and loop.IsYielding())
    except Exception:  # noqa: BLE001 - old wx without these calls
        return False

# Keys the Edge control handles itself (editing keeps its own undo history).
NATIVE_KEYS = {"Ctrl+Z", "Ctrl+Y", "Ctrl+Shift+Z", "Ctrl+X", "Ctrl+C", "Ctrl+A",
               "Ctrl+Ins", "Shift+Ins", "Shift+Del"}
# Browser keys that must never act: reload, print, browser find, zoom, back / forward,
# developer tools, new windows.
BLOCKED_KEYS = ["F5", "Ctrl+F5", "Shift+F5", "Ctrl+R", "Ctrl+Shift+R", "Ctrl+P", "Ctrl+Shift+P",
                "Ctrl+F", "Ctrl+G", "Ctrl+Shift+G", "F3", "Shift+F3", "Ctrl+=", "Ctrl+-",
                "Ctrl+0", "Ctrl+Shift+=", "Alt+Left", "Alt+Right", "Alt+Home", "Ctrl+N",
                "Ctrl+Shift+N", "Ctrl+T", "Ctrl+Shift+T", "Ctrl+W", "Ctrl+Shift+W", "Ctrl+Tab",
                "Ctrl+Shift+Tab", "Ctrl+Shift+I", "Ctrl+Shift+J", "Ctrl+Shift+C", "F12",
                "Ctrl+U", "Ctrl+S", "Ctrl+O", "Ctrl+H", "Ctrl+J", "Ctrl+D", "Ctrl+Shift+Del",
                "Ctrl+Shift+O", "Ctrl+Shift+B", "Ctrl+Shift+A", "Ctrl+E", "Ctrl+K", "Ctrl+L",
                "Ctrl+M", "Ctrl+Shift+M", "Ctrl+Shift+K", "F7", "Ctrl+Shift+S", "Ctrl+Shift+E",
                "Ctrl+Shift+Y", "Ctrl+Shift+L", "F6", "Shift+F6", "Ctrl+F6", "Alt+D", "F11"]
_KEY_NAMES = {"pgdn": "PgDn", "pagedown": "PgDn", "next": "PgDn", "pgup": "PgUp",
              "pageup": "PgUp", "prior": "PgUp", "escape": "Esc", "esc": "Esc",
              "return": "Enter", "enter": "Enter", "del": "Del", "delete": "Del",
              "ins": "Ins", "insert": "Ins", "back": "Back", "backspace": "Back",
              "home": "Home", "end": "End", "tab": "Tab", "space": "Space", "up": "Up",
              "down": "Down", "left": "Left", "right": "Right"}


def canonical_key(accel: str) -> str:
    """"ctrl+shift+pgdn" / "Ctrl+Shift+PageDown" -> "Ctrl+Shift+PgDn" (the form the page
    sends)."""
    accel = accel.strip()
    if not accel:
        return ""
    if accel.endswith("++"):
        parts, key = accel[:-2].split("+"), "+"
    else:
        parts = accel.split("+")
        key = parts.pop()
    mods = {p.strip().lower() for p in parts if p.strip()}
    key = _KEY_NAMES.get(key.lower(), key)
    if len(key) == 1:
        key = key.upper()
    elif key[0] in "fF" and key[1:].isdigit():
        key = "F" + key[1:]
    out = ""
    if "ctrl" in mods or "control" in mods:
        out += "Ctrl+"
    if "alt" in mods:
        out += "Alt+"
    if "shift" in mods:
        out += "Shift+"
    return out + key


def exact_runs(pieces) -> tuple[str, list[list] | None, int]:
    """Text read back from the view: kept exactly as typed (spaces, tabs, line breaks);
    only non-breaking spaces become spaces and the ends are trimmed."""
    chars = []
    for text, flags in pieces:
        f = int(flags) & RUN_FLAGS
        for ch in str(text):
            chars.append((" " if ch == " " else ("" if ch == "\r" else ch), f))
    chars = [(c, f) for c, f in chars if c]
    start = next((i for i, (c, _) in enumerate(chars) if c not in " \n\t"), len(chars))
    chars = chars[start:]
    while chars and chars[-1][0] in " \n\t":
        chars.pop()
    text, runs = group_runs(chars)
    kinds = {f for t, f in runs if t.strip()}
    if len(kinds) <= 1:
        return text, None, (kinds.pop() if kinds else 0)
    return text, runs, 0


def blocks_from_json(items) -> list[Block]:
    out: list[Block] = []
    blank = 0                          # empty paragraphs (blank lines) before the next block
    for it in items or []:
        k = it.get("k")
        if k == "E":
            blank += 1
            continue
        gap, blank = (min(MAX_GAP, blank) if out else 0), 0
        if k == "T":
            rows = [[str(c) for c in r] for r in it.get("rows") or [] if r]
            if rows:
                out.append(Block(TABLE, rows=rows))
                out[-1].gap = gap
            continue
        if k == "B":
            if out and out[-1].kind != PAGE_BREAK:
                out.append(Block(PAGE_BREAK))
            continue
        text, runs, whole = exact_runs(it.get("p") or [])
        if not text:
            continue
        kind = {"H": HEADING, "L": LIST_ITEM}.get(k, PARAGRAPH)
        flags = whole | ((int(it.get("fl", 0)) & NUMBERED) if kind == LIST_ITEM else 0)
        if kind == HEADING:
            flags &= ~BOLD
            if runs and all(not (int(f) & ~BOLD) for _, f in runs):
                runs = None                        # only the heading's own boldness
        b = Block(kind, text, int(it.get("lv", 0)) if kind in (HEADING, LIST_ITEM) else 0,
                  it.get("al") or "l", flags)
        if flags & NUMBERED and kind == LIST_ITEM:
            b.number = max(0, int(it.get("n", 0)))
        b.runs = runs
        b.gap = gap
        out.append(b)
    while out and out[-1].kind == PAGE_BREAK:
        out.pop()
    return list_starts(out)


# ----------------------------------------------------------------------
# the page script
# ----------------------------------------------------------------------
SCRIPT = r"""
(function () {
'use strict';
const doc = document.getElementById('doc');
const post = m => { try { window.sharada.postMessage(JSON.stringify(m)); } catch (e) {} };
const BLOCKS = new Set(['P','DIV','H1','H2','H3','H4','H5','H6','UL','OL','LI','TABLE','BLOCKQUOTE',
  'PRE','SECTION','ARTICLE','HEADER','FOOTER','HR','FIGURE','DL','DT','DD','ADDRESS','NAV','ASIDE',
  'MAIN','CENTER','FORM','FIELDSET']);
const KEYMAP = {PageDown:'PgDn', PageUp:'PgUp', Escape:'Esc', Enter:'Enter', NumpadEnter:'Enter',
  Equal:'=', Minus:'-', NumpadSubtract:'-', NumpadAdd:'+', Comma:',', Period:'.', Slash:'/',
  Delete:'Del', Backspace:'Back', Tab:'Tab', Space:'Space', ArrowUp:'Up', ArrowDown:'Down',
  ArrowLeft:'Left', ArrowRight:'Right', Home:'Home', End:'End', Insert:'Ins', ContextMenu:'Apps',
  BracketLeft:'[', BracketRight:']', Semicolon:';', Quote:"'", Backquote:'`', Backslash:'\\'};
let appKeys = new Set(), blocked = new Set(), dirty = false, altAlone = false, caretTimer = 0;

function keyName(e) {
  const c = e.code || '';
  let m;
  if ((m = /^Key([A-Z])$/.exec(c))) return m[1];
  if ((m = /^(?:Digit|Numpad)(\d)$/.exec(c))) return m[1];
  if (/^F\d+$/.test(c)) return c;
  return KEYMAP[c] || (e.key && e.key.length === 1 ? e.key.toUpperCase() : e.key);
}
function combo(e) {
  return (e.ctrlKey ? 'Ctrl+' : '') + (e.altKey ? 'Alt+' : '') + (e.shiftKey ? 'Shift+' : '') + keyName(e);
}
function markDirty() { if (!dirty) { dirty = true; post({t: 'dirty'}); } }

// ---------------------------------------------------------------- keys
window.addEventListener('keydown', function (e) {
  if (e.key === 'Alt') { altAlone = true; return; }
  altAlone = false;
  if (e.isComposing || (e.getModifierState && e.getModifierState('AltGraph'))) return;
  const k = combo(e), name = keyName(e);
  if (appKeys.has(k)) { e.preventDefault(); e.stopPropagation(); post({t: 'key', k: k}); return; }
  if (blocked.has(k) || e.key === 'BrowserBack' || e.key === 'BrowserForward' ||
      e.key === 'BrowserRefresh') { e.preventDefault(); e.stopPropagation(); return; }
  if (k === 'F10') { e.preventDefault(); post({t: 'menu', k: ''}); return; }
  if (k === 'Shift+F10' || name === 'Apps') { e.preventDefault(); post({t: 'ctx'}); return; }
  if (e.altKey && !e.ctrlKey && /^[A-Z0-9]$/.test(name)) {
    e.preventDefault(); post({t: 'menu', k: name}); return;
  }
  if (name === 'Tab' && !e.ctrlKey && !e.altKey) { e.preventDefault(); tab(e.shiftKey); return; }
  if (name === 'Esc') { post({t: 'key', k: 'Esc'}); }
}, true);
window.addEventListener('keyup', function (e) {
  if (e.key === 'Alt' && altAlone) { altAlone = false; e.preventDefault(); post({t: 'menu', k: ''}); }
}, true);
window.addEventListener('wheel', function (e) { if (e.ctrlKey) e.preventDefault(); }, {passive: false});
['dragover', 'drop'].forEach(n => window.addEventListener(n, e => e.preventDefault(), true));
document.addEventListener('contextmenu', e => { e.preventDefault(); post({t: 'ctx'}); });
doc.addEventListener('input', markDirty);
doc.addEventListener('paste', function (e) {           // paste as text, like the text view
  e.preventDefault();
  const text = (e.clipboardData && e.clipboardData.getData('text/plain')) || '';
  if (text) document.execCommand('insertText', false, text.replace(/\r\n?/g, '\n'));
});
document.addEventListener('selectionchange', function () {
  clearTimeout(caretTimer);
  caretTimer = setTimeout(() => post({t: 'caret', d: describe(), page: pageAt()}), 150);
});

// ---------------------------------------------------------------- where the caret is
function caretNode() {
  const s = getSelection();
  if (!s.rangeCount) return null;
  let n = s.getRangeAt(0).startContainer;
  if (n.nodeType === 1 && n.childNodes[s.getRangeAt(0).startOffset]) n = n.childNodes[s.getRangeAt(0).startOffset];
  return doc.contains(n) ? n : null;
}
function elementOf(n) { return n && (n.nodeType === 1 ? n : n.parentElement); }
function cellInfo(cell) {
  const tr = cell.parentElement, table = cell.closest('table');
  return {row: tr.rowIndex + 1, col: cell.cellIndex + 1, rows: table.rows.length,
          cols: Math.max(...Array.from(table.rows).map(r => r.cells.length))};
}
function describe(n) {
  const el = elementOf(n || caretNode());
  if (!el || el === doc) return '';
  const b = el.closest('h1,h2,h3,h4,h5,h6,li,td,th,p,div,pre,blockquote');
  if (!b || b === doc || !doc.contains(b)) return '';
  if (/^H\d$/.test(b.tagName)) return 'Heading level ' + b.tagName[1];
  if (b.tagName === 'LI') {
    const list = b.parentElement, items = Array.from(list.children).filter(c => c.tagName === 'LI');
    return (list.tagName === 'OL' ? 'Numbered list item ' : 'List item ') + (items.indexOf(b) + 1) +
           ' of ' + items.length;
  }
  if (b.tagName === 'TD' || b.tagName === 'TH') {
    const c = cellInfo(b);
    return 'Table, row ' + c.row + ', column ' + c.col;
  }
  return 'Paragraph';
}

// ---------------------------------------------------------------- reading back
function flagsOf(node, stop) {
  let f = 0;
  for (let n = node.parentElement; n && n !== stop && n !== doc; n = n.parentElement) {
    const t = n.tagName;
    if (t === 'B' || t === 'STRONG') f |= 1;
    if (t === 'I' || t === 'EM') f |= 2;
    if (t === 'U' || t === 'INS') f |= 4;
    const s = n.style;
    if (s) {
      if (s.fontWeight === 'bold' || parseInt(s.fontWeight, 10) >= 600) f |= 1;
      if (s.fontStyle === 'italic') f |= 2;
      if ((s.textDecorationLine || s.textDecoration || '').indexOf('underline') >= 0) f |= 4;
    }
  }
  return f;
}
function hasBlock(el) {
  for (const c of el.children) if (BLOCKS.has(c.tagName) || hasBlock(c)) return true;
  return false;
}
function inlineInto(el, stop, pieces) {
  for (const n of el.childNodes) {
    if (n.nodeType === 3) pieces.push([n.data, flagsOf(n, stop)]);
    else if (n.nodeType === 1) {
      if (n.tagName === 'BR') pieces.push(['\n', 0]);
      else if (n.tagName !== 'SCRIPT' && n.tagName !== 'STYLE') inlineInto(n, stop, pieces);
    }
  }
}
function alignOf(el) {
  const a = getComputedStyle(el).textAlign;
  return a === 'center' ? 'c' : a === 'right' ? 'r' : a === 'justify' ? 'j' : 'l';
}
function itemNumber(li) {                // the number shown before an item of a numbered list
  const list = li.parentElement;
  let n = list.start - 1;
  for (const c of list.children) {
    if (c.tagName !== 'LI') continue;
    n = c.hasAttribute('value') ? c.value : n + 1;
    if (c === li) break;
  }
  return n;
}
function itemInfo(li, n) {
  const list = li.parentElement;
  let depth = 0;
  for (let e = li.parentElement; e && e !== doc; e = e.parentElement) {
    if (e.tagName === 'UL' || e.tagName === 'OL') depth++;
  }
  const ol = !!list && list.tagName === 'OL';
  return {fl: ol ? 8 : 0, lv: Math.max(0, Math.min(8, depth - 1)), n: ol ? n || itemNumber(li) : 0};
}
function serialize() {
  const out = [];
  function walk(container, kind, extra) {
    let pieces = [];
    const flush = () => {
      if (pieces.some(p => p[0].replace(/[\s ]/g, ''))) {
        out.push({k: kind, p: pieces, al: alignOf(container), lv: extra.lv || 0, fl: extra.fl || 0,
                  n: extra.n || 0});
      }
      pieces = [];
    };
    for (const n of container.childNodes) {
      if (n.nodeType === 3) { pieces.push([n.data, flagsOf(n, container)]); continue; }
      if (n.nodeType !== 1) continue;
      const t = n.tagName;
      if (t === 'BR') { pieces.push(['\n', 0]); continue; }
      if (t === 'SCRIPT' || t === 'STYLE') continue;
      if (n.classList.contains('page-mark')) continue;      // "Page N": shown, never saved
      if (!BLOCKS.has(t) && !hasBlock(n)) { inlineInto(n, container, pieces); continue; }
      flush();
      block(n);
    }
    flush();
  }
  function block(n) {
    const t = n.tagName;
    if (/^H[1-6]$/.test(t)) return walk(n, 'H', {lv: +t[1]});
    if (t === 'UL' || t === 'OL') {
      let k = t === 'OL' ? n.start - 1 : 0;
      for (const c of n.children) {
        if (c.tagName !== 'LI') { block(c); continue; }
        k = t === 'OL' && c.hasAttribute('value') ? c.value : k + 1;
        walk(c, 'L', itemInfo(c, k));
      }
      return;
    }
    if (t === 'LI') {
      return walk(n, 'L', itemInfo(n));
    }
    if (t === 'TABLE') {
      const rows = Array.from(n.rows).map(r => Array.from(r.cells).map(
        c => c.innerText.replace(/[\s ]+/g, ' ').trim()));
      out.push({k: 'T', rows: rows});
      return;
    }
    if (t === 'HR') { if (n.classList.contains('page-break')) out.push({k: 'B'}); return; }
    // an empty paragraph is a blank line of the document (kept, not dropped)
    if ((t === 'P' || t === 'DIV') && !n.textContent.replace(/[\s\u00a0\u200b]/g, '') &&
        !n.querySelector('img,table,hr,ul,ol')) { out.push({k: 'E'}); return; }
    walk(n, 'P', {});
  }
  walk(doc, 'P', {});
  return out;
}

// ---------------------------------------------------------------- text and offsets
function flat() {
  const segs = [];
  let text = '';
  function visit(node) {
    for (const n of node.childNodes) {
      if (n.nodeType === 3) { segs.push([n, text.length]); text += n.data.replace(/ /g, ' '); continue; }
      if (n.nodeType !== 1) continue;
      const t = n.tagName;
      if (t === 'BR') { text += '\n'; continue; }
      if ((t === 'TD' || t === 'TH') && n.cellIndex > 0) text += '\t';
      const isBlock = BLOCKS.has(t) || t === 'TR';
      if (isBlock && text && !text.endsWith('\n') && !(t === 'TD' || t === 'TH')) text += '\n';
      visit(n);
      if (isBlock && !(t === 'TD' || t === 'TH') && text && !text.endsWith('\n')) text += '\n';
    }
  }
  visit(doc);
  return {text: text, segs: segs};
}
function locate(segs, pos) {
  for (let i = 0; i < segs.length; i++) {
    const [n, s] = segs[i];
    if (pos >= s && pos <= s + n.data.length) return [n, pos - s];
  }
  const last = segs[segs.length - 1];
  return last ? [last[0], last[0].data.length] : [doc, 0];
}
function offsetOf(segs, container, offset) {
  if (container.nodeType === 3) {
    for (const [n, s] of segs) if (n === container) return s + offset;
  }
  // an element boundary: the first text node at or after it
  const r = document.createRange();
  r.setStart(container, offset);
  for (const [n, s] of segs) {
    if (r.comparePoint(n, 0) >= 0) return s;
  }
  return segs.length ? segs[segs.length - 1][1] + segs[segs.length - 1][0].data.length : 0;
}
function select(start, len, scroll, f) {
  f = f || flat();
  const a = locate(f.segs, start), b = locate(f.segs, start + len);
  const r = document.createRange();
  r.setStart(a[0], a[1]);
  r.setEnd(b[0], b[1]);
  const s = getSelection();
  s.removeAllRanges();
  s.addRange(r);
  const el = elementOf(a[0]);
  if (el && scroll !== false) el.scrollIntoView({block: 'center'});
  return true;
}
function selection() {
  const s = getSelection(), f = flat();
  if (!s.rangeCount) return [0, 0];
  const r = s.getRangeAt(0);
  return [offsetOf(f.segs, r.startContainer, r.startOffset), offsetOf(f.segs, r.endContainer, r.endOffset)];
}
function replace(items) {          // [[start, length, text], ...] from the end backwards
  items.sort((x, y) => y[0] - x[0]);
  let n = 0, f = null;
  for (const [s, l, t] of items) {
    // what stands before a change keeps its place, so the text is gone through once, and again
    // only when the page was built anew there: a long document took minutes otherwise
    if (f) {
      try {
        const a = locate(f.segs, s), b = locate(f.segs, s + l), r = document.createRange();
        r.setStart(a[0], a[1]);
        r.setEnd(b[0], b[1]);
        if (!doc.contains(a[0]) || !doc.contains(b[0]) ||
            a[0].data.slice(0, a[1]).replace(/\u00a0/g, ' ') !== f.text.slice(s - a[1], s) ||
            r.toString().replace(/\u00a0/g, ' ') !== f.text.slice(s, s + l)) f = null;
      } catch (e) { f = null; }
    }
    f = f || flat();
    select(s, l, false, f);
    document.execCommand('insertText', false, t);
    n++;
  }
  if (n) markDirty();
  return n;
}
function query() {
  const s = getSelection();
  if (!s.rangeCount) return '';
  if (!s.isCollapsed) return s.toString();
  const n = s.anchorNode;
  if (!n || n.nodeType !== 3) return '';
  const d = n.data, i = s.anchorOffset;
  const w = ch => /[\p{L}\p{M}\p{N}'\-‌‍]/u.test(ch);
  let a = i, b = i;
  while (a > 0 && w(d[a - 1])) a--;
  while (b < d.length && w(d[b])) b++;
  return d.slice(a, b);
}

// ---------------------------------------------------------------- commands
function firstText(el) {
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  return w.nextNode();
}
function caretTo(el) {
  const t = firstText(el), r = document.createRange();
  if (el.classList && el.classList.contains('fn')) r.setStartAfter(el);   // after a reference
  else if (t) r.setStart(t, 0); else r.setStart(el, 0);
  r.collapse(true);
  const s = getSelection();
  s.removeAllRanges();
  s.addRange(r);
  el.scrollIntoView({block: 'center'});
}
function tab(back) {
  const cell = elementOf(caretNode());
  const td = cell && cell.closest('td,th');
  if (!td || !doc.contains(td)) { document.execCommand('insertText', false, '\t'); return; }
  const table = td.closest('table');
  let cells = Array.from(table.querySelectorAll('td,th')).filter(c => c.closest('table') === table);
  let i = cells.indexOf(td) + (back ? -1 : 1);
  if (i < 0) { post({t: 'say', text: 'Start of table'}); return; }
  if (i >= cells.length) {                     // like Word: Tab in the last cell adds a row
    const tr = td.parentElement, nr = document.createElement('tr');
    for (let c = 0; c < tr.cells.length; c++) { const x = document.createElement('td'); x.innerHTML = '<br>'; nr.appendChild(x); }
    tr.after(nr);
    markDirty();
    cells = Array.from(table.querySelectorAll('td,th')).filter(c => c.closest('table') === table);
    post({t: 'say', text: 'Row added'});
  }
  const target = cells[i];
  caretTo(target);
  const c = cellInfo(target);
  post({t: 'say', text: (target.innerText.trim() || 'blank') + ', row ' + c.row + ', column ' + c.col});
}
function fmt(name, arg) {
  doc.focus();
  const map = {bold: 'bold', italic: 'italic', underline: 'underline'};
  if (map[name]) { document.execCommand(map[name]); markDirty(); return document.queryCommandState(map[name]); }
  if (name === 'heading') { document.execCommand('formatBlock', false, arg ? 'h' + arg : 'p'); markDirty(); return true; }
  if (name === 'align') {
    document.execCommand({l: 'justifyLeft', c: 'justifyCenter', r: 'justifyRight', j: 'justifyFull'}[arg]);
    markDirty(); return true;
  }
  if (name === 'bullets' || name === 'numbers') {
    const cmd = name === 'bullets' ? 'insertUnorderedList' : 'insertOrderedList';
    document.execCommand(cmd); markDirty(); return document.queryCommandState(cmd);
  }
  return false;
}
function edit(cmd, text) {
  doc.focus();
  if (cmd === 'insert') { document.execCommand('insertText', false, text); markDirty(); return true; }
  if (cmd === 'selectall') {
    const r = document.createRange(); r.selectNodeContents(doc);
    const s = getSelection(); s.removeAllRanges(); s.addRange(r); return true;
  }
  const ok = document.execCommand(cmd);
  if (cmd !== 'copy') markDirty();
  return ok;
}
function textOf(el) { return el.innerText.replace(/[\s ]+/g, ' ').trim(); }
function summary(el) {
  const t = el.tagName;
  if (/^H\d$/.test(t)) return 'Heading level ' + t[1] + '. ' + textOf(el).slice(0, 300);
  if (t === 'TABLE') {
    const c = el.rows.length ? cellInfo(el.rows[0].cells[0]) : {rows: 0, cols: 0};
    const first = el.rows.length ? Array.from(el.rows[0].cells).map(textOf).join(' | ') : '';
    return 'Table with ' + c.rows + ' rows and ' + c.cols + ' columns. ' + first;
  }
  if (t === 'UL' || t === 'OL') {
    const items = Array.from(el.children).filter(c => c.tagName === 'LI');
    return (t === 'OL' ? 'Numbered list' : 'List') + ' with ' + items.length +
           (items.length === 1 ? ' item. ' : ' items. ') +
           (items.length ? textOf(items[0]).slice(0, 300) : '');
  }
  return textOf(el).slice(0, 300);
}
function next(selector, back) {
  let els = Array.from(doc.querySelectorAll(selector));
  if (/\b(ul|ol)\b/.test(selector)) els = els.filter(e => !e.parentElement.closest('ul,ol'));
  // exact boundary points: an element is ahead when it starts after the caret, behind when it
  // ends before it (so the element the caret is in, or just after, is never found again)
  const s = getSelection();
  let cr;
  if (s.rangeCount && doc.contains(s.getRangeAt(0).startContainer)) cr = s.getRangeAt(0);
  else { cr = document.createRange(); cr.setStart(doc, 0); cr.collapse(true); }
  const er = document.createRange();
  const ahead = e => { er.selectNode(e); return er.compareBoundaryPoints(Range.START_TO_START, cr) >= 0 &&
                                                !e.contains(cr.startContainer); };
  const behind = e => { er.selectNode(e); return er.compareBoundaryPoints(Range.START_TO_END, cr) < 0; };
  let target = null;
  if (!back) {
    target = els.find(ahead) || null;
  } else {
    const before = els.filter(behind);
    target = before.length ? before[before.length - 1] : null;
  }
  if (!target) return '';
  caretTo(target.tagName === 'TABLE' && target.rows.length ? target.rows[0].cells[0] :
          (target.tagName === 'UL' || target.tagName === 'OL') && target.firstElementChild ? target.firstElementChild : target);
  return summary(target);
}
function caretRange() {
  const s = getSelection();
  if (s.rangeCount && doc.contains(s.getRangeAt(0).startContainer)) return s.getRangeAt(0);
  const r = document.createRange(); r.setStart(doc, 0); r.collapse(true); return r;
}
function pageAt() {               // the page the caret is on (1 when there are no marks)
  const cr = caretRange(), er = document.createRange();
  let page = 1;
  for (const el of doc.querySelectorAll('[data-page]')) {
    er.selectNode(el);
    if (er.compareBoundaryPoints(Range.START_TO_START, cr) <= 0 || el.contains(cr.startContainer)) page = +el.dataset.page;
    else break;
  }
  return page;
}
function goPage(n) {              // the start of page n (or the last page before it)
  let best = null;
  for (const el of doc.querySelectorAll('[data-page]')) { if (+el.dataset.page <= n) best = el; else break; }
  if (!best) { focusDoc(true); return 1; }
  caretTo(best.tagName === 'TABLE' && best.rows.length ? best.rows[0].cells[0] : best);
  return +best.dataset.page;
}
function noteAt() {
  const n = caretNode(), el = elementOf(n);
  if (!el) return '';
  if (el.closest('sup.fn')) return el.closest('sup.fn').dataset.fn;
  const b = el.closest('h1,h2,h3,h4,h5,h6,li,td,th,p,div') || doc;
  const refs = Array.from(b.querySelectorAll('sup.fn'));
  if (!refs.length) return '';
  const before = refs.filter(r => r.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING);
  return (before.length ? before[before.length - 1] : refs[0]).dataset.fn;
}
function goNote(label) {
  const el = Array.from(doc.querySelectorAll('sup.fn')).find(s => s.dataset.fn === label);
  if (el) caretTo(el);
  return !!el;
}
function where() {
  const n = caretNode();
  let heading = '';
  if (n) {
    const hs = Array.from(doc.querySelectorAll('h1,h2,h3,h4,h5,h6')).filter(
      h => h.contains(n) || (n.compareDocumentPosition(h) & Node.DOCUMENT_POSITION_PRECEDING));
    if (hs.length) heading = textOf(hs[hs.length - 1]).slice(0, 120);
  }
  return {d: describe(), heading: heading};
}
function setup(keys, block) {
  appKeys = new Set(keys);
  blocked = new Set(block);
  try { document.execCommand('defaultParagraphSeparator', false, 'p'); } catch (e) {}
  try { document.execCommand('styleWithCSS', false, false); } catch (e) {}
  return true;
}
function focusDoc(start) {
  doc.focus();
  if (start) {
    const t = firstText(doc);
    if (t) { const r = document.createRange(); r.setStart(t, 0); r.collapse(true);
             const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
    window.scrollTo(0, 0);
  }
  return true;
}
function setStyle(css) { document.getElementById('theme').textContent = css; return true; }
window.SR = {serialize, flat: () => flat().text, select, selection, replace, query, fmt, edit,
             next, where, describe, setup, focusDoc, setStyle, noteAt, goNote, pageAt, goPage,
             firstLine: () => { const s = getSelection(); const n = s.rangeCount ? s.getRangeAt(0).startContainer : null;
                                const el = elementOf(n); const b = el && el.closest('h1,h2,h3,h4,h5,h6,li,td,th,p,div');
                                return b && doc.contains(b) ? textOf(b).slice(0, 200) : ''; },
             clean: () => { dirty = false; return true; }, isDirty: () => dirty};
})();
"""


def theme_css(face: str, size: int, fg: str, bg: str) -> str:
    from .editor import HEADING_PCT
    heads = "".join(f"#doc h{lv} {{ font-size: {pct}%; }}\n" for lv, pct in HEADING_PCT.items())
    return (f"html, body {{ background: {bg}; color: {fg}; }}\n"
            f"#doc {{ font-family: '{face}', 'Nirmala UI', sans-serif; font-size: {int(size)}pt; "
            f"caret-color: {fg}; }}\n"
            f"#doc th, #doc td {{ border-color: {fg}; }}\n" + heads)


BASE_CSS = """
html, body { margin: 0; padding: 0; }
#doc { min-height: 100vh; box-sizing: border-box; padding: 0.6em 1.2em 3em; line-height: 1.5;
       outline: none; white-space: pre-wrap; overflow-wrap: break-word; tab-size: 4; }
#doc h1, #doc h2, #doc h3, #doc h4, #doc h5, #doc h6 { font-weight: bold; margin: 0.8em 0 0.3em; }
#doc p { margin: 0 0 0.6em; }
#doc table { border-collapse: collapse; margin: 0.6em 0; }
#doc th, #doc td { border: 1px solid; padding: 0.2em 0.6em; vertical-align: top; text-align: left;
                   white-space: pre-wrap; }
#doc hr.page-break { border: 0; border-top: 2px dashed; margin: 1.5em 0; }
#doc p.page-mark { margin: 1.8em 0 0.6em; padding-top: 0.4em; border-top: 1px solid;
                   font-size: 85%; font-weight: bold; opacity: 0.8; user-select: none; }
#doc p.page-mark:first-child { margin-top: 0; border-top: 0; }
sup.fn { font-size: 75%; }
#notes { padding: 0.6em 1.2em 3em; border-top: 1px solid; font-size: 90%; }
"""


BROWSER_ARGS = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
_outer_args: str | None | bool = False      # the value before ours (False: not changed)


def _browser_arguments():
    """Edge stops drawing a page whose window it thinks is covered by another window
    ("native window occlusion"). Coming back from another program the document view then
    could stay blank and take no keys, as if Sharada Reader's window were disabled. Turned off
    for Sharada Reader's own Edge control (the variable is read when the first one is made)."""
    global _outer_args
    feature = "CalculateNativeWinOcclusion"
    args = os.environ.get(BROWSER_ARGS, "")
    if feature in args:
        return
    _outer_args = os.environ.get(BROWSER_ARGS)
    m = re.search(r"--disable-features=(\S*)", args)
    if m:
        args = args[:m.end(1)] + ("," if m.group(1) else "") + feature + args[m.end(1):]
    else:
        args = (args + " --disable-features=" + feature).strip()
    os.environ[BROWSER_ARGS] = args


def _restore_browser_arguments():
    """Once Edge has started, programs Sharada Reader opens (other WebView2 programs among
    them) get the variable as it was."""
    global _outer_args
    if _outer_args is False:
        return
    if _outer_args is None:
        os.environ.pop(BROWSER_ARGS, None)
    else:
        os.environ[BROWSER_ARGS] = _outer_args
    _outer_args = False


class DocView:
    """The Edge document control and its page. Created on first use; one per main window."""

    def __init__(self, parent: wx.Window, on_message):
        self.parent = parent
        self.on_message = on_message
        self.wv = None
        self.ready = False
        self.dirty = False
        self.busy = 0                     # a script call or a wait for the page is running
        self._async = False               # script answers come as events (no endless wait)
        self._pending: dict | None = None  # the script call waiting for its answer
        self._token = 0
        self.caret_info = ""
        self.page = 1                     # page of the caret (document view page marks)
        self.pages = 1
        self._url = ""
        self._file: Path | None = None
        self._keys: list[str] = []

    @staticmethod
    def available() -> bool:
        try:
            import wx.html2 as h
            return bool(h.WebView.IsBackendAvailable(h.WebViewBackendEdge))
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------
    def _create(self):
        import wx.html2 as h
        _browser_arguments()
        self.wv = h.WebView.New(self.parent, backend=h.WebViewBackendEdge, name="Document")
        self.wv.Hide()
        for name, arg in (("EnableContextMenu", False), ("EnableAccessToDevTools", False),
                          ("EnableBrowserAcceleratorKeys", False)):
            fn = getattr(self.wv, name, None)
            if fn:
                try:
                    fn(arg)
                except Exception:  # noqa: BLE001
                    pass
        if not self.wv.AddScriptMessageHandler("sharada"):
            log.warning("document view: no script message handler")
        self.wv.Bind(h.EVT_WEBVIEW_SCRIPT_MESSAGE_RECEIVED, self._on_script)
        result_evt = getattr(h, "EVT_WEBVIEW_SCRIPT_RESULT", None)
        if result_evt is not None and hasattr(self.wv, "RunScriptAsync"):
            # wx's own RunScript waits for the answer with no time limit; with the answer as an
            # event the wait is ours, and it ends
            self.wv.Bind(result_evt, self._on_script_result)
            self._async = True
        self.wv.Bind(h.EVT_WEBVIEW_NAVIGATING, self._on_navigating)
        self.wv.Bind(h.EVT_WEBVIEW_NEWWINDOW, lambda e: None)     # never opens a window
        self.wv.Bind(h.EVT_WEBVIEW_ERROR, lambda e: log.info("document view load: %s",
                                                              e.GetString()))  # e.g. a load replaced
        sizer = self.parent.GetSizer()
        if sizer:
            sizer.Add(self.wv, 1, wx.EXPAND)
            sizer.Hide(self.wv)

    @property
    def shown(self) -> bool:
        return bool(self.wv and self.wv.IsShown())

    def show(self, on: bool):
        if not self.wv:
            return
        sizer = self.parent.GetSizer()
        if sizer:
            sizer.Show(self.wv, on)
        else:
            self.wv.Show(on)
        self.parent.Layout()

    # ------------------------------------------------------------------
    def load(self, blocks: list[Block], lang: str, keys: list[str], css: str,
             notes: dict | None = None, page_starts: dict | None = None):
        """Show the blocks as the document (replaces what was there). Footnote references are
        marked in the text; the footnotes follow the document, outside the editable part."""
        if not self.wv:
            self._create()
        self.ready = False
        self.dirty = False
        self.caret_info = ""
        self.page = 1
        self.pages = max([1, *(page_starts or {}).values()])
        self._keys = keys
        import html as _html
        page = ("<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
                "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; "
                "style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:\">"
                f"<title>Document</title><style>{BASE_CSS}</style>"
                f"<style id=\"theme\">{css}</style></head><body>"
                f"<div id=\"doc\" contenteditable=\"true\" spellcheck=\"false\" "
                f"aria-label=\"Document\" lang=\"{_html.escape(lang or 'en')}\">"
                f"{blocks_to_html(blocks, notes=notes, mode='view', page_starts=page_starts) or '<p><br></p>'}</div>"
                f"{notes_html(notes or {}, 'view')}"
                f"<script>{SCRIPT}</script>"
                # the keys are set here: a script call from inside the page's own message
                # callback would deadlock WebView2
                f"<script>SR.setup({json.dumps(keys)}, {json.dumps(BLOCKED_KEYS)});"
                "window.sharada.postMessage(JSON.stringify({t: 'ready'}));</script>"
                "</body></html>")
        # a file, not SetPage: WebView2 refuses pages over 2 MB given as text
        self._remove_file()
        fd, name = tempfile.mkstemp(prefix="sharada-doc-", suffix=".html")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(page)
        self._file = Path(name)
        self._url = self._file.as_uri()
        self.wv.LoadURL(self._url)

    def _remove_file(self):
        if self._file:
            try:
                self._file.unlink()
            except OSError:
                pass
            self._file = None

    def close(self):
        """No document: an empty page, and the temporary file is removed."""
        self.ready = False
        self.dirty = False
        self._remove_file()
        if self.wv and self._url not in ("", "about:blank"):
            self._url = "about:blank"
            self.wv.LoadURL("about:blank")

    def shutdown(self):
        """The program closes: only the temporary file goes. No new page is loaded, because
        a load still running while the window is destroyed can delay closing."""
        self.ready = False
        self.dirty = False
        self._remove_file()

    def _wait(self, done, timeout: float) -> bool:
        """Let events through until done() or the time is up. Never waits without letting
        events through: that is what froze the window."""
        app = wx.GetApp()
        end = time.monotonic() + timeout
        while not done():
            if time.monotonic() >= end or not app:
                break
            if _event_loop_yielding():       # inside another wait: nothing could arrive
                break
            app.Yield(True)
            if not done():
                time.sleep(0.002)
        return bool(done())

    def wait_ready(self, timeout: float = 15.0) -> bool:
        if self.ready:
            return True
        if self.busy or _event_loop_yielding():
            log.info("document view: wait for the page refused inside another wait")
            return False
        self.busy += 1
        try:
            return self._wait(lambda: self.ready, timeout)
        finally:
            self.busy -= 1

    # ------------------------------------------------------------------
    def _on_navigating(self, evt):
        url = evt.GetURL()
        if url in (self._url, "about:blank") or url.startswith("data:"):
            return
        evt.Veto()                              # links and dropped files never replace the document
        log.info("document view: navigation to %s refused", url[:200])
        if url.startswith("file:"):
            from urllib.parse import unquote, urlparse
            path = unquote(urlparse(url).path).lstrip("/")
            if os.path.isfile(path):
                self.on_message({"t": "open", "path": path})

    def _on_script(self, evt):
        try:
            msg = json.loads(evt.GetString())
        except (ValueError, TypeError):
            return
        t = msg.get("t")
        if t == "ready":
            self.ready = True                    # never call the page from here (deadlock)
            _restore_browser_arguments()
        elif t == "dirty":
            self.dirty = True
        elif t == "caret":
            self.caret_info = msg.get("d", "")
            self.page = int(msg.get("page") or 1)
        self.on_message(msg)

    # ------------------------------------------------------------------
    def _on_script_result(self, evt):
        box = self._pending
        if box is None or box["done"]:
            return                             # an answer that came after its wait ended
        if evt.IsError():
            box.update(done=True, ok=False, value=evt.GetString())
            return
        try:
            data = json.loads(evt.GetString())
            if isinstance(data, str):          # in case wx hands the JSON text over quoted
                data = json.loads(data)
        except (ValueError, TypeError):
            return
        if isinstance(data, list) and len(data) == 2 and data[0] == box["token"]:
            box.update(done=True, ok=True, value=data[1])

    def _call_raw(self, js: str):
        if self.busy or _event_loop_yielding():
            raise DocViewBusy("The document view is busy")
        self.busy += 1                  # see App._restore_focus and App._menu_guard
        try:
            if self._async:
                self._token += 1
                box = {"token": self._token, "done": False, "ok": False, "value": None}
                self._pending = box
                self.wv.RunScriptAsync(f"JSON.stringify([{self._token}, ({js})])")
                if not self._wait(lambda: box["done"], SCRIPT_TIMEOUT):
                    log.warning("document view: no answer to %s", js[:80])
                    raise RuntimeError("The document view did not answer")
                if not box["ok"]:
                    raise RuntimeError("document view script failed")
                return box["value"]
            res = self.wv.RunScript(f"JSON.stringify({js})")
        finally:
            self._pending = None
            self.busy -= 1
        ok, value = res if isinstance(res, tuple) else (True, res)
        if not ok:
            raise RuntimeError("document view script failed")
        try:
            return json.loads(value) if value not in (None, "", "undefined") else None
        except ValueError:
            return value

    def call(self, fn: str, *args):
        if self.busy or _event_loop_yielding():
            raise DocViewBusy("The document view is busy")
        if not self.wv or not self.wait_ready():
            raise RuntimeError("The document view is not ready")
        return self._call_raw(f"SR.{fn}({', '.join(json.dumps(a) for a in args)})")

    # ------------------------------------------------------------------
    def blocks(self) -> list[Block]:
        return blocks_from_json(self.call("serialize"))

    def mark_clean(self):
        if self.wv and self.ready:
            self.call("clean")
        self.dirty = False

    def is_modified(self) -> bool:
        return self.dirty

    def focus(self, start: bool = False):
        if not self.wv:
            return
        self.wv.SetFocus()
        if self.ready:
            self.call("focusDoc", start)

    def set_css(self, css: str):
        if self.wv and self.ready:
            self.call("setStyle", css)
