"""Settings (all from environment variables), logging and the shared error type."""
import logging
import os


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "sift-fetch")


HOST = os.environ.get("HOST", "127.0.0.1")                     # bind address (0.0.0.0 = all interfaces)
PORT = int(os.environ.get("PORT", "11237"))
API_KEY = os.environ.get("API_KEY", "")                         # empty = no inbound auth
MAX_URLS = int(os.environ.get("MAX_URLS", "20"))
CONCURRENCY = int(os.environ.get("CONCURRENCY", "8"))           # pages rendered in parallel
NAV_TIMEOUT = float(os.environ.get("NAV_TIMEOUT", "30"))        # s, page.goto / raw downloads
IDLE_WAIT = float(os.environ.get("IDLE_WAIT", "0.5"))           # s, extra wait for network idle (news sites never go idle)
CHALLENGE_WAIT = float(os.environ.get("CHALLENGE_WAIT", "8"))   # s, total anti-bot waiting per page
SETTLE_MAX = float(os.environ.get("SETTLE_MAX", "3"))           # s, max wait for a thin page's DOM to stop changing
RICH_CHARS = int(os.environ.get("RICH_CHARS", "1500"))          # visible text after first paint -> no scroll/wait
FIRST_SETTLE = float(os.environ.get("FIRST_SETTLE", "1"))       # s, max wait for first paint / quick hydration
URL_TIMEOUT = float(os.environ.get("URL_TIMEOUT", "60"))        # s, hard cap per URL
MIN_CHARS = int(os.environ.get("MIN_CHARS", "200"))             # below: the extractor "found nothing"
MAX_CHARS = int(os.environ.get("MAX_CHARS", "0"))               # 0 = no truncation
MAX_RAW_BYTES = int(os.environ.get("MAX_RAW_BYTES", str(30 * 1024 * 1024)))
IDLE_EXIT = float(os.environ.get("IDLE_EXIT", "0"))             # s without requests, then exit (0 = never)
ALLOW_PRIVATE = env_bool("ALLOW_PRIVATE")                       # allow LAN/loopback targets
CLEANUP = env_bool("CLEANUP", True)                             # strip cookie banners/modals
LOCALE = os.environ.get("LOCALE", "en-US")
FAST_PATH = env_bool("FAST_PATH", True)                         # try plain HTTP before the browser
FAST_TIMEOUT = float(os.environ.get("FAST_TIMEOUT", "8"))       # s, plain HTTP attempt
FAST_MIN_CHARS = int(os.environ.get("FAST_MIN_CHARS", "500"))   # less text than this -> browser
DOMAIN_MEMORY = env_bool("DOMAIN_MEMORY", True)                 # learn per host whether the browser helps
# JSON file to persist it across restarts; "" = in memory only
DOMAIN_MEMORY_FILE = os.environ.get("DOMAIN_MEMORY_FILE", os.path.join(_state_dir(), "domains.json"))
DOMAIN_TTL = float(os.environ.get("DOMAIN_TTL", "3"))           # days an observation stays valid
# htmlsift model: base (torch, GPU if available) | mini (int8 ONNX on CPU) | auto (base when torch is installed)
HTMLSIFT_MODE = os.environ.get("HTMLSIFT_MODE", "auto").lower()
HTMLSIFT_DEVICE = os.environ.get("HTMLSIFT_DEVICE") or None     # base only: cuda | mps | cpu (default: auto)
# Second model when htmlsift finds no main content (front pages, listings): "pulpie" (needs the
# pulpie package and torch) | "" (none: serve the page's visible text)
FALLBACK = os.environ.get("FALLBACK", "pulpie").lower()
PULPIE_MODEL = os.environ.get("PULPIE_MODEL", "orange-small")
PULPIE_DEVICE = os.environ.get("PULPIE_DEVICE") or None         # cuda | mps | cpu (default: auto)
# Apple GPU (mps) only: run Pulpie in fp16 (~2.7x faster than fp32; tested on 17 pages: 15 identical,
# 2 with one block of ~500-800 labeled differently). SDPA attention is used on mps either way.
PULPIE_MPS_FP16 = env_bool("PULPIE_MPS_FP16", True)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sift-fetch")
logging.getLogger("httpx").setLevel(logging.WARNING)  # no per-request INFO lines


class FetchError(Exception):
    """A definitive per-URL failure; the message ends up in metadata["error"]."""

    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status
