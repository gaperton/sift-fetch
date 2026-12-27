"""Download the regression datasets at pinned commits, verifying every file.

    python bench/data/fetch.py            # all three
    python bench/data/fetch.py wmb        # one

wcxb -> bench/data/wcxb/  (Hugging Face; test split: html/<id>.html, ground-truth/<id>.json, LICENSE, README.md)
wmb  -> bench/data/wmb/WebMainBench_545.jsonl  (Hugging Face)
snap -> bench/data/snapshots/  (GitHub gaperton/sift-fetch-tests; SHA-256 of each file in snapshots.sha256)
Files already present with the right hash are skipped. Standard library only, no token needed.
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
HF = "https://huggingface.co"
UA = {"User-Agent": "sift-fetch-bench/1"}

WCXB_REPO = "murrough-foley/web-content-extraction-benchmark"
WCXB_REV = "be72432cfa012ac918af47010bf106a2801afeef"
WCXB_FILES = re.compile(r"^(test/(html/[\w.-]+\.html|ground-truth/[\w.-]+\.json)|LICENSE|README\.md)$")
WCXB_PAGES = 511

WMB_REPO = "opendatalab/WebMainBench"
WMB_REV = "5da0972e9b58d0c7891ae75053ced97c268f52e3"
WMB_FILE = "WebMainBench_545.jsonl"
WMB_SHA256 = "0efaa4b49a45e320a27fe6e5a0b6aad5b57259fc3321ac3448519cacc74c537e"


SNAP_REPO = "gaperton/sift-fetch-tests"
SNAP_REV = "2831cc6a1bc83876173805d722f77acc27df552f"
SNAP_SUMS = os.path.join(HERE, "snapshots.sha256")


def get(url, timeout=120):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)


def git_blob_sha1(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def matches(path, entry):
    """Local file equals the repo file: sha256 for LFS files, git blob sha1 otherwise."""
    if not os.path.exists(path):
        return False
    data = open(path, "rb").read()
    if entry.get("lfs"):
        return hashlib.sha256(data).hexdigest() == entry["lfs"]["oid"]
    return git_blob_sha1(data) == entry["oid"]


def download(url, dest, check, attempts=4):
    """url -> dest via dest.part; check(data) must hold or nothing is written. Retries on network errors
    (the Hub stalls now and then)."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    data = b""
    for i in range(attempts):
        try:
            with get(url, 60) as r:
                data = r.read()
            break
        except OSError as e:  # URLError, timeouts, resets
            if i == attempts - 1:
                raise
            print(f"  retry {i + 1} ({type(e).__name__}): {url.rsplit('/', 1)[1]}", flush=True)
            time.sleep(2 * (i + 1))
    if not check(data):
        raise RuntimeError(f"hash mismatch: {url}")
    with open(dest + ".part", "wb") as f:
        f.write(data)
    os.replace(dest + ".part", dest)


def hf_tree(repo, rev):
    """All files of a dataset repo at a revision (the listing is paginated)."""
    url = f"{HF}/api/datasets/{repo}/tree/{rev}?recursive=true&expand=false&limit=1000"
    files = []
    while url:
        with get(url, 60) as r:
            files += [x for x in json.load(r) if x["type"] == "file"]
            nxt = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("Link") or "")
        url = nxt.group(1) if nxt else None
    return files


def fetch_wcxb():
    root = os.path.join(HERE, "wcxb")
    files = [x for x in hf_tree(WCXB_REPO, WCXB_REV) if WCXB_FILES.match(x["path"])]
    pages = sum(x["path"].startswith("test/html/") for x in files)
    if pages != WCXB_PAGES:
        raise RuntimeError(f"wcxb: expected {WCXB_PAGES} pages at {WCXB_REV[:7]}, the listing has {pages}")

    def one(x):
        dest = os.path.join(root, x["path"].removeprefix("test/"))
        if matches(dest, x):
            return 0
        check = ((lambda d: hashlib.sha256(d).hexdigest() == x["lfs"]["oid"]) if x.get("lfs")
                 else (lambda d: git_blob_sha1(d) == x["oid"]))
        download(f"{HF}/datasets/{WCXB_REPO}/resolve/{WCXB_REV}/{x['path']}", dest, check)
        return 1

    with ThreadPoolExecutor(8) as pool:
        got = sum(pool.map(one, files))
    print(f"wcxb: {len(files)} files ({pages} pages) in {root}, {got} downloaded, all verified")


def fetch_wmb():
    dest = os.path.join(HERE, "wmb", WMB_FILE)
    sha = lambda d: hashlib.sha256(d).hexdigest() == WMB_SHA256
    if os.path.exists(dest) and sha(open(dest, "rb").read()):
        print(f"wmb: {dest} present, verified")
        return
    print("wmb: downloading 109 MB...", flush=True)
    download(f"{HF}/datasets/{WMB_REPO}/resolve/{WMB_REV}/{WMB_FILE}", dest, sha)
    print(f"wmb: {dest}, verified")


def fetch_snap():
    """The 42 saved pages and their manifest, from a separate repository: they are kept out of the
    sift-fetch repository so the Hermes plugin installs small (and the plugin scanner does not read
    third-party pages as plugin code)."""
    root = os.path.join(HERE, "snapshots")
    with open(SNAP_SUMS) as f:
        sums = {parts[1]: parts[0] for line in f if (parts := line.split())}
    sha = lambda want: (lambda d: hashlib.sha256(d).hexdigest() == want)

    def one(item):
        name, want = item
        dest = os.path.join(root, name)
        if os.path.exists(dest) and sha(want)(open(dest, "rb").read()):
            return 0
        download(f"https://raw.githubusercontent.com/{SNAP_REPO}/{SNAP_REV}/snapshots/{name}", dest, sha(want))
        return 1

    with ThreadPoolExecutor(8) as pool:
        got = sum(pool.map(one, sorted(sums.items())))
    print(f"snap: {len(sums)} files in {root}, {got} downloaded, all verified")


if __name__ == "__main__":
    want = sys.argv[1:] or ["wcxb", "wmb", "snap"]
    for name in want:
        {"wcxb": fetch_wcxb, "wmb": fetch_wmb, "snap": fetch_snap}[name]()
