#!/usr/bin/env python3
"""Condense a UI dump into a short, indented outline of what a user can see and do.

Inputs (auto-detected, file path or `-` for stdin):
  * HTML (saved page source, `outerHTML`, curl output)
  * Android `uiautomator dump` XML, e.g.
        adb exec-out uiautomator dump /dev/tty | ui_outline.py -

The outline keeps headings, landmarks, forms, interactive controls (with their
label, id/name, state and link target) and short text snippets; it drops
scripts, styles, hidden nodes and layout-only wrappers. Static HTML cannot know
what CSS hides at runtime; for live pages prefer `ui_outline.js`, which runs in
the page and checks real visibility.

Standard library only.
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

# ---------------------------------------------------------------- shared bits

WS = re.compile(r"\s+")


def clean(text: str | None) -> str:
    return WS.sub(" ", text or "").strip()


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"


def q(text: str, limit: int) -> str:
    return '"' + clip(text, limit).replace('"', "'") + '"' if text else ""


class Out:
    def __init__(self, max_lines: int):
        self.lines: list[str] = []
        self.max_lines = max_lines
        self.dropped = 0

    def add(self, depth: int, text: str) -> None:
        if len(self.lines) < self.max_lines:
            self.lines.append("  " * depth + text)
        else:
            self.dropped += 1

    def dump(self, header: str, src_bytes: int) -> str:
        body = "\n".join(self.lines)
        tail = ""
        if self.dropped:
            tail = f"\n… {self.dropped} more lines dropped (narrow with --root or raise --max-lines)"
        stats = f"# {header} | {src_bytes} bytes in -> {len(body)} chars out"
        return f"{stats}\n{body}{tail}"


# ---------------------------------------------------------------------- HTML

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
SKIP = {"script", "style", "noscript", "template", "head", "svg", "canvas", "math"}
LANDMARK = {"header", "nav", "main", "aside", "footer", "form", "dialog", "section", "article", "fieldset", "details"}
HEADING = {"h1", "h2", "h3", "h4", "h5", "h6"}
CONTROL = {"a", "button", "input", "select", "textarea", "summary", "label", "img", "iframe", "video", "audio", "option"}
ROLE_CONTROL = {
    "button", "link", "checkbox", "radio", "switch", "tab", "menuitem", "menuitemcheckbox", "menuitemradio",
    "option", "combobox", "textbox", "searchbox", "slider", "spinbutton", "treeitem",
}
ROLE_LANDMARK = {"dialog", "alertdialog", "navigation", "main", "banner", "contentinfo", "form", "search",
                 "tablist", "menu", "menubar", "listbox", "tree", "grid", "alert", "status", "region"}
INLINE = {"b", "i", "em", "strong", "span", "small", "code", "abbr", "sub", "sup", "mark", "u", "s", "time", "kbd",
          "br", "q", "cite", "var", "samp", "data", "font", "bdi", "bdo", "del", "ins", "wbr"}
CLOSES_P = {"p", "div", "ul", "ol", "table", "form", "section", "header", "footer", "nav", "main", "aside", "h1",
            "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "dl", "fieldset", "hr", "article", "details"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "Node | None"):
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.children: list["Node | str"] = []

    def text(self) -> str:
        parts: list[str] = []
        stack: list[Node | str] = [self]
        while stack:
            cur = stack.pop()
            if isinstance(cur, str):
                parts.append(cur)
            elif cur.tag not in SKIP and not hidden(cur):
                if cur.tag == "img" and cur.attrs.get("alt"):
                    parts.append(" " + cur.attrs["alt"] + " ")
                stack.extend(reversed(cur.children))
        return clean(" ".join(parts))


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.cur = self.root
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = {k: (v if v is not None else "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        if tag in CLOSES_P and self._open("p"):
            self._close("p")
        if tag in ("li", "option", "tr", "td", "th", "dt", "dd") and self.cur.tag == tag:
            self._close(tag)
        node = Node(tag, attrs, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self._close(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        self._close(tag)

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if data.strip():
            self.cur.children.append(data)

    def _open(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        return n

    def _close(self, tag):
        n = self._open(tag)
        if n is not None and n.parent is not None:
            self.cur = n.parent


def hidden(n: Node) -> bool:
    a = n.attrs
    style = a.get("style", "").replace(" ", "").lower()
    return (
        "hidden" in a
        or a.get("aria-hidden") == "true"
        or "display:none" in style
        or "visibility:hidden" in style
        or (n.tag == "input" and a.get("type", "").lower() == "hidden")
    )


def match(n: Node, sel: str) -> bool:
    if sel.startswith("#"):
        return n.attrs.get("id") == sel[1:]
    if sel.startswith("."):
        return sel[1:] in n.attrs.get("class", "").split()
    m = re.fullmatch(r"\[([\w:-]+)(?:=['\"]?([^'\"\]]*)['\"]?)?\]", sel)
    if m:
        return m.group(1) in n.attrs and (m.group(2) is None or n.attrs[m.group(1)] == m.group(2))
    return n.tag == sel


def find(n: Node, sel: str) -> Node | None:
    stack: list[Node] = [n]
    while stack:
        cur = stack.pop(0)
        if match(cur, sel):
            return cur
        stack.extend(c for c in cur.children if isinstance(c, Node))
    return None


class HtmlOutline:
    def __init__(self, out: Out, text_limit: int, interactive_only: bool, table_rows: int, doc: Node):
        self.out, self.lim, self.io, self.rows = out, text_limit, interactive_only, table_rows
        self.ids = {x.attrs["id"] for x in iter_nodes(doc) if x.attrs.get("id")}
        self.labels_for = {x.attrs["for"]: label_text(x) for x in iter_nodes(doc) if x.tag == "label" and x.attrs.get("for")}

    def control_label(self, n: Node) -> str:
        """Accessible name of a form control: aria-label, <label for>, or an enclosing <label>."""
        a = n.attrs
        if a.get("aria-label"):
            return clean(a["aria-label"])
        if a.get("id") in self.labels_for:
            return self.labels_for[a["id"]]
        p = n.parent
        while p is not None:
            if p.tag == "label":
                return label_text(p)
            p = p.parent
        return ""

    def ident(self, n: Node) -> str:
        a = n.attrs
        s = ""
        if a.get("id"):
            s += "#" + a["id"]
        if a.get("name"):
            s += f" name={a['name']}"
        if a.get("data-testid"):
            s += f" testid={a['data-testid']}"
        return s

    def state(self, n: Node) -> str:
        a = n.attrs
        flags = [f for f in ("disabled", "checked", "selected", "required", "readonly", "multiple") if f in a]
        for aria in ("aria-expanded", "aria-selected", "aria-checked", "aria-pressed", "aria-current", "aria-invalid"):
            if aria in a:
                flags.append(f"{aria[5:]}={a[aria]}")
        return f" [{', '.join(flags)}]" if flags else ""

    def label(self, n: Node) -> str:
        a = n.attrs
        return clean(a.get("aria-label") or n.text() or a.get("title") or a.get("alt") or a.get("placeholder")
                     or a.get("value") or "")

    def walk(self, n: Node, depth: int) -> None:
        buf: list[str] = []  # a run of text and plain inline elements becomes one line

        def flush():
            t = clean(" ".join(buf))
            buf.clear()
            if not self.io and len(t) > 1:
                self.out.add(depth, "· " + clip(t, self.lim))

        for c in n.children:
            if isinstance(c, str):
                buf.append(c)
            elif c.tag in SKIP or hidden(c):
                continue
            elif plain_inline(c):
                buf.append(c.text())
            else:
                flush()
                self.node(c, depth)
        flush()

    def node(self, n: Node, d: int) -> None:
        tag, a = n.tag, n.attrs
        role = a.get("role", "")
        lim = self.lim

        if tag in HEADING or role == "heading":
            self.out.add(d, f"{tag if tag in HEADING else 'heading'}{self.ident(n)} {q(n.text(), lim)}")
            return
        if tag == "a" or role == "link":
            href = a.get("href", "")
            href = f" -> {clip(href, 60)}" if href and not href.startswith("javascript:") else ""
            self.out.add(d, f"link{self.ident(n)} {q(self.label(n), lim)}{href}{self.state(n)}")
            return
        if tag == "button" or role in ROLE_CONTROL and tag not in ("input", "select", "textarea", "option"):
            kind = "button" if tag == "button" else role
            self.out.add(d, f"{kind}{self.ident(n)} {q(self.label(n), lim)}{self.state(n)}")
            return
        if tag == "input":
            t = a.get("type", "text").lower()
            extra = ""
            if a.get("placeholder"):
                extra += f" placeholder={q(a['placeholder'], lim)}"
            if a.get("value") and t not in ("password",):
                extra += f" value={q(a['value'], lim)}"
            lab = self.control_label(n)
            self.out.add(d, f"input[{t}]{self.ident(n)}{' ' + q(lab, lim) if lab else ''}{extra}{self.state(n)}")
            return
        if tag == "textarea":
            self.out.add(d, f"textarea{self.ident(n)} {q(self.control_label(n) or a.get('placeholder', ''), lim)}"
                            f" value={q(n.text(), lim)}{self.state(n)}")
            return
        if tag == "select":
            opts = [c for c in iter_nodes(n) if c.tag == "option"]
            sel = next((o for o in opts if "selected" in o.attrs), opts[0] if opts else None)
            shown = ", ".join(clip(o.text(), 20) for o in opts[:6]) + (", …" if len(opts) > 6 else "")
            lab = self.control_label(n)
            self.out.add(d, f"select{self.ident(n)}{' ' + q(lab, lim) if lab else ''} = {q(sel.text() if sel else '', lim)} "
                            f"({len(opts)} options: {shown}){self.state(n)}")
            return
        if tag == "label":  # controls carry their label text, so a label only prints when orphaned
            if any(x.tag in ("input", "select", "textarea") for x in iter_nodes(n)):
                self.walk_controls_only(n, d)
            elif a.get("for") not in self.ids and not self.io:
                self.out.add(d, f"label {q(n.text(), lim)}")
            return
        if tag == "img":
            if not self.io and a.get("alt"):
                self.out.add(d, f"img {q(a['alt'], lim)}")
            return
        if tag in ("iframe", "video", "audio"):
            self.out.add(d, f"{tag}{self.ident(n)} {q(a.get('title') or a.get('src', ''), lim)}")
            return
        if tag == "summary":
            self.out.add(d, f"summary {q(n.text(), lim)}{self.state(n)}")
            return
        if tag == "table" and not self.io:
            self.table(n, d)
            return
        if tag in LANDMARK or role in ROLE_LANDMARK:
            name = a.get("aria-label") or a.get("title") or ""
            kind = role or tag
            open_ = " [open]" if "open" in a else ""
            self.out.add(d, f"{kind}{self.ident(n)}{' ' + q(name, lim) if name else ''}{open_}")
            self.walk(n, d + 1)
            return
        if tag in ("ul", "ol") and not self.io:
            items = [c for c in n.children if isinstance(c, Node) and c.tag == "li"]
            if items and all(not any(x.tag in CONTROL | HEADING for x in iter_nodes(li)) for li in items):
                shown = " | ".join(clip(li.text(), 40) for li in items[:8])
                more = f" | …(+{len(items) - 8})" if len(items) > 8 else ""
                self.out.add(d, f"list({len(items)}): {shown}{more}")
                return
        if "onclick" in a or "contenteditable" in a or a.get("tabindex") == "0":
            kind = "editable" if "contenteditable" in a else "clickable"
            self.out.add(d, f"{kind}<{tag}>{self.ident(n)} {q(self.label(n), lim)}")
            return
        self.walk(n, d)

    def walk_controls_only(self, n: Node, d: int) -> None:
        saved, self.io = self.io, True
        self.walk(n, d)
        self.io = saved

    def table(self, n: Node, d: int) -> None:
        rows = [r for r in iter_nodes(n) if r.tag == "tr"]
        cap = next((c.text() for c in iter_nodes(n) if c.tag == "caption"), "")
        self.out.add(d, f"table{self.ident(n)} rows={len(rows)}{' ' + q(cap, self.lim) if cap else ''}")
        for r in rows[: self.rows]:
            cells = [c for c in r.children if isinstance(c, Node) and c.tag in ("td", "th")]
            self.out.add(d + 1, "| " + " | ".join(clip(c.text(), 30) for c in cells))
            for c in cells:  # controls inside cells still matter
                self.walk_controls_only(c, d + 2)
        if len(rows) > self.rows:
            self.out.add(d + 1, f"… {len(rows) - self.rows} more rows")


def plain_inline(n: Node) -> bool:
    return n.tag in INLINE and not any(
        x.tag in CONTROL | HEADING or x.attrs.get("role") in ROLE_CONTROL or "onclick" in x.attrs for x in iter_nodes(n)
    )


def label_text(lbl: Node) -> str:
    parts: list[str] = []
    stack: list[Node | str] = [lbl]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            parts.append(cur)
        elif cur.tag not in SKIP | {"select", "textarea", "option", "input"}:
            stack.extend(reversed(cur.children))
    return clean(" ".join(parts))


def iter_nodes(n: Node):
    stack = [n]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(reversed([c for c in cur.children if isinstance(c, Node) and c.tag not in SKIP]))


def outline_html(src: str, args) -> str:
    tb = TreeBuilder()
    tb.feed(src)
    tb.close()
    root = tb.root
    if args.root:
        root = find(root, args.root)
        if root is None:
            sys.exit(f"ui_outline.py: no element matches --root {args.root!r}")
    out = Out(args.max_lines)
    HtmlOutline(out, args.max_text, args.interactive_only, args.table_rows, tb.root).walk(root, 0)
    header = f"html title={q(clean(tb.title), 80) or '-'}" + (f" root={args.root}" if args.root else "")
    return out.dump(header, len(src.encode()))


# ------------------------------------------------------------------- Android

BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def outline_android(src: str, args) -> str:
    start, end = src.find("<"), src.rfind(">")
    src_xml = src[start : end + 1]
    root = ET.fromstring(src_xml)
    out = Out(args.max_lines)
    lim = args.max_text
    pkgs: set[str] = set()

    def is_true(e, k):
        return e.get(k) == "true"

    def desc_text(e) -> str:
        parts = []
        for x in e.iter("node"):
            t = clean(x.get("text")) or clean(x.get("content-desc"))
            if t and t not in parts:
                parts.append(t)
        return " / ".join(parts)

    def visit(e, d, folded: bool):
        """`folded`: an actionable ancestor already shows this subtree's text in its label."""
        if e.get("package"):
            pkgs.add(e.get("package"))
        m = BOUNDS.match(e.get("bounds", ""))
        x1, y1, x2, y2 = map(int, m.groups()) if m else (0, 0, 0, 0)
        if m and (x2 <= x1 or y2 <= y1):
            return  # zero-size: not on screen
        rid_full = e.get("resource-id") or ""
        if args.root and args.root not in rid_full:
            if any(args.root in (x.get("resource-id") or "") for x in e.iter("node")):
                for c in e.findall("node"):
                    visit(c, d, folded)
            return
        args_root, args.root = args.root, None  # matched: render the whole subtree
        actionable = any(is_true(e, k) for k in ("clickable", "long-clickable", "checkable", "scrollable")) \
            or (e.get("class") or "").endswith("EditText")
        own = clean(e.get("text")) or clean(e.get("content-desc"))
        rid = rid_full.split(":id/")[-1]
        cls = (e.get("class") or "").rsplit(".", 1)[-1]
        child_d = d
        if actionable:
            scroll = is_true(e, "scrollable")
            label = own or ("" if scroll else desc_text(e))
            flags = [k for k in ("clickable", "long-clickable", "scrollable", "checkable", "checked", "selected",
                                 "focused", "password") if is_true(e, k)]
            if e.get("enabled") == "false":
                flags.append("disabled")
            center = f"@({(x1 + x2) // 2},{(y1 + y2) // 2})"
            shown = " " + q(label, lim) if label else ""
            out.add(d, f"{cls}{' id=' + rid if rid else ''}{shown} {center} [{', '.join(flags)}]")
            child_d, folded = d + 1, not scroll
        elif own and not folded and not args.interactive_only:
            out.add(d, f"{cls}{' id=' + rid if rid else ''} {q(own, lim)}")
        for c in e.findall("node"):
            visit(c, child_d, folded)
        args.root = args_root

    for top in root.findall("node"):
        visit(top, 0, False)
    header = f"android packages={','.join(sorted(pkgs)) or '-'}" + (f" root={args.root}" if args.root else "")
    return out.dump(header, len(src.encode()))


# ---------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="file path, or - for stdin")
    ap.add_argument("--format", choices=["auto", "html", "android"], default="auto")
    ap.add_argument("--root", help="HTML: #id, .class, [attr=val] or tag; Android: resource-id substring")
    ap.add_argument("--interactive-only", action="store_true", help="drop plain text, keep structure and controls")
    ap.add_argument("--max-text", type=int, default=80, help="clip each text/label to N chars (default 80)")
    ap.add_argument("--max-lines", type=int, default=300, help="stop after N lines (default 300)")
    ap.add_argument("--table-rows", type=int, default=3, help="HTML table rows to show (default 3)")
    args = ap.parse_args()

    src = sys.stdin.read() if args.input == "-" else open(args.input, encoding="utf-8", errors="replace").read()
    fmt = args.format
    if fmt == "auto":
        fmt = "android" if "<hierarchy" in src[:2000] else "html"
    print(outline_android(src, args) if fmt == "android" else outline_html(src, args))


if __name__ == "__main__":
    main()
