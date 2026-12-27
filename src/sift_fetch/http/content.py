"""HTTP response decoding and HTML content-type sniffing."""


def decode(ctype, body):
    """Decode an HTTP response body using its declared charset, falling back to UTF-8."""
    charset = "utf-8"
    if "charset=" in ctype:
        charset = ctype.split("charset=")[-1].split(";")[0].strip().strip('"') or "utf-8"
    try:
        return body.decode(charset, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def is_html(ctype, text):
    """Determine whether a content type and decoded body represent HTML."""
    return "html" in ctype or (("xml" in ctype or not ctype) and "<html" in text[:2000].lower())
