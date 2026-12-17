"""Tests for setup_auth's header cleanup (run: python3 -m unittest discover scripts)."""
import unittest

from setup_auth import clean_headers_raw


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


if __name__ == "__main__":
    unittest.main()
