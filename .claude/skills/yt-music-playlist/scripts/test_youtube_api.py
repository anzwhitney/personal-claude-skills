"""DataApiWriter request shapes, paging, errors and quota accounting, and the
credential loading, against a fake HTTP session: no network, no real
credentials (run: python3 -m unittest discover scripts)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import youtube_api
from youtube_api import CredentialsError, DataApiError, DataApiWriter, QuotaExceeded

try:
    import google.oauth2.credentials  # noqa: F401
    HAVE_GOOGLE_AUTH = True
except ImportError:  # requirements.txt not yet reinstalled into this venv
    HAVE_GOOGLE_AUTH = False

CREDS = {"client_id": "cid.apps.googleusercontent.com", "client_secret": "s3cr3t-value",
         "refresh_token": "1//r3fr3sh-value", "token_uri": "https://oauth2.googleapis.com/token",
         "type": "authorized_user"}


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body
        self.content = b"" if body is None else json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return self._body


def error(status, reason, message="nope"):
    return FakeResponse(status, {"error": {"code": status, "message": message, "errors": [{"reason": reason}]}})


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, params=None, json=None):
        self.calls.append({"method": method, "url": url, "params": params, "json": json})
        return self.responses.pop(0)


def item(item_id, video_id, position, playlist_id="PL1"):
    return {"id": item_id, "snippet": {"playlistId": playlist_id, "position": position,
                                       "resourceId": {"kind": "youtube#video", "videoId": video_id}}}


class RequestShapesTest(unittest.TestCase):
    def test_create_maps_privacy(self):
        session = FakeSession(FakeResponse(200, {"id": "PLnew"}))
        writer = DataApiWriter(session)
        self.assertEqual(writer.create("Ketamine — Water", "desc", "UNLISTED"), "PLnew")
        call = session.calls[0]
        self.assertEqual((call["method"], call["url"]), ("POST", f"{youtube_api.API_BASE}/playlists"))
        self.assertEqual(call["params"], {"part": "snippet,status"})
        self.assertEqual(call["json"], {"snippet": {"title": "Ketamine — Water", "description": "desc"},
                                        "status": {"privacyStatus": "unlisted"}})
        self.assertEqual(writer.units_used, 50)

    def test_insert_with_position(self):
        session = FakeSession(FakeResponse(200, item("it1", "hOpEhOpE123", 3)))
        got = DataApiWriter(session).insert("PL1", "hOpEhOpE123", position=3)
        self.assertEqual(got, {"item_id": "it1", "videoId": "hOpEhOpE123", "position": 3, "playlistId": "PL1"})
        self.assertEqual(session.calls[0]["json"], {"snippet": {
            "playlistId": "PL1", "position": 3, "resourceId": {"kind": "youtube#video", "videoId": "hOpEhOpE123"}}})

    def test_insert_at_end_sends_no_position(self):
        session = FakeSession(FakeResponse(200, item("it1", "v" * 11, 0)))
        DataApiWriter(session).insert("PL1", "v" * 11)
        self.assertNotIn("position", session.calls[0]["json"]["snippet"])

    def test_delete(self):
        session = FakeSession(FakeResponse(204))
        writer = DataApiWriter(session)
        writer.delete("it9")
        self.assertEqual(session.calls[0]["method"], "DELETE")
        self.assertEqual(session.calls[0]["params"], {"id": "it9"})
        self.assertEqual(writer.units_used, 50)

    def test_move_resends_playlist_and_resource(self):
        session = FakeSession(FakeResponse(200, item("it2", "w" * 11, 0)))
        DataApiWriter(session).move({"item_id": "it2", "videoId": "w" * 11, "playlistId": "PL1", "position": 4}, 0)
        call = session.calls[0]
        self.assertEqual(call["method"], "PUT")
        self.assertEqual(call["json"], {"id": "it2", "snippet": {
            "playlistId": "PL1", "position": 0, "resourceId": {"kind": "youtube#video", "videoId": "w" * 11}}})

    def test_no_playlist_delete_method(self):
        self.assertFalse([m for m in dir(DataApiWriter) if "playlist" in m.lower() and "delete" in m.lower()])


class ListingTest(unittest.TestCase):
    def test_list_items_paginates_and_sorts(self):
        session = FakeSession(
            FakeResponse(200, {"items": [item("b", "v2" + "x" * 9, 1)], "nextPageToken": "T2"}),
            FakeResponse(200, {"items": [item("a", "v1" + "x" * 9, 0)]}))
        writer = DataApiWriter(session)
        items = writer.list_items("PL1")
        self.assertEqual([i["item_id"] for i in items], ["a", "b"])
        self.assertEqual(session.calls[1]["params"]["pageToken"], "T2")
        self.assertEqual(session.calls[0]["params"]["maxResults"], 50)
        self.assertEqual(writer.units_used, 2)

    def test_list_my_playlists(self):
        session = FakeSession(FakeResponse(200, {"items": [
            {"id": "PL1", "snippet": {"title": "One"}, "contentDetails": {"itemCount": 12}}]}))
        self.assertEqual(DataApiWriter(session).list_my_playlists(),
                         [{"playlistId": "PL1", "title": "One", "count": 12}])
        self.assertEqual(session.calls[0]["params"]["mine"], "true")

    def test_channel_title(self):
        session = FakeSession(FakeResponse(200, {"items": [{"snippet": {"title": "Anz"}}]}))
        self.assertEqual(DataApiWriter(session).channel_title(), "Anz")


class ErrorsTest(unittest.TestCase):
    def test_quota_exceeded(self):
        for reason in ("quotaExceeded", "dailyLimitExceeded"):
            with self.assertRaisesRegex(QuotaExceeded, "resets at midnight"):
                DataApiWriter(FakeSession(error(403, reason))).delete("x")

    def test_other_403_is_not_quota(self):
        with self.assertRaises(DataApiError) as ctx:
            DataApiWriter(FakeSession(error(403, "playlistItemsNotAccessible"))).delete("x")
        self.assertEqual((ctx.exception.status, ctx.exception.reason), (403, "playlistItemsNotAccessible"))

    @mock.patch("time.sleep")
    def test_insert_retries_transient_409(self, sleep):
        session = FakeSession(error(409, "SERVICE_UNAVAILABLE"), FakeResponse(200, item("i", "v" * 11, 0)))
        writer = DataApiWriter(session)
        self.assertEqual(writer.insert("PL1", "v" * 11)["item_id"], "i")
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(writer.units_used, 100)

    @mock.patch("time.sleep")
    def test_insert_gives_up_after_three(self, sleep):
        session = FakeSession(*[error(503, "backendError")] * 3)
        with self.assertRaises(DataApiError):
            DataApiWriter(session).insert("PL1", "v" * 11)
        self.assertEqual(len(session.calls), 3)

    @mock.patch("time.sleep")
    def test_insert_does_not_retry_a_bad_video(self, sleep):
        session = FakeSession(error(404, "videoNotFound"))
        with self.assertRaises(DataApiError):
            DataApiWriter(session).insert("PL1", "v" * 11)
        self.assertEqual(len(session.calls), 1)

    def test_revoked_token_says_how_to_fix(self):
        RefreshError = type("RefreshError", (Exception,), {})
        session = mock.Mock()
        session.request.side_effect = RefreshError("invalid_grant: Token has been expired or revoked.")
        with self.assertRaisesRegex(youtube_api.CredentialsError, "setup_auth.py --google"):
            DataApiWriter(session).delete("x")

    def test_bad_client_secret_is_not_called_a_revoked_token(self):
        # google-auth's args for this error, as captured live
        RefreshError = type("RefreshError", (Exception,), {})
        session = mock.Mock()
        session.request.side_effect = RefreshError("invalid_client: The provided client secret is invalid.",
                                                   "invalid_client")
        with self.assertRaisesRegex(CredentialsError, "rejected the OAuth client") as ctx:
            DataApiWriter(session).delete("x")
        self.assertNotIn("refresh token", str(ctx.exception))

    def test_dropped_connection_is_a_data_api_error_and_not_retried(self):
        from requests.exceptions import ConnectionError as RequestsConnectionError

        session = mock.Mock()
        session.request.side_effect = RequestsConnectionError("Remote end closed connection")
        with self.assertRaisesRegex(DataApiError, "no response from Google"):
            DataApiWriter(session).insert("PL1", "v" * 11)
        self.assertEqual(session.request.call_count, 1)


class EstimateTest(unittest.TestCase):
    def test_units(self):
        ops = [{"op": "insert"}, {"op": "delete"}, {"op": "move"}]
        self.assertEqual(youtube_api.estimate_units(ops), 150)
        self.assertEqual(youtube_api.estimate_units(ops, lists=1), 151)
        self.assertIn("10,000/day", youtube_api.quota_note(2000))


class CredentialsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "google-oauth.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_env_wins_over_file(self):
        self.path.write_text(json.dumps({**CREDS, "client_id": "from-file"}))
        info = youtube_api.load_credentials_info({"YTM_GOOGLE_OAUTH_JSON": json.dumps(CREDS)}, self.path)
        self.assertEqual(info["client_id"], CREDS["client_id"])

    @unittest.skipUnless(HAVE_GOOGLE_AUTH, "google-auth not installed (pip install -r requirements.txt)")
    def test_file_round_trip_builds_credentials(self):
        self.path.write_text(json.dumps(CREDS))
        creds = youtube_api.load_credentials({}, self.path)
        self.assertEqual(creds.refresh_token, CREDS["refresh_token"])
        self.assertEqual(youtube_api.authorized_user_info(creds), CREDS)

    def test_missing_everywhere(self):
        with self.assertRaisesRegex(CredentialsError, "setup_auth.py --google"):
            youtube_api.load_credentials_info({}, self.path)

    def test_malformed_env_never_echoes_the_value(self):
        for raw in ('{"refresh_token": "1//r3fr3sh-value", ', json.dumps({"refresh_token": "1//r3fr3sh-value"})):
            with self.assertRaises(CredentialsError) as ctx:
                youtube_api.load_credentials_info({"YTM_GOOGLE_OAUTH_JSON": raw}, self.path)
            self.assertNotIn("r3fr3sh", str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)
            self.assertTrue(ctx.exception.__suppress_context__ or ctx.exception.__context__ is None)

    def test_token_uri_defaults(self):
        info = youtube_api.load_credentials_info(
            {"YTM_GOOGLE_OAUTH_JSON": json.dumps({k: v for k, v in CREDS.items() if k != "token_uri"})}, self.path)
        self.assertEqual(info["token_uri"], youtube_api.DEFAULT_TOKEN_URI)


if __name__ == "__main__":
    unittest.main()
