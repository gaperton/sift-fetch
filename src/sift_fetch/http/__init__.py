"""HTTP fetching: the encapsulated HTTP client and Playwright browser path.

External modules import the public API from this package only; submodules are implementation
details. Extraction and fetch-method selection live outside this package.
"""
from .runtime import HttpRuntime

__all__ = ("HttpRuntime",)
