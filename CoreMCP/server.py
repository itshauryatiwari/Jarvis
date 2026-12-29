"""STDIO entry point for the Jarvis Core MCP server."""

from __future__ import annotations

import asyncio
import logging
import sys

try:
    from .config import CoreMCPConfig
    from .core_client import CoreAPIClient
    from .tools import build_server
except ImportError:  # Support direct script launch from an MCP host.
    from config import CoreMCPConfig
    from core_client import CoreAPIClient
    from tools import build_server


logger = logging.getLogger("jarvis_core_mcp")


async def serve(config: CoreMCPConfig | None = None) -> None:
    """Run the official MCP SDK's stdio transport until the host disconnects."""
    async with CoreAPIClient(config) as core_client:
        mcp_server = build_server(core_client)
        await mcp_server.run_stdio_async()


def main() -> int:
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(serve(CoreMCPConfig.from_env()))
    except KeyboardInterrupt:
        return 0
    except Exception:
        logger.exception(
            "Jarvis Core MCP could not start or its STDIO connection failed. "
            "Verify the local MCP configuration and Core API settings."
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
