"""Main-content models, loaded once per process.

htmlsift (Apache-2.0) is the main extractor: base model (torch, GPU when available) or mini (int8 ONNX
on the CPU). It reports how sure it is: max_prob < 0.5 means no block looked like main content
(typical for news front pages and listings: htmlsift is trained on WebMainBench, which labels teaser
lists as boilerplate). Then Pulpie (code Apache-2.0, weights CC BY-NC 4.0) gets a try, if installed.

Each model runs one page at a time under its own lock: the GPU does one forward pass at a time
anyway, and torch modules are not meant to be called from several threads at once.

GPU means CUDA or, on Apple silicon, MPS. Both libraries pick only CUDA by themselves (htmlsift) or
load a slow configuration on anything but CUDA (Pulpie), so the device is chosen here.
"""
import importlib.util
import re
import threading
import time
from typing import Any, cast

from . import restore
from ..config import (FALLBACK, HTMLSIFT_DEVICE, HTMLSIFT_MODE, PULPIE_DEVICE, PULPIE_MODEL,
                     PULPIE_MPS_FP16, log)


def _has(module):
    return importlib.util.find_spec(module) is not None


def _torch_device(requested):
    """The requested device, else cuda > mps > cpu. htmlsift base on the CPU of an Apple-silicon
    Mac takes minutes per page (over 100x slower than on its GPU), so mps must not be missed."""
    if requested:
        return requested
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


# Pulpie runs model code from its Hugging Face repo (trust_remote_code), so each known model is pinned
# to a reviewed commit: a later push to the repo cannot change what runs here. Other model ids load
# unpinned (the operator's choice).
PULPIE_REVISIONS = {
    "feyninc/pulpie-orange-small": "15ead3350a66e9f15745b7e6619370e3437a5fb0",
    "feyninc/pulpie-orange-base": "d8f4eaabc8647b96034b906ab3864572e1489c10",
}


def _pulpie_loader():
    """Replace Pulpie's model loader (mirrors pulpie.model_utils.load_model_and_tokenizer of pulpie
    0.0.2) to pin the revision and to pick a faster setup off CUDA: Pulpie uses eager attention in
    fp32 on anything but CUDA. SDPA attention gives identical labels and is ~2.4x faster; on an
    Apple GPU fp16 is another ~2.7x (a news front page: 7.4 s -> 1.2 s; on 2 of 17 pages tested one
    block flipped, PULPIE_MPS_FP16=false turns it off). CUDA keeps Pulpie's own bf16 + SDPA."""
    import pulpie.extractor
    import torch
    from pulpie import model_utils
    from pulpie.chunker import SEP_TOKEN
    from transformers import AutoModelForTokenClassification, AutoTokenizer

    def load(model_id, device):
        revision = PULPIE_REVISIONS.get(model_id)
        if device.type == "cuda":
            dtype = torch.bfloat16
        elif device.type == "mps" and PULPIE_MPS_FP16:
            dtype = torch.float16
        else:
            dtype = torch.float32
        tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision, trust_remote_code=True)
        assert tokenizer is not None
        if SEP_TOKEN not in tokenizer.get_vocab():
            tokenizer.add_special_tokens({"additional_special_tokens": [SEP_TOKEN]})
        model = AutoModelForTokenClassification.from_pretrained(
            model_id, revision=revision, num_labels=2, trust_remote_code=True,
            attn_implementation="sdpa", dtype=dtype).to(device).eval()
        if len(tokenizer) > model.config.vocab_size:
            model.resize_token_embeddings(len(tokenizer))
        model_utils.fix_rotary_embeddings(model, device)
        return model, tokenizer, tokenizer.convert_tokens_to_ids(SEP_TOKEN)

    pulpie.extractor.load_model_and_tokenizer = cast(Any, load)


def _rope_default_shim():
    """Pulpie's EuroBERT remote code asks transformers for the "default" RoPE init function, which
    transformers 5 removed (only the scaled variants are left). Put the plain one back: same
    inv_freq as transformers 4 computed, so the model's output is unchanged (checked byte for byte)."""
    import torch
    from transformers import modeling_rope_utils as rope

    if "default" in rope.ROPE_INIT_FUNCTIONS:
        return

    def default_rope(config, device=None, seq_len=None, **_):
        params = getattr(config, "rope_parameters", None) or {}
        base = params.get("rope_theta", getattr(config, "rope_theta", 10000.0))
        head_dim = getattr(config, "head_dim", None) or config.hidden_size // config.num_attention_heads
        factor = params.get("partial_rotary_factor", getattr(config, "partial_rotary_factor", 1.0))
        dim = int(head_dim * factor)
        exponent = torch.arange(0, dim, 2, dtype=torch.int64).to(device=device, dtype=torch.float) / dim
        return 1.0 / (base ** exponent), 1.0

    rope.ROPE_INIT_FUNCTIONS["default"] = default_rope


class HtmlSift:
    def __init__(self):
        self.ex: Any = None
        self.mode = None
        self.lock = threading.Lock()

    def load(self):
        from htmlsift import Extractor
        mode = HTMLSIFT_MODE
        if mode == "auto":
            mode = "base" if _has("torch") and _has("transformers") else "mini"
        t = time.monotonic()
        device = _torch_device(HTMLSIFT_DEVICE) if mode == "base" else "cpu"
        self.ex = Extractor(mode=mode, device=device if mode == "base" else None)
        self.mode = mode
        self.run("<html><body><p>warm-up paragraph with a few words in it.</p></body></html>")
        log.info("htmlsift %s on %s ready in %.1fs", mode, device, time.monotonic() - t)

    def run(self, html):
        """{"html": main-content HTML ("" if none), "max_prob": float}. Same steps as
        Extractor.extract(output="html") minus make_absolute: links stay as the page wrote them and
        extract.py resolves them (against <base href> too)."""
        import numpy as np
        from lxml import html as lxml_html
        from htmlsift import extractor as hx

        with self.lock:
            root, _blocks, _src, pieces, _line, _n, probs = self.ex._predict(html)
        max_prob = float(probs.max()) if len(probs) else 0.0
        selected = set(np.flatnonzero(probs > hx.THRESHOLD).tolist())
        if not selected:
            return {"html": "", "max_prob": max_prob}
        original = restore.snapshot(root)
        hx.prune(root, pieces, selected)
        restore.restore(root, original)  # rows/cells/items cut out of tables and lists the model kept
        hx.sanitize(root)
        # libxml2 percent-encodes whitespace in href/src on output ("...?a=b\r" -> "%0D"), so drop
        # it first, as browsers do (WHATWG: tabs/newlines removed anywhere, spaces at the ends)
        root.rewrite_links(lambda link: re.sub(r"[\t\n\r]", "", link).strip(), resolve_base_href=False)
        return {"html": lxml_html.tostring(root, encoding="unicode"), "max_prob": max_prob}


class Pulpie:
    def __init__(self):
        self.ex: Any = None
        self.lock = threading.Lock()

    def available(self):
        return FALLBACK == "pulpie" and _has("pulpie") and _has("torch")

    def load(self):
        _rope_default_shim()
        from pulpie import Extractor
        t = time.monotonic()
        device = _torch_device(PULPIE_DEVICE)
        _pulpie_loader()
        self.ex = Extractor(model=PULPIE_MODEL, device=device)
        self.run("<html><body><p>warm-up</p></body></html>")
        log.info("pulpie %s on %s (%s) ready in %.1fs", PULPIE_MODEL, device,
                 str(next(self.ex.model.parameters()).dtype).removeprefix("torch."), time.monotonic() - t)

    def run(self, html):
        """{"html": main-content HTML}."""
        import torch
        with self.lock, torch.inference_mode():
            return {"html": self.ex.extract(html).html or ""}


htmlsift = HtmlSift()
pulpie = Pulpie()


def load():
    """Load the models (blocking: call it in a thread). Pulpie is optional: a failure there only
    disables the fallback."""
    htmlsift.load()
    if pulpie.available():
        try:
            pulpie.load()
        except Exception as e:
            log.warning("pulpie unavailable (%r): no fallback when htmlsift finds nothing", e)
            pulpie.ex = None
    else:
        log.info("pulpie fallback off (FALLBACK=%r, pulpie %sinstalled)", FALLBACK,
                 "" if _has("pulpie") else "not ")


def info():
    return {"htmlsift": htmlsift.mode, "pulpie": pulpie.ex is not None}


def close():
    """Release loaded model instances."""
    htmlsift.ex = None
    htmlsift.mode = None
    pulpie.ex = None
