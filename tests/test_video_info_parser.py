from mcp_youtube_transcript import VideoInfo, _extract_video_info_from_html


def test_extract_video_info_from_json_ld() -> None:
    html = """
    <html>
      <head>
        <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@type": "VideoObject",
            "name": "Example Video",
            "description": "Example description.",
            "author": {
              "@type": "Person",
              "name": "Example Channel"
            }
          }
        </script>
      </head>
    </html>
    """

    assert _extract_video_info_from_html(html) == VideoInfo(
        title="Example Video",
        description="Example description.",
        uploader="Example Channel",
    )


def test_extract_video_info_falls_back_to_meta_tags() -> None:
    html = """
    <html>
      <head>
        <meta property="og:title" content="Fallback Video">
        <meta property="og:description" content="Fallback description">
      </head>
      <body>
        <span itemprop="author">
          <link itemprop="name" content="Fallback Channel">
        </span>
      </body>
    </html>
    """

    assert _extract_video_info_from_html(html) == VideoInfo(
        title="Fallback Video",
        description="Fallback description",
        uploader="Fallback Channel",
    )
