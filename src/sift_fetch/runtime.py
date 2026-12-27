"""Application runtime: owns the HTML, HTTP, PDF, and domain-memory components and their lifecycle."""
import asyncio

from .config import DOMAIN_MEMORY_FILE
from .html import HtmlRuntime
from .http import HttpRuntime
from .memory import DomainMemory
from .pdf import PdfRuntime


class Runtime:
    def __init__(self):
        self.html = HtmlRuntime()
        self.http = HttpRuntime()
        self.pdf = PdfRuntime()
        self.memory = DomainMemory(DOMAIN_MEMORY_FILE)

    async def start(self, prefetch=False):
        await asyncio.to_thread(self.html.load)
        await self.http.start(prefetch=prefetch)

    async def close(self):
        self.memory.save()
        await self.http.close()
        self.html.close()
        self.pdf.close()

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *exc):
        await self.close()
