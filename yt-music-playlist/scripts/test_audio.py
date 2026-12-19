"""Tests for audio's voice verdicts and model downloads
(run: python3 -m unittest discover scripts)."""
import hashlib
import io
import os
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import audio


class VoiceVerdictFallbackTest(unittest.TestCase):
    def verdict(self, *args):
        verdicts = {"WTEk8floVOE": {"verdict": "ok", "label": "Kiasmos - Flown"}}
        features = {"WTEk8floVOE": {"duration": 236}}
        with mock.patch.object(audio, "load_voice_verdicts", return_value=verdicts), \
             mock.patch.object(audio, "load_features_cache", return_value=features):
            return audio.voice_verdict(*args)

    def test_own_verdict(self):
        self.assertEqual(self.verdict("WTEk8floVOE"), "ok")

    def test_other_upload_inherits_verdict(self):
        self.assertEqual(self.verdict("W5iBcJqudtw", "Kiasmos - Flown", 237), "ok")

    def test_other_length_or_version_does_not(self):
        self.assertIsNone(self.verdict("W5iBcJqudtw", "Kiasmos - Flown", 300))
        self.assertIsNone(self.verdict("W5iBcJqudtw", "Kiasmos - Flown (Edit)", 236))
        self.assertIsNone(self.verdict("W5iBcJqudtw"))


class DownloadContextTest(unittest.TestCase):
    def test_uses_certifi_bundle_by_default(self):
        env = {k: v for k, v in os.environ.items() if k not in ("SSL_CERT_FILE", "SSL_CERT_DIR")}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertIsInstance(audio._download_context(), ssl.SSLContext)

    def test_respects_user_cert_env(self):
        for var in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
            with mock.patch.dict(os.environ, {var: "/etc/ssl/custom"}):
                self.assertIsNone(audio._download_context())

    def test_without_certifi(self):
        env = {k: v for k, v in os.environ.items() if k not in ("SSL_CERT_FILE", "SSL_CERT_DIR")}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.dict("sys.modules", {"certifi": None}):
            self.assertIsNone(audio._download_context())


class EnsureModelsTest(unittest.TestCase):
    def test_passes_context_to_urlopen(self):
        payload = b"model bytes"
        models = {"m.pb": ("heads/m", hashlib.sha256(payload).hexdigest())}
        context = object()
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(audio, "MODELS_DIR", Path(tmp)), \
             mock.patch.object(audio, "MODELS", models), \
             mock.patch.object(audio, "_download_context", return_value=context), \
             mock.patch("urllib.request.urlopen", return_value=io.BytesIO(payload)) as urlopen, \
             mock.patch("builtins.print"):
            audio.ensure_models()
            self.assertEqual((Path(tmp) / "m.pb").read_bytes(), payload)
        urlopen.assert_called_once()
        self.assertIs(urlopen.call_args.kwargs["context"], context)


if __name__ == "__main__":
    unittest.main()
