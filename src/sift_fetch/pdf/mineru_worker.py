"""MinerU in a long-lived worker process, so its models stay loaded between PDFs.

The worker starts on the first PDF that needs MinerU. It stops after ``PDF_MINERU_IDLE`` seconds
without one, because its models take several GB that the HTML path does not need, and it stops with
the service. It is a separate process, not a thread in the service: a MinerU crash (MLX, ONNX
Runtime, torch) cannot take the HTML path down, a hung parse can be killed, and MinerU's global
settings (logging, torch threads, the MPS device) stay out of htmlsift's and Pulpie's process.

It is started with ``python -m sift_fetch.pdf.mineru_worker``, not with multiprocessing's spawn. Spawn
re-imports the parent's main module (``sift_fetch.server``: torch, FastAPI, Playwright) in the
worker, and again in every page render worker MinerU spawns itself.

A watchdog kills the worker when a parse runs far past what MinerU needs: on Dec 3, 2026 a MinerU
process deadlocked on an olmOCR page it parses in 3 s (main thread on a Python lock, another in a
Rust one-time initialisation) and sat for two hours, holding every later PDF behind it.

Protocol: length-prefixed pickles over the worker's stdin and its original stdout. The worker points
fd 1 at stderr, so whatever MinerU prints goes to the service log, not into the replies. Pickle is
safe here because both ends are this module, in a process this one started.
"""
import atexit
import os
import pickle
import struct
import subprocess
import sys
import tempfile
import threading
import time

_HEADER = struct.Struct(">Q")
_CMD = [sys.executable, "-m", "sift_fetch.pdf.mineru_worker"]


class MinerUTimeout(TimeoutError):
    """MinerU gave no result within the watchdog's time; the worker was killed."""


def _send(stream, obj):
    blob = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(_HEADER.pack(len(blob)) + blob)
    stream.flush()


def _read(stream, n):
    buf = b""
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise EOFError
        buf += chunk
    return buf


def _recv(stream):
    (n,) = _HEADER.unpack(_read(stream, _HEADER.size))
    return pickle.loads(_read(stream, n))


class Worker:
    """The service's handle on the worker. One parse at a time: the models take GPU memory, and a
    second PDF waits for the first."""

    def __init__(self, idle=0.0, start_grace=0.0, cmd=None):
        self.idle = idle
        self.start_grace = start_grace  # added to a parse's timeout when that parse starts the worker
        self.cmd = cmd or _CMD
        self._proc = None
        self._lock = threading.Lock()
        self._timer = None
        self._last = 0.0
        atexit.register(self.stop)

    def alive(self):
        return self._proc is not None and self._proc.poll() is None

    def parse(self, data, *, tier, ocr_mode, vlm, page_range="", timeout=None):
        """PDF bytes -> (markdown, pages, warm). warm is False when this call started the worker
        (and so paid for its imports and model loading). Raises RuntimeError when MinerU fails or
        the worker dies, MinerUTimeout when it runs past timeout seconds (plus start_grace on a
        cold start); the next call starts a new worker."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            warm = self.alive()
            if not warm:
                self._start()
            proc, expired, watchdog = self._proc, threading.Event(), None
            assert proc is not None
            limit = 0.0
            if timeout:
                limit = timeout + (0 if warm else self.start_grace)

                def expire():
                    expired.set()
                    self._kill(proc)

                watchdog = threading.Timer(limit, expire)
                watchdog.daemon = True
                watchdog.start()
            try:
                _send(proc.stdin, {"pdf": data, "tier": tier, "ocr_mode": ocr_mode,
                                   "vlm": vlm, "pages": page_range})
                reply = _recv(proc.stdout)
            except (OSError, EOFError):
                code = self._kill(proc)
                if expired.is_set():
                    raise MinerUTimeout(f"MinerU gave no result in {limit:.0f} s; worker killed") from None
                raise RuntimeError(f"MinerU worker exited with {code}") from None
            finally:
                if watchdog is not None:
                    watchdog.cancel()
                self._last = time.monotonic()
                self._arm_timer()
        if reply[0] != "ok":
            raise RuntimeError(reply[1])
        return reply[1], reply[2], warm

    def stop(self):
        """Ask the worker to exit (EOF on its stdin) and kill it if it does not. Does not wait for a
        parse in progress: this is for shutdown and idle, not for draining."""
        if self._timer is not None:
            self._timer.cancel()
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
            proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self._kill(proc)

    def _start(self):
        env = dict(os.environ)
        # The same sift_fetch as the service, also when it runs from a source tree (bench scripts).
        src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env["PYTHONPATH"] = os.pathsep.join(p for p in (src, env.get("PYTHONPATH")) if p)
        self._proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      env=env, start_new_session=os.name == "posix")

    def _kill(self, proc=None):
        proc = proc if proc is not None else self._proc
        if proc is self._proc:
            self._proc = None
        if proc is None:
            return None
        if proc.poll() is None:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, 9)  # MinerU's own render workers too
                else:
                    proc.kill()
            except OSError:
                pass
        try:
            return proc.wait(5)
        except subprocess.TimeoutExpired:
            return None

    def _arm_timer(self):
        if self.idle > 0 and self.alive():
            self._timer = threading.Timer(self.idle, self._idle_stop)
            self._timer.daemon = True
            self._timer.start()

    def _idle_stop(self):
        if not self._lock.acquire(blocking=False):
            return  # a parse is running; it re-arms the timer when it ends
        try:
            if time.monotonic() - self._last >= self.idle * 0.99:
                self.stop()
        finally:
            self._lock.release()


def _serve():
    os.environ.setdefault("HF_DEACTIVATE_ASYNC_LOAD", "1")  # see config.py; for runs outside the service
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    jobs = sys.stdin.buffer
    from mineru.config import VlmConfig
    from mineru.parser import parse

    while True:
        try:
            job = _recv(jobs)
        except EOFError:
            return  # the service stopped us, or exited
        try:
            with tempfile.TemporaryDirectory(prefix="sift-pdf-") as tmp:
                path = os.path.join(tmp, "input.pdf")
                with open(path, "wb") as f:
                    f.write(job["pdf"])
                result = parse(path, tier=job["tier"], ocr_mode=job["ocr_mode"], image_analysis=False,
                               page_range=job["pages"], vlm_config=VlmConfig(engine=job["vlm"]))
                reply = ("ok", result.markdown(), len(result.pages))
        except Exception as e:
            reply = ("error", f"{type(e).__name__}: {e}"[:800])
        _send(replies, reply)


if __name__ == "__main__":
    _serve()
