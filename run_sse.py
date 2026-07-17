#!/usr/bin/env python3
"""
Dedicated SSE launcher for YouTube Transcript MCP.
Forces SSE on a specified HOST/PORT and endpoint paths.
"""
from __future__ import annotations

import os
from starlette.applications import Starlette
from starlette.routing import Route, Mount
from starlette.responses import Response
from mcp.server.sse import SseServerTransport
import uvicorn

from mcp_youtube_transcript import server as build_server


def main() -> None:
    mcp_fast = build_server(response_limit=None)

    host = os.environ.get("FASTMCP_HOST", "127.0.0.1")
    port = int(os.environ.get("FASTMCP_PORT", "7779"))
    sse_path = os.environ.get("FASTMCP_SSE_PATH", "/sse")
    message_path = os.environ.get("FASTMCP_MESSAGE_PATH", "/messages")

    sse = SseServerTransport(message_path)

    async def handle_sse(request):
        async with sse.connect_sse(request.scope, request.receive, request._send) as (read_stream, write_stream):
            await mcp_fast._mcp_server.run(  # type: ignore[attr-defined]
                read_stream,
                write_stream,
                mcp_fast._mcp_server.create_initialization_options(),  # type: ignore[attr-defined]
            )
        return Response()

    app = Starlette(routes=[
        Route(sse_path, endpoint=handle_sse, methods=["GET"]),
        Mount(message_path, app=sse.handle_post_message),
    ])

    print(f"[run_sse] Serving on http://{host}:{port}{sse_path}")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
