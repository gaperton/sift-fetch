"""Browser-escalation heuristics: is a plain-HTTP result good enough, or does the page need a real
browser? Also exposes the anti-bot checks shared with browser.py."""
import re as _re

from lxml import etree as _etree
from lxml import html as _html

from ..config import FAST_MIN_CHARS as _FAST_MIN_CHARS
from .antibot import (CHALLENGE_TEXT as _CHALLENGE_TEXT, CHALLENGE_TITLES as _CHALLENGE_TITLES,
                      HARD_BLOCK_HTML as _HARD_BLOCK_HTML, HARD_BLOCK_TEXT as _HARD_BLOCK_TEXT)

__all__ = ("needs_browser", "prose_len", "is_challenge_text", "hard_block_marker")

_BOT_MARKERS = _CHALLENGE_TITLES + _CHALLENGE_TEXT + (
    "are you a robot", "are you a human", "unusual activity", "unusual traffic", "access denied",
    "captcha", "bot detection", "request blocked", "pardon our interruption")
_JS_MARKERS = ("enable javascript", "requires javascript", "javascript is required",
               "javascript is disabled", "turn on javascript", "javascript must be enabled")
_CONSENT_MARKERS = ("cookie", "consent", "privacy policy", "accept all", "your privacy")
_SPA_MARKERS = ("__NEXT_DATA__", 'id="__next"', "__NUXT__", 'id="__nuxt"', 'id="root"', 'id="app"',
                "data-reactroot", "ng-version=", "__APOLLO_STATE__", "__INITIAL_STATE__",
                "data-server-rendered", 'id="___gatsby"', "__remixContext", "data-sveltekit")
# Elements client-side frameworks render into. Empty in the static HTML -> the page is drawn by JS;
# filled -> server-side rendered (the framework markers above are on SSR pages too).
_MOUNT_XPATH = ('//*[@id="root" or @id="app" or @id="__next" or @id="__nuxt" or @id="___gatsby" '
                'or @id="svelte" or @id="q-app" or @data-reactroot or @ng-version]|//app-root')
_MOUNT_TEXT = ".//text()[not(ancestor::script or ancestor::style or ancestor::noscript or ancestor::template)]"
_MOUNT_FILLED = 200  # chars of text inside a mount point that count as server-rendered
# JavaScript leaking into extracted text (inline <script>-like content outside code blocks).
_SCRIPT_JUNK = _re.compile(r"window\.(?:\\?_){2}|self\.__next_f|\(function\s*\(\s*\)\s*\{"
                           r"|document\.(?:currentScript|cookie\s*=)")
_CODE = _re.compile(r"```.*?```|`[^`\n]*`", _re.S)
_LINK = _re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_IMG = _re.compile(r"!\[[^\]]*\]\([^)]*\)")


def prose_len(md):
    """Characters of real text: headings, menu items and list/table stubs don't count. A line that
    is one big link counts when its anchor is a sentence (news front page teasers: headline + lede)."""
    n = 0
    for line in md.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        line = _IMG.sub("", line)
        plain = _LINK.sub("", line).strip(" -*|>")
        text = _LINK.sub(r"\1", line).strip(" -*|>")
        if len(plain) >= 25 or (len(text) >= 40 and len(text.split()) >= 6):
            n += len(text)
    return n


def _mount_state(html):
    """"empty" if the page has a framework mount point with (almost) no text in it, "filled" if one
    holds server-rendered text, None when there is no mount point."""
    try:
        nodes = _html.fromstring(html).xpath(_MOUNT_XPATH)
    except (ValueError, _etree.ParserError):
        return None
    if not nodes:
        return None
    filled = any(len("".join(n.xpath(_MOUNT_TEXT)).strip()) >= _MOUNT_FILLED for n in nodes)
    return "filled" if filled else "empty"


def is_challenge_text(head):
    return any(t in head for t in _CHALLENGE_TITLES + _CHALLENGE_TEXT)


def hard_block_marker(head, html):
    for m in _HARD_BLOCK_TEXT:
        if m in head:
            return m
    for m in _HARD_BLOCK_HTML:
        if m in html:
            return m
    return None


def needs_browser(html, md, full):
    """Why a plain-HTTP result is not good enough, or None if it is."""
    title = _re.search(r"<title[^>]*>(.*?)</title>", html[:20000], _re.S | _re.I)
    head = ((title.group(1) if title else "") + " " + full[:2000]).lower()
    prose = prose_len(md)
    if prose < 3000 and any(m in head for m in _BOT_MARKERS):
        return "anti-bot page"
    if prose < 2000 and any(m in head for m in _JS_MARKERS):
        return "needs javascript"
    # Lots of short-line content (listings, tables) is still content; link-only lines are not.
    long_md = sum(len(ln) for ln in md.splitlines()
                  if len(_LINK.sub("", ln).strip(" -*|>")) >= 3) >= 5000
    mount = _mount_state(html) if prose < 3000 else None
    if mount == "empty":
        return f"empty JS mount point ({prose} chars of prose)"
    if prose < _FAST_MIN_CHARS and not long_md:
        return f"too little text ({prose} chars of prose)"
    # Framework markers without a server-rendered mount point: probably a JS app showing a shell.
    if prose < 3000 and not long_md and mount != "filled" and any(m in html for m in _SPA_MARKERS):
        return f"JS app shell ({prose} chars of prose)"
    if len(_SCRIPT_JUNK.findall(_CODE.sub("", md))) >= 3:
        return "script code in extracted text"
    if prose < 1500 and sum(m in md.lower() for m in _CONSENT_MARKERS) >= 2:
        return "consent wall"
    return None
