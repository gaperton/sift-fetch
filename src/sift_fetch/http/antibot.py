"""Anti-bot markers and checks shared by the browser path and the browser-escalation heuristics."""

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


def is_challenge_text(head):
    """Return whether page title or text contains an anti-bot challenge phrase."""
    return any(t in head for t in CHALLENGE_TITLES + CHALLENGE_TEXT)


def hard_block_marker(head, html):
    """Return the first hard-block marker found in the page head or HTML, or None."""
    for m in HARD_BLOCK_TEXT:
        if m in head:
            return m
    for m in HARD_BLOCK_HTML:
        if m in html:
            return m
    return None
