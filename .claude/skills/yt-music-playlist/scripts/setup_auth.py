#!/usr/bin/env python3
"""One-time (or occasional) auth setup for playlist writes.

Reads need no auth. Playlist writes go through the YouTube Data API with a
Google OAuth refresh token (--google, --verify-google, --print-env; see
references/ytmusicapi-guide.md, "Google OAuth for playlist writes"). The
browser-cookie flow below remains, temporarily, for YTM_WRITER=browser.

Browser auth:

Wraps `ytmusicapi.setup()`, which walks the user through pasting request
headers copied from music.youtube.com in their browser's dev tools, and
writes the result to this skill's shared runtime state dir (outside the git
repo). Auth is account-level, so every playlist skill built on top of this
one shares the same auth file.

Usage:
    python3 setup_auth.py --google CLIENT_SECRET.json   # Data API consent (opens a browser)
    python3 setup_auth.py --verify-google                # check the saved token (2 quota units)
    python3 setup_auth.py --print-env                    # one line for a cloud environment's env vars
    python3 setup_auth.py                       # reuse existing browser auth if it still works
    python3 setup_auth.py --force                # redo the browser-header capture (interactive paste)
    python3 setup_auth.py --headers-file PATH     # read pasted headers from a file instead of stdin

The interactive paste (--force with no --headers-file) reads pasted lines via
input() in a loop, which goes through the terminal's canonical line buffer.
The browser's `cookie` header is often several KB on one line, which can
exceed the terminal's per-line buffer limit and stall the paste (Ctrl-D
appears to do nothing). If that happens, use --headers-file instead: paste
the copied headers into a plain text file with a text editor (no line-length
limit there), save it, and pass its path.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from ytm import AUTH_FILE, STATE_DIR, ensure_state_dir

_REQUEST_LINE_RE = re.compile(r"^(GET|POST|PUT|DELETE|HEAD|OPTIONS|PATCH) .+ HTTP/[\d.]+$")
_FETCH_HEADERS_RE = re.compile(r'^\s*fetch\(.*?"headers":\s*', re.S)


def clean_headers_raw(raw: str) -> str:
    """Strip the leading HTTP request line and blank lines.

    ytmusicapi's parser has a code path for Chrome's "key on one line, value
    on the next" copy format. A leading request line (which Firefox's "Copy
    Request Headers" includes) combined with a trailing blank line trips
    that path: it stores the request line as a pending header name and the
    blank line as its value, producing a bogus header whose name contains
    spaces/colons. Google's API rejects that with an HTML 400 page that
    ytmusicapi then fails to json-parse.

    Also accepts Chrome's "Copy as fetch (Node.js)" output, whose headers sit
    in a JSON object (`"name": "value",` lines the parser can't read), by
    rewriting that object as `name: value` lines.
    """
    fetch = _FETCH_HEADERS_RE.match(raw)
    if fetch:
        headers, _ = json.JSONDecoder().raw_decode(raw, fetch.end())
        return "\n".join(f"{name}: {value}" for name, value in headers.items())
    lines = [line for line in raw.splitlines() if line.strip() and not _REQUEST_LINE_RE.match(line.strip())]
    return "\n".join(lines)


def _strip_malformed_header_keys(auth_path) -> None:
    """Drop any saved header whose key isn't a plausible HTTP header name.

    Belt-and-suspenders for the request-line mis-parse described in
    clean_headers_raw(): catches it even if it slips in via the interactive
    (non --headers-file) paste path, which isn't pre-cleaned.
    """
    import json

    with open(auth_path, encoding="utf-8") as f:
        headers = json.load(f)
    cleaned = {k: v for k, v in headers.items() if re.match(r"^[A-Za-z0-9-]+$", k)}
    if cleaned != headers:
        dropped = set(headers) - set(cleaned)
        print(f"  dropped malformed header key(s): {dropped}")
        with open(auth_path, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, indent=4, sort_keys=True)


def verify(auth_path: str) -> bool:
    from ytmusicapi import YTMusic

    try:
        yt = YTMusic(auth_path)
        results = yt.search("Max Richter", filter="songs", limit=1)
    except Exception as exc:  # noqa: BLE001
        print(f"  auth check failed: {exc}")
        return False
    if not results:
        print("  auth check: search returned no results (unexpected, but auth call succeeded)")
        return True
    print(f"  auth check OK — sample result: {results[0].get('title')!r}")
    return True


def _write_private(path, text: str) -> None:
    """Write text to path readable only by its owner (0600)."""
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o600)


def google_consent(client_secret_path: str) -> int:
    """Run the OAuth consent in a browser and save the refresh token."""
    import youtube_api

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("google-auth-oauthlib isn't installed. It's needed only for this one-time consent:\n"
              "  <venv>/bin/python3 -m pip install -r requirements-setup.txt\n"
              "  (or: uv pip install --python <venv python> -r requirements-setup.txt)", file=sys.stderr)
        return 1
    flow = InstalledAppFlow.from_client_secrets_file(client_secret_path, youtube_api.SCOPES)
    print("Opening a browser for Google consent. Sign in to the account that has YouTube Music, and if "
          "asked to choose a channel, pick the one YouTube Music uses. An 'unverified app' warning is "
          "expected for your own app: Advanced -> Go to <app>.")
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    info = youtube_api.authorized_user_info(credentials)
    if not info.get("refresh_token"):
        print("Google returned no refresh token; revoke the app at myaccount.google.com/permissions "
              "and run this again.", file=sys.stderr)
        return 1
    path = youtube_api.credentials_file()
    _write_private(path, json.dumps(info, indent=2) + "\n")
    print(f"Saved Data API credentials to {path} (mode 0600).")
    return verify_google()


def verify_google() -> int:
    """Two cheap calls (2 units): the channel, and the first page of its playlists."""
    import youtube_api

    try:
        writer = youtube_api.DataApiWriter.from_credentials()
        channel = writer.channel_title()
        playlists = writer.list_my_playlists(max_pages=1)
    except (youtube_api.CredentialsError, youtube_api.DataApiError, youtube_api.QuotaExceeded) as exc:
        print(f"Data API check failed: {exc}", file=sys.stderr)
        return 1
    if channel is None:
        print("Data API check: this account has no YouTube channel, which creating playlists needs. "
              "Create one at youtube.com (or re-consent and pick the brand-account channel).", file=sys.stderr)
        return 1
    print(f"Data API check OK: channel {channel!r}, {len(playlists)} playlist(s) on the first page.")
    return 0


def print_env() -> int:
    """Print the credentials as one env-var line, for a cloud environment."""
    import youtube_api

    try:
        info = youtube_api.load_credentials_info(env={})
    except youtube_api.CredentialsError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("Warning: this line is a credential for your real Google account's YouTube "
          "(manage playlists, videos, comments, subscriptions; not Gmail or Drive). Paste it only "
          "into a personal cloud environment's environment variables. Revoke at "
          "myaccount.google.com/permissions.", file=sys.stderr)
    print(f"{youtube_api.CREDENTIALS_ENV}={json.dumps(info, separators=(',', ':'))}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--google", metavar="CLIENT_SECRET_JSON",
                        help="run Google OAuth consent with this Desktop OAuth client file and save the "
                        "Data API refresh token (needs requirements-setup.txt)")
    parser.add_argument("--verify-google", action="store_true",
                        help="check the saved Data API credentials (2 quota units)")
    parser.add_argument("--print-env", action="store_true",
                        help="print the Data API credentials as one YTM_GOOGLE_OAUTH_JSON=... line")
    parser.add_argument("--force", action="store_true", help="redo browser-header capture even if a working auth file exists")
    parser.add_argument(
        "--headers-file",
        metavar="PATH",
        help="read pasted request headers from this file instead of prompting interactively "
        "(avoids the terminal's per-line paste limit; see module docstring)",
    )
    args = parser.parse_args()

    if args.google:
        return google_consent(args.google)
    if args.verify_google:
        return verify_google()
    if args.print_env:
        return print_env()

    ensure_state_dir()
    print(f"State dir: {STATE_DIR}")

    if AUTH_FILE.exists() and not args.force:
        print(f"Found existing auth file at {AUTH_FILE}, verifying...")
        if verify(str(AUTH_FILE)):
            print("Existing auth is valid. Nothing to do (pass --force to redo).")
            return 0
        print("Existing auth is stale. Re-running the capture flow.")

    print()
    print("Follow the prompts below. In short:")
    print("  1. Open music.youtube.com in your browser, logged in.")
    print("  2. Open DevTools (Cmd+Option+I) -> Network tab.")
    print("  3. Reload / click around; filter requests for 'browse'.")
    print("  4. Click a POST request with status 200.")
    print("  5. Copy the request headers (Firefox: right-click -> Copy > Copy Request Headers;")
    print("     Chrome/Edge: right-click -> Copy > Copy as fetch (Node.js), with --headers-file).")
    if args.headers_file:
        print(f"  6. Already saved to {args.headers_file} — reading from there.")
    else:
        print("  6. Paste them when prompted, then press Ctrl-D (or enter a blank line) to finish.")
        print("     (If the paste stalls — the cookie header is often too long for the terminal's")
        print("     line buffer — Ctrl-C out and rerun with --headers-file instead: paste into a")
        print("     text file, save it, then pass its path.)")
    print()

    from ytmusicapi import setup

    headers_raw = None
    if args.headers_file:
        with open(args.headers_file, encoding="utf-8") as f:
            headers_raw = clean_headers_raw(f.read())

    setup(filepath=str(AUTH_FILE), headers_raw=headers_raw)
    _strip_malformed_header_keys(AUTH_FILE)

    print()
    print("Verifying new auth file...")
    if not verify(str(AUTH_FILE)):
        print("Auth capture did not verify. Check the headers and try again with --force.")
        return 1

    print(f"Auth saved to {AUTH_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
