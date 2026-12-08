"""
Content Pipeline — Platform Publishers

Each publisher attempts to deliver approved content to its platform.
Returns {"status": "success"|"failed"|"skipped", "detail": {...}}

Platform status:
  x         — needs X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_SECRET
  peertube  — needs PEERTUBE_URL, PEERTUBE_TOKEN (instance not installed yet — Item 9)
  odysee    — needs ODYSEE_EMAIL, ODYSEE_PASSWORD (or LBRY SDK)
  rumble    — no public API; manual upload flagged
  vimeo     — needs VIMEO_ACCESS_TOKEN
  file      — always works; writes to entity media folder on disk
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

# Base media folder for file-based publishing
MEDIA_ROOT = Path("/root/wiggleworm/media")


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def publish_to_x(item: dict) -> dict:
    """Post tweet via X API v2. Requires X API keys in .env."""
    api_key        = os.getenv("X_API_KEY", "")
    api_secret     = os.getenv("X_API_SECRET", "")
    access_token   = os.getenv("X_ACCESS_TOKEN", "")
    access_secret  = os.getenv("X_ACCESS_SECRET", "")

    if not all([api_key, api_secret, access_token, access_secret]):
        return {
            "status": "skipped",
            "detail": {"reason": "X API keys not configured (X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_SECRET)"},
        }

    # Tweet text: use summary if short enough, else truncate body
    text = item.get("summary") or item.get("body") or item.get("title") or ""
    if len(text) > 280:
        text = text[:277] + "..."

    try:
        import tweepy  # noqa: F401 — install if needed: pip install tweepy
        auth = tweepy.OAuth1UserHandler(api_key, api_secret, access_token, access_secret)
        client = tweepy.Client(
            consumer_key=api_key, consumer_secret=api_secret,
            access_token=access_token, access_token_secret=access_secret
        )
        resp = client.create_tweet(text=text)
        tweet_id = resp.data["id"]
        entity = item.get("entity", "")
        username = _entity_x_handle(entity)
        return {
            "status": "success",
            "detail": {
                "tweet_id": tweet_id,
                "url": f"https://x.com/{username}/status/{tweet_id}",
                "text": text,
            },
        }
    except ImportError:
        return {"status": "failed", "detail": {"error": "tweepy not installed — pip install tweepy"}}
    except Exception as e:
        return {"status": "failed", "detail": {"error": str(e)}}


def _entity_x_handle(entity: str) -> str:
    return {
        "wiggleworm":           "WigglewormMedia",
        "dengjen":              "DengJenEnt",
        "lizard_brain":         "LizardBrainShow",
        "basement_productions": "BasementProdShow",
    }.get(entity, "WigglewormMedia")


def publish_to_peertube(item: dict) -> dict:
    """Upload video to self-hosted PeerTube. Requires PEERTUBE_URL + PEERTUBE_TOKEN."""
    url   = os.getenv("PEERTUBE_URL", "")
    token = os.getenv("PEERTUBE_TOKEN", "")

    if not url or not token:
        return {
            "status": "skipped",
            "detail": {"reason": "PeerTube not configured — set PEERTUBE_URL and PEERTUBE_TOKEN (Item 9: install PeerTube first)"},
        }

    # Find video asset
    assets = item.get("assets", [])
    video = next((a for a in assets if a["asset_type"] == "video"), None)
    if not video:
        return {"status": "skipped", "detail": {"reason": "No video asset attached"}}

    try:
        import httpx
        with httpx.Client(timeout=120) as client:
            with open(video["file_path"], "rb") as vf:
                resp = client.post(
                    f"{url}/api/v1/videos/upload",
                    headers={"Authorization": f"Bearer {token}"},
                    data={"name": item["title"], "description": item.get("summary", ""),
                          "category": 1, "language": "en"},
                    files={"videofile": (video["filename"], vf, "video/mp4")},
                )
                resp.raise_for_status()
                return {"status": "success", "detail": resp.json()}
    except Exception as e:
        return {"status": "failed", "detail": {"error": str(e)}}


def publish_to_odysee(item: dict) -> dict:
    """Publish to Odysee/LBRY. Requires ODYSEE_CHANNEL_CLAIM_ID + ODYSEE_AUTH_TOKEN."""
    channel_id = os.getenv("ODYSEE_CHANNEL_CLAIM_ID", "")
    auth_token = os.getenv("ODYSEE_AUTH_TOKEN", "")

    if not channel_id or not auth_token:
        return {
            "status": "skipped",
            "detail": {"reason": "Odysee not configured — set ODYSEE_CHANNEL_CLAIM_ID and ODYSEE_AUTH_TOKEN"},
        }

    try:
        import httpx
        assets = item.get("assets", [])
        video = next((a for a in assets if a["asset_type"] == "video"), None)

        with httpx.Client(timeout=120) as client:
            payload = {
                "name": item["title"].lower().replace(" ", "-")[:255],
                "title": item["title"],
                "description": item.get("body", ""),
                "channel_id": channel_id,
                "bid": "0.001",
                "languages": ["en"],
                "tags": json.loads(item.get("tags") or "[]"),
            }
            if video:
                with open(video["file_path"], "rb") as vf:
                    resp = client.post("https://api.na-backend.odysee.com/api/v1/proxy",
                                       params={"method": "publish", "auth_token": auth_token},
                                       data=payload,
                                       files={"file": (video["filename"], vf)})
            else:
                resp = client.post("https://api.na-backend.odysee.com/api/v1/proxy",
                                   params={"method": "publish", "auth_token": auth_token},
                                   json=payload)
            resp.raise_for_status()
            return {"status": "success", "detail": resp.json()}
    except Exception as e:
        return {"status": "failed", "detail": {"error": str(e)}}


def publish_to_rumble(item: dict) -> dict:
    """Rumble has no public upload API. Log to Approval Hub for manual upload."""
    return {
        "status": "skipped",
        "detail": {
            "reason": "Rumble has no public API — manual upload required",
            "title": item["title"],
            "assets": [a["filename"] for a in item.get("assets", []) if a["asset_type"] == "video"],
            "action": "Download the video file and upload manually at https://rumble.com/upload",
        },
    }


def publish_to_vimeo(item: dict) -> dict:
    """Upload to Vimeo via API. Requires VIMEO_ACCESS_TOKEN."""
    token = os.getenv("VIMEO_ACCESS_TOKEN", "")
    if not token:
        return {"status": "skipped", "detail": {"reason": "VIMEO_ACCESS_TOKEN not set"}}

    assets = item.get("assets", [])
    video = next((a for a in assets if a["asset_type"] == "video"), None)
    if not video:
        return {"status": "skipped", "detail": {"reason": "No video asset attached"}}

    try:
        import httpx
        with httpx.Client(timeout=120) as client:
            # Create video object
            resp = client.post(
                "https://api.vimeo.com/me/videos",
                headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                         "Accept": "application/vnd.vimeo.*+json;version=3.4"},
                json={"name": item["title"], "description": item.get("summary", ""),
                      "upload": {"approach": "tus", "size": video.get("size_bytes", 0)}},
            )
            resp.raise_for_status()
            upload_link = resp.json()["upload"]["upload_link"]
            # Tus upload
            with open(video["file_path"], "rb") as vf:
                data = vf.read()
            patch_resp = client.patch(
                upload_link,
                content=data,
                headers={"Tus-Resumable": "1.0.0", "Upload-Offset": "0",
                         "Content-Type": "application/offset+octet-stream"},
            )
            return {"status": "success", "detail": {"vimeo_uri": resp.json().get("uri")}}
    except Exception as e:
        return {"status": "failed", "detail": {"error": str(e)}}


def publish_to_file(item: dict) -> dict:
    """
    Always-available publisher. Writes content to the entity's media folder on disk.
    Used as fallback and for archival of all published content.
    """
    entity = item.get("entity", "unknown")
    content_type = item.get("content_type", "post")
    item_id = item.get("id", "unknown")[:8]
    safe_title = "".join(c if c.isalnum() or c in " -_" else "_" for c in item.get("title", "untitled"))[:80]

    folder = MEDIA_ROOT / entity / content_type / f"{item_id}_{safe_title}"
    folder.mkdir(parents=True, exist_ok=True)

    # Write content file
    content_file = folder / "content.txt"
    content_file.write_text(
        f"Title: {item.get('title')}\n"
        f"Entity: {entity}\n"
        f"Type: {content_type}\n"
        f"Platforms: {item.get('platforms')}\n"
        f"Published: {_ts()}\n"
        f"Tags: {item.get('tags')}\n"
        f"\n--- SUMMARY ---\n{item.get('summary') or ''}\n"
        f"\n--- BODY ---\n{item.get('body') or ''}\n",
        encoding="utf-8"
    )

    return {
        "status": "success",
        "detail": {"path": str(content_file), "folder": str(folder)},
    }


PLATFORM_DISPATCHERS = {
    "x":        publish_to_x,
    "peertube": publish_to_peertube,
    "odysee":   publish_to_odysee,
    "rumble":   publish_to_rumble,
    "vimeo":    publish_to_vimeo,
    "file":     publish_to_file,
}


def dispatch(item: dict, platforms: list[str]) -> dict[str, dict]:
    """
    Dispatch an approved item to all requested platforms.
    Always includes 'file' for archival.
    Returns {platform: result} for each platform attempted.
    """
    results = {}
    all_platforms = list(set(platforms + ["file"]))
    for platform in all_platforms:
        fn = PLATFORM_DISPATCHERS.get(platform)
        if fn:
            results[platform] = fn(item)
        else:
            results[platform] = {"status": "skipped", "detail": {"reason": f"Unknown platform '{platform}'"}}
    return results
