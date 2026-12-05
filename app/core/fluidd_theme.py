#LICENSE
#
#Copyright (C) 2026 Printer Buddy <Sterling@dexabyte.ca>
#
#Originally created by: intensivecarebear80 on 2026-11-28
#
#for https://github.com/printer-buddy/printer-buddy
#
#SPDX-License-Identifier: AGPL-3.0-only
#
#Additional term (AGPL-3.0 section 7b, keep author credit): keep this header
#
#Additional term (AGPL-3.0 section 7c, mark changed versions): if you make any changes, you must include a CHANGELOG with all changes and their dates
"""Translate a Fluidd or Mainsail custom.css into a Printer Buddy theme.css.

Both are Vuetify apps, so their themes style Vuetify classes (.v-card, .v-btn, .v-app-bar...) that don't exist in
Printer Buddy. Each rule whose selector maps to a Printer Buddy part keeps its look-only properties; layout properties
and everything that doesn't map are dropped. @keyframes and @font-face are kept. url()s are handed to `want` so only
files from the printer's own config folder are used (the result still goes through main._theme_css)."""
from __future__ import annotations

import posixpath
import re

# Printer Buddy parts, as the selectors its stylesheets use
PANEL = ":is(#page, #home).bd :is(.pb-card, .bd-rail), .panel, .card"
HEAD = ":is(#page, #home).bd .pb-card > header"
TITLE = ".bd-top h1, :is(#page, #home).bd .pb-card > header .pb-title"
TOP = ".bd-top, .top"
RAIL = ":is(#page, #home).bd .bd-rail"
RAIL_BTN = ":is(#page, #home).bd .bd-rail button"
# every ordinary button: not the rail's, not a panel title strip's, not the cards that are buttons (spools, theme cards, panel library),
# not the sensor names in Thermals (buttons that look like labels)
BUTTON = "button:not(.bd-rail button, .pb-card > header button, .pb-mmu-gate, .pb-thmcard, .bd-libgrid button, .pb-tname)"
BTN_ON = ':is([aria-pressed="true"], [aria-current="true"], .on)'

LOOK = re.compile(r"^(-webkit-)?(background(-[a-z]+)*|backdrop-filter|border(-[a-z]+)*|box-shadow|color|opacity|filter|"
                  r"text-shadow|letter-spacing|font-family|font-weight|font-style|transition(-[a-z]+)*|animation(-[a-z]+)*|"
                  r"outline(-[a-z]+)*|fill|stroke)$")
PSEUDO = {"content", "position", "top", "left", "right", "bottom", "inset", "width", "height", "z-index", "pointer-events",
          "transform", "transform-origin", "will-change", "mix-blend-mode"}
BAD_VALUE = re.compile(r"[<>{}\\]|expression\(|javascript:|@import|image-set\(|-moz-binding|behavior\s*:", re.I)
URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^'"()\s]*))\s*\)""", re.I)
IMG = (".png", ".jpg", ".jpeg", ".gif", ".svg")
FONT = (".woff2", ".woff", ".ttf", ".otf")


def _skip_string(css: str, k: int) -> int:
    """Index just past the quoted string starting at css[k] (a backslash escapes the next character)."""
    q, k, n = css[k], k + 1, len(css)
    while k < n and css[k] != q:
        k += 2 if css[k] == "\\" else 1
    return k + 1


def _blocks(css: str):
    """Top-level (prelude, body) pairs, braces matched outside quoted strings; comments already gone."""
    i, n = 0, len(css)
    while i < n:
        j = i
        while j < n and css[j] != "{":
            j = _skip_string(css, j) if css[j] in "\"'" else j + 1
        if j >= n:
            return
        depth, k = 1, j + 1
        while k < n and depth:
            c = css[k]
            if c in "\"'":
                k = _skip_string(css, k)
                continue
            depth += {"{": 1, "}": -1}.get(c, 0)
            k += 1
        yield css[i:j].strip(), css[j + 1:k - 1]
        i = k


def _split(text: str, sep: str) -> list[str]:
    """text split on sep, but not inside quoted strings or brackets (url(a;b), "a;b", [x="a,b"], :not(a, b))."""
    out, depth, start, k, n = [], 0, 0, 0, len(text)
    while k < n:
        c = text[k]
        if c in "\"'":
            k = _skip_string(text, k)
            continue
        if c in "([":
            depth += 1
        elif c in ")]" and depth:
            depth -= 1
        elif c == sep and not depth:
            out.append(text[start:k])
            start = k + 1
        k += 1
    out.append(text[start:])
    return out


def _map_selector(sel: str) -> tuple[str, str] | None:
    """(Printer Buddy selector, kind) for one Fluidd/Mainsail selector, or None when it doesn't map."""
    s = re.sub(r"\s+", " ", sel.strip())
    s = re.sub(r"\[data-v-[0-9a-f]+\]", "", s)
    m = re.search(r"(::?(?:before|after))$", s)
    pseudo = m.group(1).replace("::", ":").replace(":", "::") if m else ""
    if pseudo:
        s = s[:m.start()].strip()
    state = ""
    for st in (":hover", ":focus-visible", ":focus", ":active", ":disabled"):
        if s.endswith(st):
            state, s = st, s[:-len(st)]
            break
    # drop the app wrappers and theme qualifiers Vuetify puts around everything
    s = re.sub(r"\.theme--(dark|light)", "", s)
    s = re.sub(r"^(?:\.fluidd|\.v-application|#app|\.v-main|\.v-main__wrap)(?=[ .#>]|$)\s*>?\s*", "", s).strip()
    s = re.sub(r"^(?:\.v-application|\.v-main|\.v-main__wrap)\s+", "", s).strip()
    if s == "html":
        return "html" + pseudo, "pseudo" if pseudo else "page"
    if s == "":   # the app wrapper itself: only its ::before / ::after overlays mean anything here
        return ("body" + pseudo, "pseudo") if pseudo else None
    if s in ("body", "#app"):
        return "body" + pseudo, "pseudo" if pseudo else "page"
    if s == ":root":
        return ":root", "root"
    if pseudo:
        return None
    pos = re.sub(r":not\([^)]*\)", "", s)   # classes the selector requires, not the ones it rules out
    if ".v-btn" in pos:
        if re.search(r"\.error\b|\.v-btn--icon(?![-\w])|\.v-btn--fab", pos):
            return None
        if re.search(r"\.v-btn--active|\.v-item--active", pos):
            return BUTTON + BTN_ON, "button"
        if "v-btn--disabled" in pos or state == ":disabled":
            return BUTTON.replace("button:not(", "button:disabled:not(", 1), "button"
        if state == ":hover":
            return BUTTON.replace("button:not(", "button:not(:disabled):hover:not(", 1), "button"
        if state in (":focus", ":focus-visible"):   # keyboard focus stays keyboard focus, not hover
            return BUTTON.replace("button:not(", "button:focus-visible:not(", 1), "button"
        if state == ":active":
            return BUTTON.replace("button:not(", "button:active:not(", 1), "button"
        return BUTTON, "button"
    if state:
        if ".v-navigation-drawer" in s and ".v-list-item" in s and state == ":hover":
            return RAIL_BTN + ":hover", "button"
        return None
    if re.search(r"\.v-toolbar__title|\.v-card__title|\.collapsable-card-title|\.card-heading", s):
        return TITLE, "title"
    if ".v-navigation-drawer" in s:
        if ".v-list-item--active" in s:
            return RAIL_BTN + '[aria-current="true"]', "button"
        return (RAIL, "panel") if s.endswith(("v-navigation-drawer", "v-navigation-drawer.v-sheet")) else None
    if re.search(r"\.v-app-bar|\.app-bar", s) or (".v-toolbar" in s and not re.search(r"\.panel|\.v-card|\.collapsable", s)):
        return (TOP, "panel") if re.search(r"\.(v-app-bar|v-toolbar|app-bar)(\.[\w-]+)*$", s) else None
    if re.search(r"\.panel|\.v-card|collapsable-card", s) and ".v-toolbar" in s:
        return (HEAD, "panel") if re.search(r"\.v-toolbar(\.[\w-]+)*$", s) else None
    if re.fullmatch(r"(\.v-sheet)?\.v-card|\.v-sheet|\.panel|\.v-expansion-panel|\.v-card\.v-sheet|\.collapsable-card", s):
        return PANEL, "panel"
    return None


def _decls(body: str, kind: str, urls) -> list[str]:
    out = []
    for d in _split(body, ";"):
        prop, _, val = d.partition(":")
        prop, val = prop.strip(), val.replace("!important", "").strip()
        p = prop.lower()
        if not prop or not val or BAD_VALUE.search(val):
            continue
        if p.startswith("--"):
            if kind not in ("root", "page"):
                continue
        elif not (LOOK.match(p) or (kind in ("pseudo", "frames-pseudo") and p in PSEUDO) or (kind == "button" and p == "transform")):
            continue
        if "url(" in val.lower():
            val = urls(val, IMG + FONT)
            if val is None:
                continue
        out.append(f"{prop}: {val} !important")
    return out


def translate(css: str, base: str, want) -> tuple[str, dict]:
    """theme.css text and a report {kept: {part: rules}, dropped: n}. want([config paths], kinds) -> [local file names],
    or None to refuse them all; it's only called for the files of declarations that are kept."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    report, dropped, out = {}, 0, []
    frames_raw: list[tuple[str, str]] = []   # @keyframes, emitted once we know what they animate
    used_by: dict[str, set[str]] = {}         # keyframes name -> kinds of rule that use it

    def resolve(u: str) -> str | None:
        """A url()'s path in the printer's config folder, or None when it points anywhere else."""
        if ".." in u.replace("\\", "/").split("/"):
            return None
        if re.match(r"^/?server/files/config/", u):
            p = re.sub(r"^/?server/files/config/", "", u)
        elif re.match(r"^[a-z]+:|^/|^#", u, re.I):
            return None
        else:
            p = posixpath.join(base, u)
        p = posixpath.normpath(p)
        return None if ".." in p.split("/") or p.startswith("/") else p

    def urls(val, kinds):
        """val with each url() pointing at a local file name, or None when one can't be used. want gets all of a
        declaration's files at once and takes all or none, so a declaration that's dropped never leaves a file queued."""
        paths = []

        def to(m):
            paths.append(resolve(next(g for g in m.groups() if g is not None).strip()))
            return f"url(\0{len(paths) - 1}\0)"
        val = URL.sub(to, val)
        if not paths or any(p is None or not p.lower().endswith(kinds) for p in paths):
            return None
        names = want(paths, kinds)
        if not names:
            return None
        return re.sub(r"url\(\0(\d+)\0\)", lambda m: f'url("{names[int(m.group(1))]}")', val)

    def animations(ds: list[str]) -> set[str]:
        names = set()
        for d in ds:
            prop, _, val = d.partition(":")
            if prop.strip().lower() in ("animation", "animation-name", "-webkit-animation", "-webkit-animation-name"):
                names.update(re.findall(r"[A-Za-z_][\w-]*", val.replace("!important", "")))
        return names

    for pre, body in _blocks(css):
        low = pre.lower()
        if low.startswith("@keyframes "):
            name = pre.split(None, 1)[1].strip()
            if re.fullmatch(r"[A-Za-z0-9_-]+", name):
                frames_raw.append((name, body))
            else:
                dropped += 1
            continue
        if low.startswith("@font-face"):
            fam = re.search(r"font-family\s*:\s*(['\"]?)([A-Za-z0-9 _-]{1,40})\1", body)
            src = re.search(r"src\s*:\s*([^;]+)", body)
            if fam and src:
                s = urls(src.group(1), FONT)
                if s:
                    out.append(f'@font-face {{ font-family: "{fam.group(2)}"; src: {s}; font-display: swap; }}')
                    report["fonts"] = report.get("fonts", 0) + 1
                    continue
            dropped += 1
            continue
        if low.startswith("@"):
            dropped += 1
            continue
        mapped = {}
        for sel in _split(pre, ","):
            hit = _map_selector(sel)
            if hit:
                mapped.setdefault(hit[1], []).append(hit[0])
        kept = False
        for kind, sels in mapped.items():
            ds = _decls(body, kind, urls)
            if not ds:
                continue
            out.append(f"{', '.join(dict.fromkeys(sels))} {{ {'; '.join(ds)}; }}")
            report[kind] = report.get(kind, 0) + 1
            for a in animations(ds):
                used_by.setdefault(a, set()).add(kind)
            kept = True
        if not kept:
            dropped += 1

    # keyframes last: one used only by ::before/::after overlays may move and size them (width, top, transform...);
    # one used by panels, buttons or the page may only change how they look, so an animation can't resize a panel
    for name, body in frames_raw:
        kinds = used_by.get(name)
        if not kinds:
            dropped += 1
            continue
        kind = "frames-pseudo" if kinds == {"pseudo"} else "frames"
        frames = []
        for sel, fb in _blocks(body):
            if re.fullmatch(r"(from|to|\d+(\.\d+)?%)(\s*,\s*(from|to|\d+(\.\d+)?%))*", sel.strip()):
                ds = [d.replace(" !important", "") for d in _decls(fb, kind, urls)]
                if ds:
                    frames.append(f"  {sel.strip()} {{ {'; '.join(ds)}; }}")
        if frames:
            out.append(f"@keyframes {name} {{\n" + "\n".join(frames) + "\n}")
            report["animations"] = report.get("animations", 0) + 1
        else:
            dropped += 1
    return "\n".join(out) + "\n", {"kept": report, "dropped": dropped}
