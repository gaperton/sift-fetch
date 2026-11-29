"""Is a plain-HTTP result good enough, or does the page need a real browser?"""
import re

import lxml.etree
import lxml.html

from .config import FAST_MIN_CHARS

CHALLENGE_TITLES = ("just a moment", "attention required", "checking your browser",
                    "please wait", "один момент")
CHALLENGE_TEXT = ("performing security verification", "verify you are human", "verifying you are human",
                  "checking your browser", "checking if the site connection is secure",
                  "verification successful", "enable javascript and cookies to continue",
                  "please complete the security check", "ddos protection by")
# Block pages that never resolve by themselves (captcha walls, WAF denials): give up at once.
HARD_BLOCK_TEXT = ("you have been blocked", "access denied", "access to this page has been denied",
                   "press & hold", "press and hold", "your request has been blocked",
                   "request unsuccessful. incapsula", "you don't have permission to access")
HARD_BLOCK_HTML = ("captcha-delivery.com", "px-captcha", "perimeterx", "_incapsula_resource")
BOT_MARKERS = CHALLENGE_TITLES + CHALLENGE_TEXT + (
    "are you a robot", "are you a human", "unusual activity", "unusual traffic", "access denied",
    "captcha", "bot detection", "request blocked", "pardon our interruption")
JS_MARKERS = ("enable javascript", "requires javascript", "javascript is required",
              "javascript is disabled", "turn on javascript", "javascript must be enabled")
CONSENT_MARKERS = ("cookie", "consent", "privacy policy", "accept all", "your privacy")
SPA_MARKERS = ("__NEXT_DATA__", 'id="__next"', "__NUXT__", 'id="__nuxt"', 'id="root"', 'id="app"',
               "data-reactroot", "ng-version=", "__APOLLO_STATE__", "__INITIAL_STATE__",
               "data-server-rendered", 'id="___gatsby"', "__remixContext", "data-sveltekit")
# Elements client-side frameworks render into. Empty in the static HTML -> the page is drawn by JS;
# filled -> server-side rendered (the framework markers above are on SSR pages too).
MOUNT_XPATH = ('//*[@id="root" or @id="app" or @id="__next" or @id="__nuxt" or @id="___gatsby" '
               'or @id="svelte" or @id="q-app" or @data-reactroot or @ng-version]|//app-root')
MOUNT_TEXT = ".//text()[not(ancestor::script or ancestor::style or ancestor::noscript or ancestor::template)]"
MOUNT_FILLED = 200  # chars of text inside a mount point that count as server-rendered
# JavaScript leaking into extracted text (inline <script>-like content outside code blocks).
SCRIPT_JUNK = re.compile(r"window\.(?:\\?_){2}|self\.__next_f|\(function\s*\(\s*\)\s*\{"
                         r"|document\.(?:currentScript|cookie\s*=)")
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_IMG = re.compile(r"!\[[^\]]*\]\([^)]*\)")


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


def mount_state(html):
    """"empty" if the page has a framework mount point with (almost) no text in it, "filled" if one
    holds server-rendered text, None when there is no mount point."""
    try:
        nodes = lxml.html.fromstring(html).xpath(MOUNT_XPATH)
    except (ValueError, lxml.etree.ParserError):
        return None
    if not nodes:
        return None
    filled = any(len("".join(n.xpath(MOUNT_TEXT)).strip()) >= MOUNT_FILLED for n in nodes)
    return "filled" if filled else "empty"


def needs_browser(html, md, full):
    """Why a plain-HTTP result is not good enough, or None if it is."""
    title = re.search(r"<title[^>]*>(.*?)</title>", html[:20000], re.S | re.I)
    head = ((title.group(1) if title else "") + " " + full[:2000]).lower()
    prose = prose_len(md)
    if prose < 3000 and any(m in head for m in BOT_MARKERS):
        return "anti-bot page"
    if prose < 2000 and any(m in head for m in JS_MARKERS):
        return "needs javascript"
    # Lots of short-line content (listings, tables) is still content; link-only lines are not.
    long_md = sum(len(ln) for ln in md.splitlines()
                  if len(_LINK.sub("", ln).strip(" -*|>")) >= 3) >= 5000
    mount = mount_state(html) if prose < 3000 else None
    if mount == "empty":
        return f"empty JS mount point ({prose} chars of prose)"
    if prose < FAST_MIN_CHARS and not long_md:
        return f"too little text ({prose} chars of prose)"
    # Framework markers without a server-rendered mount point: probably a JS app showing a shell.
    if prose < 3000 and not long_md and mount != "filled" and any(m in html for m in SPA_MARKERS):
        return f"JS app shell ({prose} chars of prose)"
    if len(SCRIPT_JUNK.findall(_CODE.sub("", md))) >= 3:
        return "script code in extracted text"
    if prose < 1500 and sum(m in md.lower() for m in CONSENT_MARKERS) >= 2:
        return "consent wall"
    return None
