"""The managed sift-fetch server.

The server (the sift_fetch package in this repository's src/) runs as a separate process, in its own
Python environment that Hermes's package manager builds from this repository's pyproject.toml and
uv.lock (pm.ensure_project_environment; the plugin declares python_runtime: external, so nothing
enters Hermes's environment). One server per Hermes profile, shared by every Hermes process of it,
bound to 127.0.0.1 with a random token, and stopped by the server itself after idle_minutes.

Setup ("prepare") is: build the environment (torch on GPU machines: a large download), then
`sift-fetch --prefetch`, which downloads the model weights and Playwright's Chromium. It runs on
`hermes sift-fetch setup`, or on the first web_extract as a detached `hermes sift-fetch setup` when
Hermes allows on-demand installs (security.allow_lazy_installs). Until it is done, extract calls
fail fast with a message (Hermes then falls back to its keyless extractors).

Files, in the plugin data dir (<hermes home>/plugin-data/sift-fetch/):
    prepared.json   the environment's Python and what it was built for
    setup.json      state of the last setup (running / done / failed + error)
    server.json     pid, port and token of the running server
    setup.log       output of background setups, prefetch.log of the last download step,
                    server.log the server's output
    domains.json    the server's per-host memory
    *.lock          cross-process locks (setup, launch)
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

PLUGIN = "sift-fetch"
ENV_NAME = "sift-fetch"  # pm environment name
ROOT = Path(__file__).resolve().parent.parent  # the plugin directory = the sift-fetch project
SRC = ROOT / "src"
FRONT_PAGE_MODELS = ("orange-small", "orange-base", "off")
APPLE_SILICON = sys.platform == "darwin" and platform.machine() == "arm64"

# Environment variables passed to the server; everything else in Hermes's environment (provider API
# keys among it) stays out of the child process.
PASS_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TZ",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
            "HF_HOME", "HF_HUB_CACHE", "HF_ENDPOINT", "HF_DEACTIVATE_ASYNC_LOAD",
            "XDG_CACHE_HOME", "PLAYWRIGHT_BROWSERS_PATH",
            "PDF_MINERU_TIER", "PDF_MINERU_VLM", "PDF_MINERU_OCR_MODE", "PDF_MAX_PAGES",
            "PDF_MINERU_MAX_PAGES", "PDF_MINERU_IDLE", "PDF_MINERU_WATCHDOG", "PDF_INSPECTOR_OCR", "PDFIUM_LIB_PATH",
            "ORT_DYLIB_PATH")


class NotReady(Exception):
    """The server cannot answer now; the message says why and what to do."""


# ---------------------------------------------------------------- settings

@dataclass(frozen=True)
class Settings:
    gpu: bool
    front_page_model: str  # orange-small | orange-base | off
    pdf_engine: str        # auto | inspector | mineru
    idle_minutes: int

    @classmethod
    def from_ctx(cls, ctx, accelerator: str | None = None) -> "Settings":
        acc = str(accelerator or ctx.get_config("accelerator", "auto")).strip().lower()
        model = str(ctx.get_config("front_page_model", "orange-small")).strip().lower()
        pdf_engine = str(ctx.get_config("pdf_engine", "auto")).strip().lower()
        try:
            idle = max(1, int(ctx.get_config("idle_minutes", 30)))
        except (TypeError, ValueError):
            idle = 30
        return cls(gpu=acc == "gpu" or (acc == "auto" and gpu_present()),
                   front_page_model=model if model in FRONT_PAGE_MODELS else "orange-small",
                   pdf_engine=pdf_engine if pdf_engine in ("auto", "inspector", "mineru") else "auto",
                   idle_minutes=idle)

    def mineru(self) -> bool:
        """Whether this setup installs MinerU: auto = only on a GPU (CPU keeps the small install)."""
        return self.pdf_engine == "mineru" or (self.pdf_engine == "auto" and self.gpu)

    def server_env(self) -> dict[str, str]:
        """sift-fetch configuration for this setup (see src/sift_fetch/config.py)."""
        pulpie = self.gpu and self.front_page_model != "off"
        engine = "inspector" if not self.mineru() else self.pdf_engine
        env = {"HTMLSIFT_MODE": "base" if self.gpu else "mini",
               "FALLBACK": "pulpie" if pulpie else "",
               "PULPIE_MODEL": self.front_page_model if pulpie else "orange-small",
               "PDF_ENGINE": engine}
        if self.mineru():
            # Apple Silicon runs the standard-tier VLM on MLX; other GPUs stay on basic/auto.
            env["PDF_MINERU_TIER"] = "standard" if APPLE_SILICON else "basic"
            env["PDF_MINERU_VLM"] = "mlx" if APPLE_SILICON else "auto"
        return env

    def fingerprint(self) -> str:
        """What a prepared environment must match: the locked dependencies and this setup."""
        h = hashlib.sha256()
        for name in ("pyproject.toml", "uv.lock"):
            h.update((ROOT / name).read_bytes())
        h.update(json.dumps(self.server_env(), sort_keys=True).encode())
        return h.hexdigest()[:16]


def gpu_present() -> bool:
    """A GPU the gpu extra can use: Apple silicon (MPS) or an NVIDIA driver (CUDA). No torch here:
    Hermes's own environment may not have it."""
    if sys.platform == "darwin":
        return platform.machine() == "arm64"
    return sys.platform.startswith("linux") and shutil.which("nvidia-smi") is not None


def supported() -> bool:
    return os.name == "posix"  # Windows: process and lock handling not done yet


# ---------------------------------------------------------------- files and locks

def data_dir() -> Path:
    from plugins.plugin_storage import plugin_data_dir
    return plugin_data_dir(PLUGIN)


def _read(name: str) -> dict | None:
    try:
        return json.loads((data_dir() / name).read_text())
    except (OSError, ValueError):
        return None


def _write(name: str, obj: dict) -> None:
    path = data_dir() / name
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    os.replace(tmp, path)


@contextlib.contextmanager
def _lock(name: str, blocking: bool = True):
    """Exclusive cross-process lock on <data dir>/<name>; yields False when non-blocking and held."""
    import fcntl
    with open(data_dir() / name, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ---------------------------------------------------------------- setup

def prepared(settings: Settings) -> dict | None:
    info = _read("prepared.json")
    if info and info.get("fingerprint") == settings.fingerprint() and Path(info.get("python", "")).is_file():
        return info
    return None


def setup_running() -> bool:
    with _lock("setup.lock", blocking=False) as got:
        return not got


def prepare(settings: Settings, echo=None) -> dict:
    """Build the environment and download models and Chromium. Blocking (minutes on first run);
    safe to call from several processes (the second one waits, then finds it done)."""
    say = echo or (lambda msg: None)
    with _lock("setup.lock"):
        info = prepared(settings)
        if info:
            say(f"already set up ({'GPU' if settings.gpu else 'CPU'}): {info['python']}")
            return info
        _write("setup.json", {"state": "running", "pid": os.getpid(), "started": time.time(),
                              "settings": asdict(settings)})
        try:
            import pm
            extras = tuple(name for name, on in (("gpu", settings.gpu), ("pdf", settings.mineru())) if on)
            say(f"building the Python environment ({'GPU' if settings.gpu else 'CPU'}"
                f"{': torch is a large download' if settings.gpu else ''}"
                f"{', MinerU PDF models' if settings.mineru() else ''}) ...")
            python = Path(pm.ensure_project_environment(ENV_NAME, ROOT, extras=extras, explicit=True))
            say("downloading model weights and Chromium ...")
            log = data_dir() / "prefetch.log"
            with open(log, "wb") as out:
                done = subprocess.run([str(python), "-m", "sift_fetch.server", "--prefetch"],
                                      env=_child_env(settings), cwd=data_dir(), stdin=subprocess.DEVNULL,
                                      stdout=out, stderr=subprocess.STDOUT)
            if done.returncode != 0:
                tail = log.read_text(errors="replace").strip().splitlines()[-5:]
                raise RuntimeError(f"prefetch failed (exit {done.returncode}); end of {log}:\n" + "\n".join(tail))
        except Exception as e:
            _write("setup.json", {"state": "failed", "error": str(e)[:2000], "finished": time.time()})
            raise
        info = {"python": str(python), "fingerprint": settings.fingerprint(), "settings": asdict(settings),
                "finished": time.time()}
        _write("prepared.json", info)
        _write("setup.json", {"state": "done", "finished": time.time()})
        say("set up.")
        return info


_background: threading.Thread | subprocess.Popen | None = None


def prepare_in_background(settings: Settings) -> None:
    """Start setup once: as a detached `hermes sift-fetch setup` (a one-shot `hermes chat -q` exits
    long before the downloads finish), or in a thread of this process when the hermes command is
    not on PATH. HERMES_HOME is passed on so the setup lands in this profile."""
    global _background
    if isinstance(_background, threading.Thread) and _background.is_alive():
        return
    if isinstance(_background, subprocess.Popen) and _background.poll() is None:
        return
    hermes = shutil.which("hermes")
    if hermes:
        from hermes_constants import get_hermes_home
        env = {**os.environ, "HERMES_HOME": str(get_hermes_home())}
        with open(data_dir() / "setup.log", "ab") as out:
            _background = subprocess.Popen(
                [hermes, "sift-fetch", "setup", "--accelerator", "gpu" if settings.gpu else "cpu"],
                env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True)
        return

    def run():
        with contextlib.suppress(Exception):  # recorded in setup.json
            prepare(settings)

    _background = threading.Thread(target=run, name="sift-fetch-setup", daemon=True)
    _background.start()


def _lazy_installs_allowed() -> bool:
    try:
        import pm
        return bool(pm.lazy_installs_allowed())
    except Exception:
        return False


# ---------------------------------------------------------------- server

def _child_env(settings: Settings) -> dict[str, str]:
    env = {k: os.environ[k] for k in PASS_ENV if k in os.environ}
    env.update(settings.server_env())
    env.update(PYTHONPATH=str(SRC), PYTHONNOUSERSITE="1", PYTHONUNBUFFERED="1",
               DOMAIN_MEMORY_FILE=str(data_dir() / "domains.json"))
    return env


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_state() -> dict | None:
    st = _read("server.json")
    return st if st and _pid_alive(int(st.get("pid", 0))) else None


def _spawn(settings: Settings, python: str) -> dict:
    port, token = _free_port(), secrets.token_urlsafe(32)
    env = _child_env(settings)
    env.update(HOST="127.0.0.1", PORT=str(port), API_KEY=token, IDLE_EXIT=str(settings.idle_minutes * 60))
    with open(data_dir() / "server.log", "ab") as out:
        proc = subprocess.Popen([python, "-m", "sift_fetch.server"], env=env, cwd=data_dir(),
                                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)  # outlives this Hermes process
    st = {"pid": proc.pid, "port": port, "token": token, "started": time.time(),
          "fingerprint": settings.fingerprint()}
    _write("server.json", st)
    return st


def stop() -> bool:
    st = server_state()
    if not st:
        return False
    with contextlib.suppress(ProcessLookupError):
        os.kill(int(st["pid"]), signal.SIGTERM)
    return True


def _start_if_needed(settings: Settings) -> dict:
    """The running server's state, starting it (or setup) as needed. Raises NotReady."""
    st = server_state()
    if st and st.get("fingerprint") == settings.fingerprint():
        return st
    info = prepared(settings)
    if info is None:
        if setup_running():
            raise NotReady("sift-fetch is still being set up (first use downloads models and, on GPU "
                           "machines, torch); `hermes sift-fetch status` shows progress")
        failed = _read("setup.json") or {}
        if failed.get("state") == "failed" and time.time() - failed.get("finished", 0) < 600:
            raise NotReady(f"sift-fetch setup failed: {failed.get('error', '?')[:300]} "
                           "(retry with `hermes sift-fetch setup`)")
        if not _lazy_installs_allowed():
            raise NotReady("sift-fetch is not set up: run `hermes sift-fetch setup` "
                           "(on-demand installs are disabled here)")
        prepare_in_background(settings)
        raise NotReady("sift-fetch is setting itself up on first use (downloads models and, on GPU "
                       "machines, torch); this takes a few minutes")
    with _lock("launch.lock"):
        st = server_state()
        if st and st.get("fingerprint") != settings.fingerprint():  # settings changed: restart
            stop()
            for _ in range(50):
                if not _pid_alive(int(st["pid"])):
                    break
                time.sleep(0.1)
            st = None
        return st or _spawn(settings, info["python"])


async def ensure_server(settings: Settings, wait: float) -> tuple[str, str]:
    """(base URL, token) of a server that answers, starting it if needed and waiting up to *wait* s
    for it (model loading takes ~20 s)."""
    import asyncio

    import httpx

    st = await asyncio.to_thread(_start_if_needed, settings)
    base = f"http://127.0.0.1:{st['port']}"
    deadline = time.monotonic() + wait
    async with httpx.AsyncClient(timeout=3) as client:
        while True:
            try:
                await client.get(f"{base}/health")  # any answer: up (503 = browser degraded, HTTP path works)
                return base, st["token"]
            except httpx.TransportError:
                pass
            if not _pid_alive(int(st["pid"])):
                raise NotReady(f"sift-fetch exited while starting; see {data_dir() / 'server.log'}")
            if time.monotonic() > deadline:
                raise NotReady("sift-fetch is starting (loading models); try again in a moment")
            await asyncio.sleep(0.5)


def status(settings: Settings) -> dict:
    st = server_state()
    return {"supported": supported(), "settings": asdict(settings), "prepared": prepared(settings),
            "setup": _read("setup.json"), "setup_running": setup_running(),
            "server": {k: v for k, v in st.items() if k != "token"} if st else None,
            "data_dir": str(data_dir())}
