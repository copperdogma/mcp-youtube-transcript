#!/usr/bin/env python3
import asyncio
import os
from typing import Optional

from starlette.applications import Starlette
from starlette.routing import Route, Mount
from starlette.responses import Response
from mcp.server.sse import SseServerTransport
import uvicorn
from mcp_youtube_transcript import server as build_server


def main() -> None:
    # Build the FastMCP server instance
    mcp_fast = build_server(response_limit=None)

    # Read server settings from env
    host = os.environ.get("FASTMCP_HOST", "127.0.0.1")
    port = int(os.environ.get("FASTMCP_PORT", "7779"))
    sse_path = os.environ.get("FASTMCP_SSE_PATH", "/sse")
    message_path = os.environ.get("FASTMCP_MESSAGE_PATH", "/messages")

    # Set up SSE transport and Starlette routes to bridge to the low-level server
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

    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))
    server.run()


if __name__ == "__main__":
    main()
