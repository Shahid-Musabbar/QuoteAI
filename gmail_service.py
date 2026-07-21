"""Gmail API access: build an authenticated client for a user, list inbox messages,
and extract a plain-text body from a Gmail message payload."""

import base64
import re
from datetime import datetime, timezone

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from sqlalchemy.orm import Session

from auth import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, SCOPES
from db import OAuthToken

TOKEN_URI = "https://oauth2.googleapis.com/token"


def get_gmail_client(token: OAuthToken, db: Session):
    creds = Credentials(
        token=token.access_token,
        refresh_token=token.refresh_token,
        token_uri=TOKEN_URI,
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        scopes=SCOPES,
    )
    if token.token_expiry:
        creds.expiry = token.token_expiry

    if creds.expired and creds.refresh_token:
        creds.refresh(GoogleAuthRequest())
        token.access_token = creds.token
        token.token_expiry = creds.expiry
        db.commit()

    return build("gmail", "v1", credentials=creds)


def _header(headers: list, name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def list_recent_messages(service, max_results: int = 20) -> list[dict]:
    resp = (
        service.users()
        .messages()
        .list(userId="me", labelIds=["INBOX"], maxResults=max_results)
        .execute()
    )
    stubs = resp.get("messages", [])

    messages = []
    for stub in stubs:
        msg = (
            service.users()
            .messages()
            .get(
                userId="me",
                id=stub["id"],
                format="metadata",
                metadataHeaders=["Subject", "From", "Date"],
            )
            .execute()
        )
        headers = msg.get("payload", {}).get("headers", [])
        messages.append(
            {
                "id": msg["id"],
                "subject": _header(headers, "Subject") or "(no subject)",
                "from": _header(headers, "From"),
                "date": _header(headers, "Date"),
                "snippet": msg.get("snippet", ""),
            }
        )
    return messages


def _decode_part(data: str) -> str:
    return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="replace")


def extract_plain_text(payload: dict) -> str:
    """Walk a Gmail message payload for a text/plain part, falling back to a
    tag-stripped text/html part if no plain-text part exists."""

    def walk(part: dict, mime_wanted: str):
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if mime == mime_wanted and data:
            return _decode_part(data)
        for sub_part in part.get("parts", []) or []:
            found = walk(sub_part, mime_wanted)
            if found:
                return found
        return None

    plain = walk(payload, "text/plain")
    if plain:
        return plain

    html = walk(payload, "text/html")
    if html:
        return re.sub(r"<[^>]+>", " ", html)

    return ""


def get_message_body(service, message_id: str) -> str:
    msg = (
        service.users()
        .messages()
        .get(userId="me", id=message_id, format="full")
        .execute()
    )
    return extract_plain_text(msg.get("payload", {}))
