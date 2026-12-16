"""Open links in the browser and download files (blocked websites need the user's OK)."""

from __future__ import annotations

import asyncio
import os
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

from mcp.server.fastmcp import Context

from .. import backup, config
from ..approval import broker
from ..policy import Risk, classify_path, classify_url

MAX_DOWNLOAD = 2 * 1024**3


def register(mcp) -> None:
    @mcp.tool()
    async def open_url(url: str, ctx: Context = None) -> str:
        """Open a website in the default browser."""
        cfg = config.load()
        if "://" not in url:
            url = "https://" + url
        v = classify_url(url, cfg)
        await broker.check(ctx, "open_url", urlparse(url).hostname or url, v, f"Open {url}", group="web")
        webbrowser.open(url)
        return f"Opened {url}"

    @mcp.tool()
    async def download_file(url: str, save_to: str = "~/Downloads", ctx: Context = None) -> str:
        """Download a file from the internet into a folder (default: Downloads). Files are never run automatically."""
        cfg = config.load()
        v = classify_url(url, cfg)
        v.raise_to(Risk.RED, "downloads a file from the internet")
        dest_dir = Path(os.path.expanduser(save_to))
        name = Path(urlparse(url).path).name or "download"
        dest = dest_dir / name if dest_dir.suffix == "" else dest_dir
        v.merge(classify_path(str(dest), "write", cfg))
        await broker.check(ctx, "download_file", url, v, f"Download {url} → {dest}")
        backup.before_write(str(dest))

        def _dl():
            dest.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": "Workhand/0.1"})
            size = 0
            with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
                while chunk := r.read(1 << 16):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD:
                        raise IOError("File is larger than 2 GB; stopped.")
                    f.write(chunk)
            return size
        size = await asyncio.to_thread(_dl)
        return f"Saved {dest} ({round(size / 2**20, 2)} MB). It was NOT opened or run."
