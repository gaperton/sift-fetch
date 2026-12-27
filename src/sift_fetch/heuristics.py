"""Markdown-dependent browser-escalation checks applied after extraction."""
import re

from .config import FAST_MIN_CHARS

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


def needs_browser(md):
    """Why extracted Markdown needs the browser, or None if it is good enough."""
    prose = prose_len(md)
    long_md = sum(len(ln) for ln in md.splitlines()
                  if len(_LINK.sub("", ln).strip(" -*|>")) >= 3) >= 5000
    if prose < FAST_MIN_CHARS and not long_md:
        return f"too little text ({prose} chars of prose)"
    if len(SCRIPT_JUNK.findall(_CODE.sub("", md))) >= 3:
        return "script code in extracted text"
    return None
