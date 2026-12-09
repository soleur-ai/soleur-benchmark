"""Inspection of an HTML page by the app, for the AI judge (prompts/evaluation.yaml, `harness: app`).

Before, the judge graded the landing pages (eng-landing, eng-tailwind) inside OpenCode: it opened the page in a
headless browser, tested the accordion and ran an accessibility audit, in 15 to 30 steps. Every step sends the whole
conversation again, so one grade cost 150,000 to 750,000 input tokens (0.40 to 1.75 $ with GLM 5.3, 07/12/2026).
Here the app measures what can be measured from the code, once, for free, and the judge reads this report with the
page in ONE direct call (about 15,000 tokens).

Static analysis only (no browser, no screenshot): what needs a real rendering is left to the judge, who reads the
code. Every value comes from a model's answer: it is only measured, never run, except the JavaScript syntax check
(`node --check` parses the code without running it). The report is in English: it is sent to the judge, not shown.
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from .checks import extract_html

MAX_LINES = 12  # longest list of findings of one kind in the report (the judge reads the code for the rest)
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_LANDMARKS = {"header", "nav", "main", "section", "article", "aside", "footer"}
_NAMED = {"white": "#ffffff", "black": "#000000", "transparent": None}


# ---------- Reading the page ----------
class _Page(HTMLParser):
    """Collects what the report needs in one pass: elements, texts, inline CSS and JS."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.doctype = False
        self.elements: list[tuple[str, dict]] = []
        self.styles: list[str] = []      # content of <style> tags
        self.scripts: list[str] = []     # inline <script> content (not JSON or templates)
        self.inline_styles: list[str] = []
        self.outline: list[str] = []     # landmarks and headings, in page order
        self.texts: list[str] = []       # visible text, in order
        self.unclosed: list[str] = []
        self._stack: list[str] = []
        self._in: str | None = None      # inside style / script / a heading
        self._buf = ""
        self._script_ok = True

    def handle_decl(self, decl):
        self.doctype = self.doctype or decl.lower().startswith("doctype")

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        self.elements.append((tag, a))
        if a.get("style"):
            self.inline_styles.append(a["style"])
        if tag in _LANDMARKS:
            label = a.get("id") or a.get("aria-label") or a.get("class", "").split(" ")[0]
            self.outline.append(f"<{tag}{' ' + label if label else ''}>")
        if tag in ("style", "script", "h1", "h2", "h3", "summary"):
            self._in, self._buf = tag, ""
            self._script_ok = tag != "script" or (not a.get("src") and a.get("type", "text/javascript").lower()
                                                   in ("", "text/javascript", "module", "application/javascript"))
        if tag not in _VOID:
            self._stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and self._stack and self._stack[-1] == tag:
            self._stack.pop()

    def handle_endtag(self, tag):
        if tag == self._in:
            text = self._buf.strip()
            if tag == "style":
                self.styles.append(text)
            elif tag == "script":
                if self._script_ok and text:
                    self.scripts.append(text)
            else:
                self.outline.append(f"  {tag}: {_short(text)}")
            self._in = None
        if tag in self._stack:  # a missing end tag in between is reported once
            while self._stack and self._stack[-1] != tag:
                self.unclosed.append(self._stack.pop())
            self._stack.pop()

    def handle_data(self, data):
        if self._in:
            self._buf += data
        if self._in not in ("style", "script") and data.strip():
            self.texts.append(" ".join(data.split()))


def _short(text: str, n: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _parse(html: str) -> _Page:
    p = _Page()
    p.feed(html)
    p.close()
    return p


def page_html(response: str, files: dict[str, str] | None) -> str | None:
    """The page of an answer: the HTML of the reply, otherwise the first .html file the harness wrote."""
    html = extract_html(response or "")
    if html:
        return html
    for path, content in sorted((files or {}).items()):
        if path.lower().endswith((".html", ".htm")):
            return content
    return None


# ---------- CSS ----------
def _rules(css: str) -> list[tuple[str, str, str]]:
    """[(media query or "", selector, declarations)], nested @media rules included."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"@(import|charset|namespace)[^;]*;", "", css)
    out, media = [], []  # media: one entry per open @-block (@media, @supports, @keyframes...)
    for m in re.finditer(r"@([\w-]+)([^{]*)\{|([^{}@][^{}]*)\{([^{}]*)\}|\}", css):
        if m.group(1) is not None:
            inherited = media[-1] if media else ""
            media.append(" ".join(m.group(2).split()) if m.group(1).lower() == "media" else inherited)
        elif m.group(3) is not None:
            out.append((media[-1] if media else "", " ".join(m.group(3).split()), m.group(4)))
        elif media:
            media.pop()
    return out


def _decls(block: str) -> dict[str, str]:
    out = {}
    for part in block.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _resolve(value: str, variables: dict[str, str], depth: int = 0) -> str:
    """var(--x, fallback) replaced by the value of --x declared in the page."""
    if depth > 5 or "var(" not in value:
        return value
    value = re.sub(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^()]*))?\)",
                   lambda m: variables.get(m.group(1), m.group(2) or ""), value)
    return _resolve(value, variables, depth + 1)


def _color(value: str) -> tuple[float, float, float] | None:
    """First opaque colour of a CSS value (hex, rgb(), white/black), as 0-255 RGB. None if unknown or transparent."""
    v = value.lower()
    m = re.search(r"#([0-9a-f]{3,8})\b", v)
    if m and len(m.group(1)) in (3, 4, 6, 8):
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) == 8 and int(h[6:8], 16) < 255:
            return None  # see-through: the colour behind is unknown
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.search(r"rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(?:[,/]\s*([\d.]+%?))?", v)
    if m:
        alpha = m.group(4)
        if alpha and (float(alpha.rstrip("%")) / (100 if alpha.endswith("%") else 1)) < 1:
            return None
        return tuple(float(m.group(i)) for i in (1, 2, 3))
    for name, hexa in _NAMED.items():
        if re.search(rf"(^|\s){name}(\s|$)", v):
            return _color(hexa) if hexa else None
    return None


def _luminance(rgb) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    """WCAG contrast ratio of two RGB colours (1 to 21)."""
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return round((la + 0.05) / (lb + 0.05), 2)


def _hex(rgb) -> str:
    return "#" + "".join(f"{int(round(c)):02x}" for c in rgb)


def _px(value: str) -> float | None:
    """A font size in px (rem and em counted at 16 px). None for %, clamp(), keywords..."""
    m = re.fullmatch(r"\s*([\d.]+)(px|rem|em)\s*(!important)?\s*", value.lower())
    if not m:
        return None
    n = float(m.group(1))
    return n if m.group(2) == "px" else n * 16


# ---------- JavaScript ----------
def js_syntax(code: str) -> str:
    """`node --check` on the code: parsed, never run. Returns "ok", the first error, or why it was not checked."""
    node = shutil.which("node")
    if not node:
        return "not checked (Node.js is not installed on this PC)"
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "page.js"
        path.write_text(code, encoding="utf-8")
        try:
            r = subprocess.run([node, "--check", str(path)], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"not checked ({e.__class__.__name__})"
    if r.returncode == 0:
        return "ok, no syntax error"
    err = [line for line in (r.stderr or "").splitlines() if "Error" in line]
    return "SYNTAX ERROR: " + _short(err[0] if err else r.stderr, 200)


def _selectors_used(js: str) -> tuple[set[str], set[str]]:
    """Ids and classes the script looks up (getElementById, querySelector...), to find lookups that match nothing."""
    ids = set(re.findall(r"getElementById\(\s*['\"]([\w-]+)['\"]", js))
    classes = set(re.findall(r"getElementsByClassName\(\s*['\"]([\w-]+)['\"]", js))
    for sel in re.findall(r"querySelector(?:All)?\(\s*['\"]([^'\"]+)['\"]", js):
        ids |= set(re.findall(r"#([\w-]+)", sel))
        classes |= set(re.findall(r"\.([A-Za-z_][\w-]*)", sel))
    return ids, classes


# ---------- Report ----------
def _lines(title: str, items: list[str]) -> list[str]:
    if not items:
        return []
    more = f" (+{len(items) - MAX_LINES} more)" if len(items) > MAX_LINES else ""
    return [f"{title}{more}:"] + [f"  - {x}" for x in items[:MAX_LINES]]


def analyse(html: str) -> dict:
    """Everything the report says about one page, as data (tested on its own)."""
    p = _parse(html)
    css = "\n".join(p.styles)
    rules = _rules(css) + [("", "[style attribute]", s) for s in p.inline_styles]
    variables = {k: v for _, _, block in rules for k, v in _decls(block).items() if k.startswith("--")}
    tags = [t for t, _ in p.elements]
    attrs = lambda tag: [a for t, a in p.elements if t == tag]  # noqa: E731
    html_tag = (attrs("html") or [{}])[0]
    ids_in_page = {a["id"] for _, a in p.elements if a.get("id")}
    classes_in_page = {c for _, a in p.elements for c in a.get("class", "").split()}

    # colours: the page background is the one of body / html / :root, white by default
    page_bg, page_fg = (255, 255, 255), (0, 0, 0)
    for media, sel, block in rules:
        d = {k: _resolve(v, variables) for k, v in _decls(block).items()}
        if not media and re.fullmatch(r"(html|body|:root)(\s*,\s*(html|body|:root))*", sel):
            page_bg = _color(d.get("background-color") or d.get("background", "")) or page_bg
            page_fg = _color(d.get("color", "")) or page_fg
    low_contrast, loose_contrast, small_text, focus_rules, outline_none, wide = [], [], [], [], [], []
    for media, sel, block in rules:
        d = {k: _resolve(v, variables) for k, v in _decls(block).items()}
        # Only colours this rule sets itself: an inherited text colour or a parent background cannot be known
        # without a browser. A rule setting only a background is skipped (its text colour is unknown).
        fg = _color(d.get("color", "")) if "color" in d else None
        bg = _color(d.get("background-color") or d.get("background", "")) if (
            "background" in d or "background-color" in d) else None
        if fg and bg and (ratio := contrast(fg, bg)) < 4.5:
            low_contrast.append(f"{sel}: text {_hex(fg)} on {_hex(bg)} = {ratio}:1")
        elif fg and not bg and fg != page_bg and (ratio := contrast(fg, page_bg)) < 4.5:
            loose_contrast.append(f"{sel}: text {_hex(fg)} = {ratio}:1 on {_hex(page_bg)}")
        size = _px(d.get("font-size", "")) if "font-size" in d else None
        if size is not None and size < 16:
            small_text.append(f"{sel}: font-size {d['font-size']} (~{size:g} px)")
        if ":focus" in sel:
            focus_rules.append(sel)
        if re.search(r"(^|\s)(none|0)(\s|$)", d.get("outline", "")) and ":focus-visible" not in sel:
            outline_none.append(sel)
        for prop in ("width", "min-width"):
            n = _px(d.get(prop, "")) if prop in d else None
            if n and n > 390 and "min-width" not in media:
                wide.append(f"{sel}: {prop} {d[prop]}")

    js = "\n;\n".join(p.scripts)
    js_ids, js_classes = _selectors_used(js)
    external = [f"<script src={a['src']}>" for a in attrs("script") if a.get("src")]
    external += [f"<link rel={a.get('rel', '')} href={a.get('href', '')}>" for a in attrs("link")
                 if re.match(r"(https?:)?//", a.get("href", ""))]
    external += [f"<img src={_short(a['src'], 60)}>" for a in attrs("img") if re.match(r"(https?:)?//", a.get("src", ""))]
    external += [f"CSS {u}" for u in re.findall(r"(@import[^;]+|url\(\s*['\"]?(?:https?:)?//[^)]+\))", css)]
    expanders = [(t, a) for t, a in p.elements if "aria-expanded" in a]
    keyboard_less = [f"<{t}>" for t, a in expanders
                     if t not in ("button", "a", "summary", "input") and "tabindex" not in a]
    return {
        "doctype": p.doctype, "lang": html_tag.get("lang", ""), "unclosed": sorted(set(p.unclosed)),
        "viewport": any(a.get("name", "").lower() == "viewport" for a in attrs("meta")),
        "media": sorted({m for m, _, _ in rules if m}), "external": external,
        "outline": p.outline, "h1": tags.count("h1"), "details": tags.count("details"),
        "expanders": [f"<{t}> aria-expanded={a['aria-expanded']}" for t, a in expanders],
        "keyboard_less": keyboard_less, "buttons": tags.count("button"),
        "img_no_alt": [_short(a.get("src", ""), 60) for a in attrs("img") if "alt" not in a],
        "low_contrast": low_contrast, "loose_contrast": loose_contrast, "small_text": small_text, "focus_rules": focus_rules,
        "outline_none": outline_none, "wide": wide, "page_colors": (_hex(page_fg), _hex(page_bg)),
        "scripts": len(p.scripts), "js": js, "js_syntax": js_syntax(js) if js.strip() else "no inline script",
        "js_ids": js_ids, "js_classes": js_classes, "js_missing_ids": sorted(js_ids - ids_in_page), "js_missing_classes": sorted(js_classes - classes_in_page),
        "js_toggles_aria": "aria-expanded" in js,
        # A click handler that flips <details>.open by hand, without preventDefault: the browser flips it back
        # (native toggle), so the panel never opens. Seen 04/12/2026, found only by a judge running Chromium.
        "double_toggle": bool(tags.count("details") and "preventDefault" not in js and re.search(
            r"\.open\s*=\s*!|toggleAttribute\(\s*['\"]open|\.open\s*=\s*\w+\.open\s*\?", js)), "js_keys": bool(re.search(r"key(down|up|press)|\.key\b", js)),
        "styles": p.styles, "classes": classes_in_page, "css_classes": {c for _, s, _ in _rules(css)
                                                                        for c in re.findall(r"\.([A-Za-z_][\w-]*)", s)},
        "texts": p.texts, "ids": ids_in_page,
        "fonts": sorted({f.strip().strip("'\"") for _, _, block in rules for k, v in _decls(block).items()
                         if k in ("font-family", "font") for f in v.split(",")
                         if f.strip().strip("'\"").lower() not in ("serif", "sans-serif", "monospace", "cursive",
                                                                    "system-ui", "inherit", "initial")
                         and not re.search(r"\d|var\(", f)}),
        "fonts_loaded": bool(re.search(r"@font-face|@import", css)),
    }


def _page_report(a: dict) -> list[str]:
    yes = lambda b: "yes" if b else "NO"  # noqa: E731
    out = [f"Doctype: {yes(a['doctype'])} · <html lang>: {a['lang'] or 'MISSING'} · viewport meta: {yes(a['viewport'])}"
           f" · unclosed tags: {', '.join(a['unclosed']) or 'none'}",
           f"External resources: {', '.join(a['external']) or 'none'}",
           f"Media queries: {'; '.join(a['media']) or 'none'}",
           f"Headings and landmarks in order ({a['h1']} h1):"] + [f"  {x}" for x in a["outline"][:60]]
    if len(a["outline"]) > 60:
        out.append(f"  (+{len(a['outline']) - 60} more)")
    if a["details"] or a["expanders"] or a["buttons"]:
        out.append(f"Accordion: {a['details']} <details>, {len(a['expanders'])} element(s) with aria-expanded"
                   f" ({', '.join(sorted(set(a['expanders']))) or 'none'}), {a['buttons']} <button>")
    out.append(f"Script: {a['scripts']} inline block(s), syntax {a['js_syntax']}" + (
        f"; updates aria-expanded: {yes(a['js_toggles_aria'])}; key event handlers: "
        f"{'yes' if a['js_keys'] else 'none'} (not needed when the triggers are <button> or <summary>)"
        if a["scripts"] else ""))
    loaded = "yes (@font-face or @import)" if a["fonts_loaded"] else "no @font-face, no @import: system fallback"
    out.append(f"Fonts named in the CSS: {', '.join(a['fonts']) or 'none'} · loaded: {loaded}")
    if a["double_toggle"]:
        out.append("ACCORDION LIKELY BROKEN: the script flips <details>.open on click without preventDefault(), so the"
                   " browser's own toggle undoes it and the panel stays closed (mouse and keyboard)")
    out += _lines("Ids looked up by the script but absent from the page (error when it runs)", a["js_missing_ids"])
    out += _lines("Classes looked up by the script but absent from the page (fine only if the script adds them)",
                  a["js_missing_classes"])
    out += _lines("Accordion triggers not reachable with the keyboard (no button, no tabindex)", a["keyboard_less"])
    out.append(f"Focus styles: {len(a['focus_rules'])} :focus / :focus-visible rule(s)"
               + (f" ({', '.join(a['focus_rules'][:6])})" if a["focus_rules"] else ""))
    out += _lines("outline removed without a :focus-visible replacement in the same rule", a["outline_none"])
    out.append(f"Page text / background: {a['page_colors'][0]} on {a['page_colors'][1]}")
    out += _lines("Text and background set in the same rule, below WCAG AA 4.5:1 (3:1 is enough for text of 24 px,"
                  " or 18.7 px bold)", a["low_contrast"])
    out += _lines("Text colours below 4.5:1 against the page background (fails only if the element really sits on"
                  " it: check its parents in the code)", a["loose_contrast"])
    out += _lines("Text smaller than 16 px", a["small_text"])
    out += _lines("Fixed widths above 390 px outside a min-width media query (horizontal scroll on a phone)", a["wide"])
    out += _lines("Images without alt", a["img_no_alt"])
    return out


def report(html: str) -> str:
    """The report on one page (eng-landing)."""
    return "\n".join(_page_report(analyse(html)))


def _tailwind_config(js: str) -> str:
    m = re.search(r"tailwind\.config\s*=\s*(\{.*\})", js, re.S)
    return m.group(1) if m else ""


def compare_report(before: str, after: str) -> str:
    """The report on a migrated page compared with the page it comes from (eng-tailwind)."""
    a, b = analyse(before), analyse(after)
    out = ["Migrated page:"] + [f"  {x}" for x in _page_report(b)]
    words_a, words_b = " ".join(a["texts"]).split(), " ".join(b["texts"]).split()
    ratio = difflib.SequenceMatcher(None, words_a, words_b, autojunk=False).ratio()
    out.append(f"Visible text identical to the previous page: {round(ratio * 100)} % of the words")
    lost = [x for x in a["texts"] if x not in b["texts"]]
    added = [x for x in b["texts"] if x not in a["texts"]]
    out += _lines("Texts of the previous page missing or changed", [_short(x) for x in lost])
    out += _lines("Texts that are new in the migrated page", [_short(x) for x in added])
    shape = lambda o: [re.sub(r"^<(\w+).*>$", r"<\1>", x) for x in o]  # noqa: E731 — classes change with Tailwind
    same = shape(a["outline"]) == shape(b["outline"])
    out.append("Headings and landmarks: " + ("same tags, headings and order as the previous page" if same
                                             else "DIFFERENT from the previous page (compare the two lists)"))
    if not same:
        out += ["Previous page:"] + [f"  {x}" for x in a["outline"][:60]]
    norm = lambda s: re.sub(r"\s+", " ", s).strip()  # noqa: E731
    js_a = [norm(s) for s in a["js"].split("\n;\n") if s.strip()]
    js_b = [norm(s) for s in b["js"].split("\n;\n") if s.strip() and "tailwind.config" not in s]
    out.append("Script (tailwind.config left aside): " + ("unchanged" if js_a == js_b else "CHANGED"))
    out += _lines("Ids of the previous page missing", sorted(a["ids"] - b["ids"]))
    cfg = _tailwind_config(b["js"])
    cdn = [x for x in b["external"] if "cdn.tailwindcss.com" in x]
    others = [x for x in b["external"] if "cdn.tailwindcss.com" not in x]
    out.append(f"Tailwind CDN script: {'yes' if cdn else 'NO'} · other external resources: {', '.join(others) or 'none'}")
    out.append("tailwind.config: " + (f"found; declares #1F3F6E: {'yes' if '1f3f6e' in cfg.lower() else 'NO'}, "
                                      f"#4A86C5: {'yes' if '4a86c5' in cfg.lower() else 'NO'}" if cfg else "NOT FOUND"))
    style = "\n".join(b["styles"])
    out.append(f"<style> left: {len(b['styles'])} tag(s), {len(_rules(style))} rule(s)"
               + (f" ({', '.join(s for _, s, _ in _rules(style)[:8])})" if style.strip() else "")
               + f" · @apply: {'FOUND' if '@apply' in style else 'none'}")
    orphans = sorted((a["css_classes"] & b["classes"]) - b["css_classes"] - b["js_classes"])
    out += _lines("Classes of the old CSS still in the markup, defined nowhere now and not used by the script"
                  " (orphans)", orphans)
    prefixes = sorted({c.split(":")[0] for c in b["classes"] if re.match(r"(sm|md|lg|xl|2xl):", c)})
    focus = sorted(c for c in b["classes"] if re.match(r"(\w+:)*focus(-visible|-within)?:", c))
    out.append(f"Tailwind focus utilities: {len(focus)}" + (f" ({', '.join(focus[:8])})" if focus else ""))
    out.append(f"Breakpoints: previous page {'; '.join(a['media']) or 'none'} · Tailwind prefixes used: "
               f"{', '.join(prefixes) or 'none'}")
    return "\n".join(out)


_PAPER = {"a5": (148, 210), "a4": (210, 297), "letter": (216, 279)}  # mm, portrait
_TO_MM = {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72, "px": 25.4 / 96}


def _mm(value: str) -> float | None:
    m = re.fullmatch(r"\s*([\d.]+)(mm|cm|in|pt|px)\s*(!important)?\s*", value.lower())
    return float(m.group(1)) * _TO_MM[m.group(2)] if m else None


def print_report(html: str) -> str:
    """The report on a page made to be printed (mkt-flyer A5, sales-invoice A4): the page report, then the print
    settings. Whether it really fits on one page needs a rendering: the judge estimates it from the code."""
    a = analyse(html)
    css = re.sub(r"/\*.*?\*/", "", "\n".join(a["styles"]), flags=re.S)
    out = _page_report(a) + ["Print:"]
    pages = re.findall(r"@page[^{]*\{([^{}]*)\}", css)
    paper = None
    if not pages:
        out.append("  @page: NONE (paper size and margins left to the browser)")
    for block in pages:
        d = _decls(block)
        size = d.get("size", "")
        paper = next((v for k, v in _PAPER.items() if re.search(rf"\b{k}\b", size.lower())), paper)
        if not paper and len(dims := [_mm(x) for x in size.split()[:2]]) == 2 and all(dims):
            paper = tuple(dims)
        out.append(f"  @page: size {size or 'NOT SET'}; margin {d.get('margin', 'NOT SET')}")
    if paper and "landscape" in " ".join(pages).lower():
        paper = (paper[1], paper[0])
    small, big = [], []
    for media, sel, block in _rules(css):
        d = _decls(block)
        if "font-size" in d and (mm := _mm(d["font-size"])) is not None and mm / _TO_MM["pt"] < 10 - 1e-6:
            small.append(f"{sel}: font-size {d['font-size']} (~{mm / _TO_MM['pt']:.1f} pt)")
        for prop, i in (("width", 0), ("min-width", 0), ("height", 1), ("min-height", 1)):
            if paper and prop in d and (mm := _mm(d[prop])) is not None and mm > paper[i] + 0.5:
                big.append(f"{sel}: {prop} {d[prop]} (~{mm:.0f} mm) > paper {paper[i]:g} mm")
    if paper:
        out.append(f"  Paper: {paper[0]:g} x {paper[1]:g} mm")
    out += [f"  {x}" for x in _lines("Text under 10 pt (print)", small)]
    out += [f"  {x}" for x in _lines("Boxes larger than the paper (overflow or a second page)", big)]
    out.append(f"  @media print rules: {sum(1 for m, _, _ in _rules(css) if 'print' in m)}; "
               f"page breaks set: {'yes' if re.search(r'(page|break)-(break-)?(before|after|inside)', css) else 'no'}")
    return "\n".join(out)


def inspection(kind: str, run: dict, previous: dict | None) -> str:
    """The report given to the judge for one answer. kind = `inspect` in prompts/evaluation.yaml."""
    files = lambda r: (json.loads(r.get("files_json") or "{}") or {}).get("files") or {}  # noqa: E731
    html = page_html(run.get("response") or "", files(run))
    if not html:
        return "The app found no HTML page in the answer (no <html>...</html> in the reply, no .html file)."
    if kind == "compare":
        before = page_html(previous.get("response") or "", files(previous)) if previous else None
        if before:
            return compare_report(before, html)
        return "Previous page not found: report on the migrated page alone.\n" + report(html)
    if kind == "print":
        return print_report(html)
    return report(html)
