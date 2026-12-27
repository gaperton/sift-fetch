"""The MinerU worker's process handling, with a stand-in worker (no MinerU, no models)."""
import sys
import time

import pytest

from sift_fetch.pdf.mineru_worker import MinerUTimeout, Worker

# Speaks the worker protocol: b"crash" exits mid-job, b"fail" is a MinerU error, b"print" writes to
# stdout the way MinerU's libraries do, b"hang" never answers, b"slow" takes 0.6 s; anything else is
# echoed back as the Markdown.
FAKE = """
import os, sys, time
from sift_fetch.pdf.mineru_worker import _recv, _send
replies = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)
while True:
    try:
        job = _recv(sys.stdin.buffer)
    except EOFError:
        break
    if job["pdf"] == b"crash":
        os._exit(3)
    if job["pdf"] == b"hang":
        time.sleep(600)
    if job["pdf"] == b"slow":
        time.sleep(0.6)
    if job["pdf"] == b"print":
        print("progress 50%", flush=True)
    if job["pdf"] == b"fail":
        _send(replies, ("error", "ValueError: bad pdf"))
    else:
        _send(replies, ("ok", job["pdf"].decode() + " " + job["ocr_mode"], 1))
"""
KW = {"tier": "standard", "ocr_mode": "txt", "vlm": "mlx"}


@pytest.fixture
def worker():
    w = Worker(cmd=[sys.executable, "-c", FAKE])
    yield w
    w.stop()


def test_worker_stays_warm(worker):
    assert worker.parse(b"one", **KW) == ("one txt", 1, False)
    assert worker.parse(b"two", **KW) == ("two txt", 1, True)


def test_stdout_noise_does_not_break_replies(worker):
    assert worker.parse(b"print", **KW)[0] == "print txt"


def test_mineru_error_keeps_the_worker(worker):
    with pytest.raises(RuntimeError, match="bad pdf"):
        worker.parse(b"fail", **KW)
    assert worker.parse(b"next", **KW)[2] is True


def test_crash_raises_and_the_next_call_restarts(worker):
    with pytest.raises(RuntimeError, match="exited with 3"):
        worker.parse(b"crash", **KW)
    assert not worker.alive()
    assert worker.parse(b"again", **KW) == ("again txt", 1, False)


def test_idle_worker_exits():
    w = Worker(idle=0.2, cmd=[sys.executable, "-c", FAKE])
    try:
        w.parse(b"x", **KW)
        deadline = time.monotonic() + 3
        while w.alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not w.alive()
        assert w.parse(b"y", **KW)[2] is False
    finally:
        w.stop()


def test_watchdog_kills_a_hung_parse(worker):
    worker.parse(b"warm", **KW)
    started = time.monotonic()
    with pytest.raises(MinerUTimeout):
        worker.parse(b"hang", timeout=0.3, **KW)
    assert time.monotonic() - started < 5
    assert not worker.alive()
    assert worker.parse(b"after", timeout=5, **KW) == ("after txt", 1, False)


def test_start_grace_only_for_the_parse_that_starts_the_worker():
    w = Worker(start_grace=2.0, cmd=[sys.executable, "-c", FAKE])
    try:
        assert w.parse(b"slow", timeout=0.3, **KW)[0] == "slow txt"  # cold: 0.3 + 2.0 s
        with pytest.raises(MinerUTimeout):
            w.parse(b"slow", timeout=0.3, **KW)  # warm: 0.3 s
    finally:
        w.stop()


def test_weights_load_in_one_thread():
    # transformers' 4-thread weight loading can deadlock in safetensors (config.py); the worker
    # inherits the service's environment.
    import os

    import sift_fetch.config  # noqa: F401

    assert os.environ.get("HF_DEACTIVATE_ASYNC_LOAD")
