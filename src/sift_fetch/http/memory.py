"""Per-host memory of what the browser was worth. Search results keep coming from the same hosts,
so every time the browser runs, the cascade records whether it beat the plain-HTTP result:

  helps      the browser got clearly more text than HTTP (or HTTP had nothing usable)
  same       the browser got about the same as HTTP (the heuristics sent the page there needlessly)
  useless    the browser failed (anti-bot block, timeout) and the static result was served
  http_fails the plain-HTTP attempt itself failed (403/429/5xx/timeout) and the browser worked

and the next fetch from that host uses the last few outcomes (hint()):

  "http"       serve a usable HTTP result even if the heuristics want the browser
  "browser"    render even if the HTTP result passes the heuristics (unless it is long)
  "skip_http"  go straight to the browser: HTTP failed the last two times

Outcomes expire after DOMAIN_TTL days, so hosts that change get re-tested. Optional persistence
(DOMAIN_MEMORY_FILE): a JSON file rewritten at most every 30 s and on shutdown.
"""
import json
import os
import time
from urllib.parse import urlsplit

from ..config import DOMAIN_MEMORY, DOMAIN_MEMORY_FILE, DOMAIN_TTL, log

KEEP = 3            # outcomes kept per host
MAX_HOSTS = 50000   # oldest hosts dropped beyond this
SAVE_EVERY = 30     # s


def host_key(url):
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def browser_outcome(http_prose, browser_prose):
    """helps | same, from the prose of the HTTP result (None = nothing usable) and the browser's."""
    if http_prose is None:
        return "helps"
    return "helps" if browser_prose > max(1.5 * http_prose, http_prose + 1000) else "same"


class DomainMemory:
    def __init__(self, path=""):
        self.path = path
        self.hosts = {}  # host -> [[outcome, unix time], ...] newest last
        self.dirty_since = None
        if path and os.path.exists(path):
            try:
                with open(path) as f:
                    self.hosts = json.load(f)
                log.info("domain memory: %d hosts from %s", len(self.hosts), path)
            except (OSError, ValueError) as e:
                log.warning("domain memory: cannot read %s: %s", path, e)

    def _fresh(self, host):
        cutoff = time.time() - DOMAIN_TTL * 86400
        rows = [r for r in self.hosts.get(host, []) if r[1] >= cutoff]
        if rows:
            self.hosts[host] = rows
        else:
            self.hosts.pop(host, None)
        return rows

    def hint(self, url):
        if not DOMAIN_MEMORY:
            return None
        rows = [r[0] for r in self._fresh(host_key(url))]
        if len(rows) >= 2 and rows[-1] == rows[-2] == "http_fails":
            return "skip_http"
        helps = rows.count("helps")
        not_helps = rows.count("same") + rows.count("useless")
        if helps > not_helps:
            return "browser"
        if not_helps > helps:
            return "http"
        return None

    def record(self, url, outcome):
        if not DOMAIN_MEMORY:
            return
        host = host_key(url)
        rows = self._fresh(host)
        rows.append([outcome, int(time.time())])
        self.hosts.pop(host, None)  # re-insert: dict order = least recently updated first
        self.hosts[host] = rows[-KEEP:]
        while len(self.hosts) > MAX_HOSTS:
            self.hosts.pop(next(iter(self.hosts)))
        log.info("     %s :: domain memory %s -> %s", url, outcome, self.hint(url))
        if self.dirty_since is None:
            self.dirty_since = time.monotonic()
        if time.monotonic() - self.dirty_since >= SAVE_EVERY:
            self.save()

    def save(self):
        if not self.path or self.dirty_since is None:
            return
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(tmp, "w") as f:
                json.dump(self.hosts, f)
            os.replace(tmp, self.path)
            self.dirty_since = None
        except OSError as e:
            log.warning("domain memory: cannot write %s: %s", self.path, e)


memory = DomainMemory(DOMAIN_MEMORY_FILE)
