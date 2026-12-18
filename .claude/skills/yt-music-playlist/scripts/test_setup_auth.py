"""Tests for setup_auth's header cleanup and Google credential helpers (run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import youtube_api
from setup_auth import clean_headers_raw
from test_youtube_api import CREDS


class CleanHeadersRawTest(unittest.TestCase):
    def test_chrome_fetch_copy_becomes_header_lines(self):
        raw = '''fetch("https://music.youtube.com/youtubei/v1/browse?prettyPrint=false", {
  "headers": {
    "x-goog-authuser": "0",
    "cookie": "SID=abc; PREF=f6={}&tz=x"
  },
  "body": "{}",
  "method": "POST"
});'''
        self.assertEqual(clean_headers_raw(raw), "x-goog-authuser: 0\ncookie: SID=abc; PREF=f6={}&tz=x")


class SetupAuthGoogleTest(unittest.TestCase):
    def test_print_env_round_trips(self):
        import setup_auth

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "google-oauth.json"
            path.write_text(json.dumps(CREDS))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(youtube_api, "credentials_file", return_value=path), \
                 contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(setup_auth.print_env(), 0)
        name, _, value = out.getvalue().strip().partition("=")
        self.assertEqual(name, "YTM_GOOGLE_OAUTH_JSON")
        self.assertEqual(json.loads(value), CREDS)
        self.assertNotIn("\n", out.getvalue().strip())
        self.assertIn("Warning", err.getvalue())

    def test_write_private_is_owner_only(self):
        import setup_auth

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "google-oauth.json"
            setup_auth._write_private(path, "{}")
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_help_lists_google(self):
        import setup_auth

        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["setup_auth.py", "--help"]), contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit):
                setup_auth.main()
        self.assertIn("--google", out.getvalue())


if __name__ == "__main__":
    unittest.main()
