#  __init__.py
#
#  Copyright (c) 2025 Junpei Kawamoto
#
#  This software is released under the MIT License.
#
#  http://opensource.org/licenses/mit-license.php
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import lru_cache, partial
from itertools import islice
import json
import re
from typing import AsyncIterator, Tuple
from typing import Final
from urllib.parse import urlparse, parse_qs

import requests
from bs4 import BeautifulSoup
from mcp import ServerSession
from mcp.server import FastMCP
from mcp.server.fastmcp import Context
from pydantic import Field, BaseModel
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api.proxies import WebshareProxyConfig, GenericProxyConfig, ProxyConfig
from yt_dlp import YoutubeDL
from yt_dlp.extractor.youtube import YoutubeIE


@dataclass(frozen=True)
class AppContext:
    http_client: requests.Session
    ytt_api: YouTubeTranscriptApi
    dlp: YoutubeDL


@asynccontextmanager
async def _app_lifespan(_server: FastMCP, proxy_config: ProxyConfig | None) -> AsyncIterator[AppContext]:
    with requests.Session() as http_client, YoutubeDL(params={"quiet": True}, auto_init=False) as dlp:
        ytt_api = YouTubeTranscriptApi(http_client=http_client, proxy_config=proxy_config)
        dlp.add_info_extractor(YoutubeIE())
        yield AppContext(http_client=http_client, ytt_api=ytt_api, dlp=dlp)


class Transcript(BaseModel):
    """Transcript of a YouTube video."""

    title: str = Field(description="Title of the video")
    transcript: str = Field(description="Transcript of the video")
    next_cursor: str | None = Field(description="Cursor to retrieve the next page of the transcript", default=None)


class VideoInfo(BaseModel):
    """Video information."""

    title: str = Field(description="Title of the video")
    description: str = Field(description="Description of the video")
    uploader: str = Field(description="Uploader of the video")


def _extract_video_id(video_url: str) -> str:
    parsed_url = urlparse(video_url)
    if parsed_url.hostname == "youtu.be":
        video_id = parsed_url.path.lstrip("/")
    else:
        q = parse_qs(parsed_url.query).get("v")
        if q is None:
            raise ValueError(f"couldn't find a video ID from the provided URL: {video_url}.")
        video_id = q[0]
    return video_id


def _find_video_object(soup: BeautifulSoup) -> dict | None:
    for script in soup.select('script[type="application/ld+json"]'):
        raw = script.string or script.get_text(strip=True)
        if not raw:
            continue

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue

        queue = payload if isinstance(payload, list) else [payload]
        while queue:
            item = queue.pop(0)
            if not isinstance(item, dict):
                continue
            if item.get("@type") == "VideoObject":
                return item
            for value in item.values():
                if isinstance(value, list):
                    queue.extend(v for v in value if isinstance(v, dict))
                elif isinstance(value, dict):
                    queue.append(value)

    return None


def _clean_meta_content(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def _extract_video_info_from_html(html: str) -> VideoInfo:
    soup = BeautifulSoup(html, "html.parser")
    video_object = _find_video_object(soup)

    if video_object is not None:
        author = video_object.get("author")
        if isinstance(author, dict):
            uploader = author.get("name", "")
        elif isinstance(author, list):
            uploader = next(
                (item.get("name", "") for item in author if isinstance(item, dict) and item.get("name")),
                "",
            )
        else:
            uploader = str(author or "")

        title = _clean_meta_content(video_object.get("name"))
        description = _clean_meta_content(video_object.get("description"))
        uploader = _clean_meta_content(uploader)

        if title and description and uploader:
            return VideoInfo(title=title, description=description, uploader=uploader)

    title = _clean_meta_content(
        (soup.select_one('meta[property="og:title"]') or {}).get("content")
        if soup.select_one('meta[property="og:title"]')
        else None
    )
    description = _clean_meta_content(
        (soup.select_one('meta[property="og:description"]') or {}).get("content")
        if soup.select_one('meta[property="og:description"]')
        else None
    )
    uploader = _clean_meta_content(
        (soup.select_one('span[itemprop="author"] link[itemprop="name"]') or {}).get("content")
        if soup.select_one('span[itemprop="author"] link[itemprop="name"]')
        else None
    )

    if title and description and uploader:
        return VideoInfo(title=title, description=description, uploader=uploader)

    raise ValueError("couldn't extract video metadata from the YouTube watch page.")


@lru_cache
def _get_transcript(ctx: AppContext, video_id: str, lang: str) -> Tuple[str, list[str]]:
    if lang == "en":
        languages = ["en"]
    else:
        languages = [lang, "en"]

    page = ctx.http_client.get(
        f"https://www.youtube.com/watch?v={video_id}", headers={"Accept-Language": ",".join(languages)}
    )
    page.raise_for_status()
    soup = BeautifulSoup(page.text, "html.parser")
    title = soup.title.string if soup.title and soup.title.string else "Transcript"

    transcripts = ctx.ytt_api.fetch(video_id, languages=languages)
    return title, [item.text for item in transcripts]


@lru_cache
def _get_video_info(ctx: AppContext, video_url: str) -> VideoInfo:
    video_id = _extract_video_id(video_url)
    page = ctx.http_client.get(
        f"https://www.youtube.com/watch?v={video_id}",
        headers={"Accept-Language": "en"},
    )
    page.raise_for_status()
    return _extract_video_info_from_html(page.text)


def server(
    response_limit: int | None = None,
    webshare_proxy_username: str | None = None,
    webshare_proxy_password: str | None = None,
    http_proxy: str | None = None,
    https_proxy: str | None = None,
) -> FastMCP:
    """Initializes the MCP server."""

    proxy_config: ProxyConfig | None = None
    if webshare_proxy_username and webshare_proxy_password:
        proxy_config = WebshareProxyConfig(webshare_proxy_username, webshare_proxy_password)
    elif http_proxy or https_proxy:
        proxy_config = GenericProxyConfig(http_proxy, https_proxy)

    mcp = FastMCP("Youtube Transcript", lifespan=partial(_app_lifespan, proxy_config=proxy_config))

    @mcp.tool()
    async def get_transcript(
        ctx: Context[ServerSession, AppContext],
        url: str = Field(description="The URL of the YouTube video"),
        lang: str = Field(description="The preferred language for the transcript", default="en"),
        next_cursor: str | None = Field(description="Cursor to retrieve the next page of the transcript", default=None),
    ) -> Transcript:
        """Retrieves the transcript of a YouTube video."""
        video_id = _extract_video_id(url)

        title, transcripts = _get_transcript(ctx.request_context.lifespan_context, video_id, lang)

        if response_limit is None or response_limit <= 0:
            return Transcript(title=title, transcript="\n".join(transcripts))

        res = ""
        cursor = None
        for i, line in islice(enumerate(transcripts), int(next_cursor or 0), None):
            if len(res) + len(line) + 1 > response_limit:
                cursor = str(i)
                break
            res += f"{line}\n"

        return Transcript(title=title, transcript=res[:-1], next_cursor=cursor)

    @mcp.tool()
    def get_video_info(
        ctx: Context[ServerSession, AppContext],
        url: str = Field(description="The URL of the YouTube video"),
    ) -> VideoInfo:
        """Retrieves the video information."""
        return _get_video_info(ctx.request_context.lifespan_context, url)

    return mcp


__all__: Final = ["server", "Transcript", "VideoInfo"]
