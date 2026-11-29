
import os
import glob
import shutil
import tempfile
import zipfile
import logging
from urllib.parse import urlparse

from flask import (
    Flask, render_template, request, jsonify,
    send_file, flash, redirect, url_for
)
import yt_dlp

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-before-production")
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

logging.basicConfig(level=logging.INFO)

ALLOWED_HOSTS = {
    "instagram.com",
    "www.instagram.com",
    "m.instagram.com"
}

ALLOWED_PATHS = ("/p/", "/reel/", "/reels/", "/tv/")


def clean_instagram_url(value):
    try:
        parsed = urlparse((value or "").strip())
        host = (parsed.hostname or "").lower()

        if parsed.scheme not in ("https", "http"):
            return None

        if host not in ALLOWED_HOSTS:
            return None

        if not parsed.path.startswith(ALLOWED_PATHS):
            return None

        return parsed._replace(
            query="",
            fragment=""
        ).geturl()

    except Exception:
        return None


def extractor_options():
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
        "extract_flat": False,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "ignoreerrors": False,
    }


def extract(url):
    with yt_dlp.YoutubeDL(extractor_options()) as ydl:
        return ydl.extract_info(url, download=False)


def get_media_entries(info):
    if not isinstance(info, dict):
        return []

    entries = info.get("entries")

    if entries:
        return [item for item in entries if isinstance(item, dict)]

    return [info]


def detect_media_type(item):
    formats = item.get("formats") or []

    for fmt in formats:
        ext = (fmt.get("ext") or "").lower()
        vcodec = fmt.get("vcodec")

        if vcodec and vcodec != "none":
            return "video"

        if ext in ("jpg", "jpeg", "png", "webp"):
            return "photo"

    ext = (item.get("ext") or "").lower()

    if ext in ("jpg", "jpeg", "png", "webp"):
        return "photo"

    if item.get("duration") or item.get("is_live"):
        return "video"

    return "media"


def collect_formats(media):
    formats = []
    seen = set()

    for item in media:
        for fmt in item.get("formats") or []:
            format_id = str(fmt.get("format_id") or "")

            if not format_id or format_id in seen:
                continue

            seen.add(format_id)

            ext = fmt.get("ext") or "media"
            height = fmt.get("height") or 0
            vcodec = fmt.get("vcodec")

            if vcodec == "none":
                continue

            if height:
                label = f"{height}p"
            else:
                label = f"Original ({ext})"

            if fmt.get("fps"):
                label += f" · {round(fmt['fps'])}fps"

            formats.append({
                "format_id": format_id,
                "label": label,
                "height": height,
                "ext": ext,
                "filesize": (
                    fmt.get("filesize")
                    or fmt.get("filesize_approx")
                )
            })

    formats.sort(
        key=lambda item: (
            item["height"],
            item["filesize"] or 0
        ),
        reverse=True
    )

    return formats[:30]


def flatten_info(info):
    media = get_media_entries(info)

    if not media:
        raise RuntimeError("No accessible media found.")

    first = media[0]

    items = []

    for item in media:
        items.append({
            "title": (
                item.get("title")
                or item.get("alt_title")
                or "Instagram media"
            ),
            "description": (
                item.get("description")
                or item.get("caption")
                or ""
            ),
            "thumbnail": item.get("thumbnail"),
            "duration": item.get("duration"),
            "media_type": detect_media_type(item),
        })

    return {
        "title": (
            info.get("title")
            or first.get("title")
            or "Instagram post"
        ),
        "description": (
            info.get("description")
            or info.get("caption")
            or first.get("description")
            or ""
        ),
        "thumbnail": (
            info.get("thumbnail")
            or first.get("thumbnail")
        ),
        "uploader": (
            info.get("uploader")
            or info.get("channel")
            or ""
        ),
        "uploader_id": (
            info.get("uploader_id")
            or info.get("channel_id")
            or ""
        ),
        "profile_picture": (
            info.get("uploader_avatar")
            or info.get("channel_thumbnail")
        ),
        "media_count": len(items),
        "items": items[:50],
        "formats": collect_formats(media),
    }


@app.get("/")
def home():
    return render_template("index.html")


@app.post("/api/inspect")
def inspect():
    url = clean_instagram_url(request.form.get("url"))

    if not url:
        return jsonify(
            error="Enter a valid Instagram post, Reel or carousel URL."
        ), 400

    try:
        info = extract(url)
        data = flatten_info(info)
        data["url"] = url

        return jsonify(data)

    except Exception as error:
        app.logger.exception("Instagram inspection failed")

        return jsonify(
            error=(
                "Could not access this Instagram media. "
                "It may be private, restricted, deleted, "
                "or temporarily unsupported. "
                "Please try again later."
            )
        ), 422


@app.post("/download")
def download():
    url = clean_instagram_url(request.form.get("url"))
    requested_format = (
        request.form.get("format_id") or ""
    ).strip()

    if not url:
        flash("Please enter a valid Instagram post URL.")
        return redirect(url_for("home"))

    temp_dir = tempfile.mkdtemp(prefix="instadown_")

    try:
        # Fetch metadata again on the server.
        info = extract(url)
        media = get_media_entries(info)

        if not media:
            raise RuntimeError("No media was found.")

        # Verify requested quality against actual formats.
        available = {
            str(fmt.get("format_id"))
            for item in media
            for fmt in (item.get("formats") or [])
            if fmt.get("format_id")
            and fmt.get("vcodec") != "none"
        }

        if requested_format and requested_format not in available:
            raise RuntimeError(
                "Selected quality is unavailable. Inspect the post again."
            )

        # A selected video quality may not exist on every carousel item.
        # Use best available media for carousels.
        selected_format = (
            requested_format
            if requested_format and len(media) == 1
            else "best"
        )

        options = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": False,
            "format": selected_format,
            "outtmpl": os.path.join(
                temp_dir,
                "%(playlist_index)s-%(id)s.%(ext)s"
            ),
            "ignoreerrors": False,
            "socket_timeout": 30,
            "retries": 3,
            "fragment_retries": 3,
        }

        # Do not force photo files to become MP4.
        # yt-dlp chooses the actual media extension.
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([url])

        found = [
            path for path in glob.glob(
                os.path.join(temp_dir, "*")
            )
            if os.path.isfile(path)
            and not path.endswith(
                (".part", ".ytdl", ".json")
            )
        ]

        if not found:
            raise RuntimeError(
                "Instagram did not return downloadable media."
            )

        found.sort()

        if len(found) == 1:
            path = found[0]

            response = send_file(
                path,
                as_attachment=True,
                download_name=(
                    "InstaDown_" + os.path.basename(path)
                ),
                mimetype="application/octet-stream"
            )

        else:
            archive = os.path.join(
                temp_dir,
                "InstaDown_Media.zip"
            )

            with zipfile.ZipFile(
                archive,
                "w",
                zipfile.ZIP_DEFLATED
            ) as zip_file:
                for path in found:
                    zip_file.write(
                        path,
                        arcname=os.path.basename(path)
                    )

            response = send_file(
                archive,
                as_attachment=True,
                download_name="InstaDown_Media.zip"
            )

        response.call_on_close(
            lambda: shutil.rmtree(
                temp_dir,
                ignore_errors=True
            )
        )

        return response

    except Exception as error:
        app.logger.exception("Instagram download failed")

        shutil.rmtree(temp_dir, ignore_errors=True)

        flash(
            "Download failed: "
            + str(error)[:250]
        )

        return redirect(url_for("home"))


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "InstaDown Pro"
    }


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
)
        
