"""Playlist writes through the official YouTube Data API v3.

ytmusicapi's own OAuth has failed with HTTP 400 since 2025-08, and browser
cookies are a whole-Google-account credential that can't safely leave this
machine. So playlist writes go through the Data API with an OAuth refresh
token scoped to YouTube only (https://www.googleapis.com/auth/youtube);
reads stay on unauthenticated ytmusicapi (ytm.get_reader()).

Credentials (an "authorized user" JSON: client_id, client_secret,
refresh_token, token_uri, type) come from, in order:
  1. $YTM_GOOGLE_OAUTH_JSON, the JSON itself (cloud sessions);
  2. STATE_DIR/google-oauth.json (written by setup_auth.py --google).
Error messages never echo credential values.

Quota: 10,000 units/day per Google Cloud project, reset at midnight Pacific
time. Every write (insert, update, delete) costs 50 units and a list call
1, whatever it returns; there's no batch insert. DataApiWriter counts what
it spends in units_used. See references/ytmusicapi-guide.md, "Google OAuth
for playlist writes".

There is deliberately no method that deletes a playlist.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

import ytm

SCOPES = ["https://www.googleapis.com/auth/youtube"]
API_BASE = "https://www.googleapis.com/youtube/v3"
CREDENTIALS_ENV = "YTM_GOOGLE_OAUTH_JSON"
CREDENTIAL_KEYS = ("client_id", "client_secret", "refresh_token", "token_uri")
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DAILY_QUOTA_UNITS = 10_000
UNIT_COSTS = {"list": 1, "insert": 50, "update": 50, "delete": 50}
# The edit ops plan_sync_ops() produces, by the API call each one makes.
OP_CALLS = {"insert": "insert", "delete": "delete", "move": "update"}
QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded"}
# OAuth refresh errors about the client itself rather than the refresh token.
CLIENT_ERRORS = {"invalid_client", "unauthorized_client", "deleted_client", "disabled_client"}
INSERT_ATTEMPTS = 3


class CredentialsError(RuntimeError):
    """No usable Data API credentials."""


class QuotaExceeded(RuntimeError):
    """The project's daily Data API quota is used up."""


class DataApiError(RuntimeError):
    """Any other Data API failure."""

    def __init__(self, message: str, status: int | None = None, reason: str | None = None) -> None:
        super().__init__(message)
        self.status, self.reason = status, reason


def credentials_file() -> Path:
    return ytm.STATE_DIR / "google-oauth.json"


def load_credentials_info(env: Mapping[str, str] = os.environ, path: Path | None = None) -> dict[str, str]:
    """The authorized-user JSON, from the env var or the credentials file."""
    path = path or credentials_file()
    raw = env.get(CREDENTIALS_ENV)
    if raw:
        source = f"${CREDENTIALS_ENV}"
    elif path.exists():
        raw, source = path.read_text(), str(path)
    else:
        raise CredentialsError(
            f"No Data API credentials: set ${CREDENTIALS_ENV} or run "
            f"`setup_auth.py --google CLIENT_SECRET.json` (writes {path}). "
            "See references/ytmusicapi-guide.md, \"Google OAuth for playlist writes\".")
    try:
        info = json.loads(raw)
    except ValueError:
        raise CredentialsError(f"{source} is not valid JSON") from None
    if not isinstance(info, dict):
        raise CredentialsError(f"{source} must be a JSON object")
    missing = [k for k in CREDENTIAL_KEYS if k != "token_uri" and not info.get(k)]
    if missing:
        raise CredentialsError(f"{source} lacks {', '.join(missing)}")
    return {**info, "token_uri": info.get("token_uri") or DEFAULT_TOKEN_URI, "type": "authorized_user"}


def authorized_user_info(credentials) -> dict[str, str]:
    """The minimal authorized-user JSON for google.oauth2 Credentials."""
    info = json.loads(credentials.to_json())
    out = {k: info.get(k) for k in CREDENTIAL_KEYS}
    out["token_uri"] = out["token_uri"] or DEFAULT_TOKEN_URI
    out["type"] = "authorized_user"
    return out


def _require_google_auth():
    try:
        import google.auth.transport.requests  # noqa: F401
        import google.oauth2.credentials  # noqa: F401
    except ImportError:
        raise CredentialsError(
            "google-auth isn't installed in this venv: install the skill's requirements.txt again "
            "(uv pip install --python <venv python> -r requirements.txt)") from None


def load_credentials(env: Mapping[str, str] = os.environ, path: Path | None = None):
    info = load_credentials_info(env, path)
    _require_google_auth()
    from google.oauth2.credentials import Credentials

    return Credentials.from_authorized_user_info(info, scopes=SCOPES)


def estimate_units(ops: Iterable[dict[str, Any]], lists: int = 0) -> int:
    """Units a list of sync ops ({"op": "insert"|"delete"|"move", ...})
    costs, plus `lists` single-page list calls."""
    return sum(UNIT_COSTS[OP_CALLS[o["op"]]] for o in ops) + lists * UNIT_COSTS["list"]


def quota_note(units: int) -> str:
    return f"{units} (~{units / DAILY_QUOTA_UNITS:.0%} of {DAILY_QUOTA_UNITS:,}/day)"


class DataApiWriter:
    """Playlist writes for the authorized account.

    Items are dicts {"item_id", "videoId", "position", "playlistId"}; item_id
    is the Data API's playlistItem id, the handle for deleting or moving one
    occurrence of a track."""

    # Writes are billed per call, so the engine syncs by diff and verifies.
    diff_sync = True
    counts_units = True

    def __init__(self, session) -> None:
        self.session = session
        self.units_used = 0

    @classmethod
    def from_credentials(cls, credentials=None) -> "DataApiWriter":
        credentials = credentials or load_credentials()
        from google.auth.transport.requests import AuthorizedSession

        return cls(AuthorizedSession(credentials))

    # --- plumbing ---

    def _call(self, method: str, resource: str, cost: str, params: dict | None = None,
              body: dict | None = None) -> dict[str, Any]:
        self.units_used += UNIT_COSTS[cost]
        try:
            resp = self.session.request(method, f"{API_BASE}/{resource}", params=params, json=body)
        except Exception as exc:  # noqa: BLE001 - e.g. RefreshError on a revoked token
            if type(exc).__name__ == "RefreshError":
                code = str(exc.args[0] if exc.args else "").partition(":")[0]
                if code in CLIENT_ERRORS:
                    raise CredentialsError(
                        f"Google rejected the OAuth client ({code}: its secret was changed, or the client was "
                        "deleted or disabled). Download the client's current JSON from the Google Cloud console, "
                        "re-run `setup_auth.py --google` with it locally, and update "
                        f"${CREDENTIALS_ENV} where it's set.") from None
                raise CredentialsError(
                    "Google rejected the refresh token (invalid_grant: revoked, expired after 6 months "
                    "unused, or a Testing-mode app's 7-day limit). Re-run `setup_auth.py --google` locally "
                    f"and update ${CREDENTIALS_ENV} where it's set.") from None
            # requests' and google-auth's own network errors. Not retried: a
            # write whose connection dropped may have landed.
            if {c.__name__ for c in type(exc).__mro__} & {"RequestException", "TransportError"}:
                raise DataApiError(f"{method} {resource}: no response from Google ({type(exc).__name__}); "
                                   "check the network connection and try again") from None
            raise
        if 200 <= resp.status_code < 300:
            return resp.json() if resp.content else {}
        reason, message = _error_reason(resp)
        if resp.status_code == 403 and reason in QUOTA_REASONS:
            raise QuotaExceeded(f"Data API quota exhausted ({reason}); resets at midnight Pacific time. "
                                f"This run used {self.units_used} units.")
        raise DataApiError(f"{method} {resource}: HTTP {resp.status_code} {reason or ''}: {message}".strip(),
                           resp.status_code, reason)

    def _pages(self, resource: str, params: dict, max_pages: int | None = None):
        params = dict(params, maxResults=50)
        pages = 0
        while True:
            data = self._call("GET", resource, "list", params=params)
            yield from data.get("items") or []
            pages += 1
            token = data.get("nextPageToken")
            if not token or (max_pages and pages >= max_pages):
                return
            params["pageToken"] = token

    # --- reads the writer needs ---

    def channel_title(self) -> str | None:
        items = self._call("GET", "channels", "list", params={"part": "snippet", "mine": "true"}).get("items")
        return items[0]["snippet"]["title"] if items else None

    def list_my_playlists(self, max_pages: int | None = None) -> list[dict[str, Any]]:
        return [{"playlistId": p["id"], "title": p["snippet"]["title"],
                 "count": (p.get("contentDetails") or {}).get("itemCount")}
                for p in self._pages("playlists", {"part": "snippet,contentDetails", "mine": "true"}, max_pages)]

    def list_items(self, playlist_id: str) -> list[dict[str, Any]]:
        items = [_item(it) for it in self._pages("playlistItems", {"part": "snippet", "playlistId": playlist_id})]
        return sorted(items, key=lambda i: i["position"])

    # --- writes ---

    def create(self, title: str, description: str = "", privacy: str = "UNLISTED") -> str:
        body = {"snippet": {"title": title, "description": description},
                "status": {"privacyStatus": privacy.lower()}}
        return self._call("POST", "playlists", "insert", params={"part": "snippet,status"}, body=body)["id"]

    def insert(self, playlist_id: str, video_id: str, position: int | None = None) -> dict[str, Any]:
        """Add one track (at position, else at the end). Retries the 409 and
        5xx errors the API returns transiently right after a create or under
        rapid inserts."""
        snippet: dict[str, Any] = {"playlistId": playlist_id,
                                   "resourceId": {"kind": "youtube#video", "videoId": video_id}}
        if position is not None:
            snippet["position"] = position
        for attempt in range(1, INSERT_ATTEMPTS + 1):
            try:
                return _item(self._call("POST", "playlistItems", "insert", params={"part": "snippet"},
                                        body={"snippet": snippet}))
            except DataApiError as exc:
                transient = exc.status == 409 or (exc.status or 0) >= 500 or exc.reason == "SERVICE_UNAVAILABLE"
                if not transient or attempt == INSERT_ATTEMPTS:
                    raise
                time.sleep(2 * attempt)
        raise AssertionError("unreachable")

    def delete(self, item: dict[str, Any] | str) -> None:
        item_id = item["item_id"] if isinstance(item, dict) else item
        self._call("DELETE", "playlistItems", "delete", params={"id": item_id})

    def move(self, item: dict[str, Any], position: int) -> dict[str, Any]:
        body = {"id": item["item_id"], "snippet": {
            "playlistId": item["playlistId"], "position": position,
            "resourceId": {"kind": "youtube#video", "videoId": item["videoId"]}}}
        return _item(self._call("PUT", "playlistItems", "update", params={"part": "snippet"}, body=body))


    def add_all(self, playlist_id: str, video_ids: list[str]) -> None:
        """Append tracks in order: one insert each, sequentially (concurrent
        inserts are reported to land out of order)."""
        added = ytm.progress("added tracks", len(video_ids))
        for video_id in video_ids:
            self.insert(playlist_id, video_id)
            added()

    def delete_all(self, playlist_id: str, items: list[dict[str, Any]]) -> None:
        for item in items:
            self.delete(item)


def _item(raw: dict[str, Any]) -> dict[str, Any]:
    snippet = raw.get("snippet") or {}
    return {"item_id": raw.get("id"), "videoId": (snippet.get("resourceId") or {}).get("videoId"),
            "position": snippet.get("position"), "playlistId": snippet.get("playlistId")}


def _error_reason(resp) -> tuple[str | None, str]:
    try:
        err = resp.json().get("error") or {}
    except ValueError:
        return None, (resp.text or "")[:200]
    errors = err.get("errors") or [{}]
    return errors[0].get("reason") or err.get("status"), err.get("message") or ""
