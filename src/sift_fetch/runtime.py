"""Application runtime: owns the HTML, HTTP, PDF, and domain-memory components and their lifecycle."""
import asyncio
from contextlib import AsyncExitStack

from .config import DOMAIN_MEMORY_FILE
from .html import HtmlRuntime
from .http import HttpRuntime
from .memory import DomainMemory
from .pdf import PdfRuntime


class Runtime:
    """One service instance; use as `async with Runtime() as runtime`."""

    def __init__(self):
        self.html = HtmlRuntime()
        self.http = HttpRuntime()
        self.pdf = PdfRuntime()
        self.memory = DomainMemory(DOMAIN_MEMORY_FILE)
        self._stack: AsyncExitStack | None = None

    async def __aenter__(self) -> "Runtime":
        stack = AsyncExitStack()
        # Registered before startup so a failed start unwinds what already came up; all four are
        # safe on an unstarted component.
        for extractor in (self.pdf, self.html):
            stack.callback(extractor.close)
        stack.push_async_callback(self.http.close)
        stack.callback(self.memory.save)
        try:
            for extractor in (self.html, self.pdf):
                await asyncio.to_thread(extractor.load)
            await self.http.start()
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        return self

    async def __aexit__(self, *exc) -> None:
        stack, self._stack = self._stack, None
        if stack is not None:
            await stack.aclose()

    async def prefetch(self) -> None:
        """Download what a first start needs: the model weights and Playwright's Chromium."""
        for extractor in (self.html, self.pdf):
            await asyncio.to_thread(extractor.load)
        await self.http.prefetch()
