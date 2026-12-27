"""HTTP response decoding and HTML content-type sniffing."""


def decode(ctype, body):
    charset = "utf-8"
    if "charset=" in ctype:
        charset = ctype.split("charset=")[-1].split(";")[0].strip().strip('"') or "utf-8"
    try:
        return body.decode(charset, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def is_html(ctype, text):
    return "html" in ctype or (("xml" in ctype or not ctype) and "<html" in text[:2000].lower())
