import os
import re
import glob
import json
import shutil
import tempfile
import zipfile
from urllib.parse import urlparse

from flask import Flask, render_template, request, jsonify, send_file, flash, redirect, url_for
import yt_dlp

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-before-production")
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # URL form only

ALLOWED_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com"}
ALLOWED_PATHS = ("/p/", "/reel/", "/reels/", "/tv/")


def clean_instagram_url(value):
    """Accept Instagram post/reel URLs only; never accept arbitrary remote URLs."""
    try:
        parsed = urlparse((value or "").strip())
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("https", "http") or host not in ALLOWED_HOSTS:
            return None
        if not parsed.path.startswith(ALLOWED_PATHS):
            return None
        return parsed._replace(query="", fragment="").geturl()
    except Exception:
        return None


def extract(url):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "skip_download": True,
        "extract_flat": False,
        "socket_timeout": 20,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)



def flatten_info(info):
    entries = info.get("entries") if isinstance(info, dict) else None
    media = [e for e in entries if e] if entries else [info]
    first = media[0] if media else {}

    items = []
    for item in media:
        if not item:
            continue
        items.append({
            "title": item.get("title") or item.get("alt_title") or "Instagram media",
            "description": item.get("description") or item.get("caption") or "",
            "thumbnail": item.get("thumbnail"),
            "duration": item.get("duration"),
            "media_type": "video" if item.get("duration") or item.get("formats") else "photo",
        })

    # Only offer formats actually returned by the extractor.
    formats = []
    seen = set()
    for fmt in (first.get("formats") or info.get("formats") or []):
        if fmt.get("vcodec") == "none":
            continue
        format_id = str(fmt.get("format_id", ""))
        if not format_id or format_id in seen:
            continue
        seen.add(format_id)
        height = fmt.get("height")
        ext = fmt.get("ext") or "media"
        label = f"{height}p" if height else f"Original ({ext})"
        if fmt.get("fps"):
            label += f" · {round(fmt['fps'])}fps"
        formats.append({
            "format_id": format_id,
            "label": label,
            "height": height or 0,
            "ext": ext,
            "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
        })

    formats.sort(key=lambda f: (f["height"], f["filesize"] or 0), reverse=True)
    # Avoid an excessively long format menu.
    formats = formats[:20]

    return {
        "title": info.get("title") or first.get("title") or "Instagram post",
        "description": info.get("description") or info.get("caption") or first.get("description") or "",
        "thumbnail": info.get("thumbnail") or first.get("thumbnail"),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "uploader_id": info.get("uploader_id") or info.get("channel_id") or "",
        "profile_picture": info.get("uploader_avatar") or info.get("channel_thumbnail"),
        "media_count": len(items),
        "items": items[:20],
        "formats": formats,
    }


@app.get("/")
def home():
    return render_template("index.html")


@app.post("/api/inspect")
def inspect():
    url = clean_instagram_url(request.form.get("url"))
    if not url:
        return jsonify(error="Paste a valid public Instagram post, Reel or carousel URL."), 400
    try:
        data = flatten_info(extract(url))
        data["url"] = url
        return jsonify(data)
    except Exception:
        return jsonify(error=(
            "Instagram could not provide this media. It may be private, removed, "
            "region-restricted, login-protected, or temporarily unsupported."
        )), 422



@app.post("/download")
def download():
    url = clean_instagram_url(request.form.get("url"))
    requested_format = (request.form.get("format_id") or "").strip()

    if not url:
        flash("Please enter a valid public Instagram post or Reel URL.")
        return redirect(url_for("home"))

    temp_dir = tempfile.mkdtemp(prefix="instadown_")
    try:
        # Re-fetch formats server-side; never trust a format ID supplied by the browser.
        info = extract(url)
        entries = info.get("entries") if isinstance(info, dict) else None
        first = next((e for e in entries if e), None) if entries else info
        available = {
            str(f.get("format_id"))
            for f in (first.get("formats") or info.get("formats") or [])
            if f.get("format_id") and f.get("vcodec") != "none"
        }

        if requested_format and requested_format not in available:
            raise RuntimeError("That quality is no longer available. Fetch the post again.")

        fmt = requested_format if requested_format else "best"
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": False,
            "format": fmt,
            "merge_output_format": "mp4",
            "outtmpl": os.path.join(temp_dir, "%(playlist_index)s-%(id)s.%(ext)s"),
            "ignoreerrors": False,
            "socket_timeout": 25,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])

        found = [
            p for p in glob.glob(os.path.join(temp_dir, "*"))
            if os.path.isfile(p) and not p.endswith((".part", ".ytdl", ".json"))
        ]
        if not found:
            raise RuntimeError("No downloadable media was returned.")

        if len(found) == 1:
            path = found[0]
            return send_file(
                path, as_attachment=True,
                download_name="Instagram_media" + os.path.splitext(path)[1],
                mimetype="application/octet-stream"
            )

        archive = os.path.join(temp_dir, "Instagram_carousel.zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in found:
                zf.write(path, arcname=os.path.basename(path))
        return send_file(archive, as_attachment=True, download_name="Instagram_carousel.zip")

    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        flash("Download failed. The selected quality may be unavailable, or this post may be private/restricted.")
        return redirect(url_for("home"))


@app.get("/health")
def health():
    return {"status": "ok", "service": "InstaDown Pro"}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
