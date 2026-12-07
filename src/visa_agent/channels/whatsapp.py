"""WhatsApp Cloud API (Meta) channel.

Setup (once):
1. Create a Meta app with the WhatsApp product, get a phone number ID and a token.
2. Set env vars: WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_VERIFY_TOKEN,
   WHATSAPP_APP_SECRET (optional but strongly advised), WHATSAPP_API_VERSION.
3. Point the webhook to https://<your-host>/webhook/whatsapp and subscribe to "messages".

Without WHATSAPP_TOKEN the sender only logs replies, so you can test locally.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import urllib.request
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger("visa_agent.whatsapp")


@dataclass
class Incoming:
    from_number: str
    text: str
    message_id: str
    kind: str   # "text", "image", "document", ...
    media_id: str = ""
    filename: str = ""


def verify_subscription(mode: Optional[str], token: Optional[str], challenge: Optional[str]) -> Optional[str]:
    expected = os.environ.get("WHATSAPP_VERIFY_TOKEN")
    if mode == "subscribe" and expected and token == expected:
        return challenge
    return None


def signature_ok(raw_body: bytes, header: Optional[str]) -> bool:
    secret = os.environ.get("WHATSAPP_APP_SECRET")
    if not secret:
        return True   # not configured (local testing). Always set it in production.
    if not header or not header.startswith("sha256="):
        return False
    digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, header.split("=", 1)[1])


def parse_webhook(payload: dict) -> list[Incoming]:
    out: list[Incoming] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for m in change.get("value", {}).get("messages", []) or []:
                kind = m.get("type", "")
                text = ""
                if kind == "text":
                    text = m.get("text", {}).get("body", "")
                elif kind == "interactive":
                    inter = m.get("interactive", {})
                    text = (inter.get("button_reply") or inter.get("list_reply") or {}).get("title", "")
                elif kind == "button":
                    text = m.get("button", {}).get("text", "")
                media_id, filename = "", ""
                if kind in ("image", "document"):
                    media = m.get(kind, {})
                    media_id = media.get("id", "")
                    mime = media.get("mime_type", "")
                    filename = media.get("filename") or ("upload.pdf" if "pdf" in mime else "upload.jpg")
                    text = media.get("caption", "")
                out.append(Incoming(from_number=m.get("from", ""), text=text, message_id=m.get("id", ""),
                                    kind=kind, media_id=media_id, filename=filename))
    return out


def send_text(to: str, body: str) -> bool:
    token = os.environ.get("WHATSAPP_TOKEN")
    phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
    version = os.environ.get("WHATSAPP_API_VERSION", "v21.0")
    if not token or not phone_id:
        log.info("WhatsApp not configured; would send to %s: %s", to, body)
        return False
    req = urllib.request.Request(
        f"https://graph.facebook.com/{version}/{phone_id}/messages",
        data=json.dumps({"messaging_product": "whatsapp", "to": to, "type": "text",
                         "text": {"body": body[:4096]}}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return 200 <= r.status < 300
    except Exception as e:  # network or API error: log, never crash the webhook
        log.error("WhatsApp send failed: %s", e)
        return False


def download_media(media_id: str) -> Optional[bytes]:
    """Two steps: ask Graph API for the media URL, then download it with the token."""
    token = os.environ.get("WHATSAPP_TOKEN")
    version = os.environ.get("WHATSAPP_API_VERSION", "v21.0")
    if not token or not media_id:
        return None
    headers = {"Authorization": f"Bearer {token}"}
    try:
        req = urllib.request.Request(f"https://graph.facebook.com/{version}/{media_id}", headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            url = json.loads(r.read()).get("url")
        if not url:
            return None
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            return r.read(10 * 1024 * 1024 + 1)
    except Exception as e:
        log.error("WhatsApp media download failed: %s", e)
        return None
