"""Raw-HTML browser-escalation checks: anti-bot, JS shell, consent wall, mount points."""
import re

from lxml import etree
from lxml import html as _html

from ..config import FAST_MIN_CHARS
from .antibot import CHALLENGE_TEXT, CHALLENGE_TITLES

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


def _mount_state(doc):
    try:
        nodes = doc.xpath(MOUNT_XPATH)
    except (ValueError, etree.ParserError):
        return None
    if not nodes:
        return None
    filled = any(len("".join(n.xpath(MOUNT_TEXT)).strip()) >= MOUNT_FILLED for n in nodes)
    return "filled" if filled else "empty"


def raw_needs_browser(html):
    """Reason to try the browser based on the raw HTTP HTML, or None if it looks usable."""
    try:
        doc = _html.fromstring(html)
    except (ValueError, etree.ParserError):
        return None
    title = re.search(r"<title[^>]*>(.*?)</title>", html[:20000], re.S | re.I)
    mount = _mount_state(doc)
    for bad in doc.xpath("//script|//style|//noscript|//template|//svg|//head"):
        bad.drop_tree()
    text = " ".join((doc.text_content() or "").split())
    n = len(text)
    head = ((title.group(1) if title else "") + " " + text[:2000]).lower()
    if n < 3000 and any(m in head for m in BOT_MARKERS):
        return "anti-bot page"
    if n < 2000 and any(m in head for m in JS_MARKERS):
        return "needs javascript"
    if mount == "empty":
        return f"empty JS mount point ({n} chars of text)"
    if n < FAST_MIN_CHARS:
        return f"too little text ({n} chars of text)"
    if n < 3000 and mount != "filled" and any(m in html for m in SPA_MARKERS):
        return f"JS app shell ({n} chars of text)"
    if n < 1500 and sum(m in text.lower() for m in CONSENT_MARKERS) >= 2:
        return "consent wall"
    return None
