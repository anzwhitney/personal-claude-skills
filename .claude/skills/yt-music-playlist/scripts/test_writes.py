"""Live create/sync/prune against fake writers: the Data API path syncs by
diff and verifies, the browser fallback makes the old ytmusicapi calls
(run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_playlist
import ytm
from test_resolve import FakeClient, song

SONGS = [
    song("aaaaaaaaaa1", "Max Cooper", "Hope", "Emergence", 301),
    song("bbbbbbbbbb2", "Max Cooper", "Four Tones Reflected", "Feeling Is Structure", 429),
    song("cccccccccc3", "Kiasmos", "Flown", "Kiasmos", 236),
    song("dddddddddd4", "Nils Frahm", "Says", "Spaces", 500),
]
QUERIES = {"aaaaaaaaaa1": "Max Cooper - Hope", "bbbbbbbbbb2": "Max Cooper - Four Tones Reflected",
           "cccccccccc3": "Kiasmos - Flown", "dddddddddd4": "Nils Frahm - Says"}


class FakeWriter:
    """An in-memory Data API writer."""

    diff_sync = True
    counts_units = True

    def __init__(self, playlists=None, scramble_inserts=False):
        self._n = 0
        self.playlists = {pid: [self._new(pid, v) for v in vids] for pid, vids in (playlists or {}).items()}
        self.calls = []
        self.units_used = 0
        self.scramble_inserts = scramble_inserts

    def _new(self, pid, vid):
        self._n += 1
        return {"item_id": f"it{self._n}", "videoId": vid, "playlistId": pid}

    def list_my_playlists(self):
        self.units_used += 1
        return [{"playlistId": p, "title": p, "count": len(v)} for p, v in self.playlists.items()]

    def list_items(self, pid):
        self.calls.append(("list", pid))
        self.units_used += 1
        return [dict(i, position=n) for n, i in enumerate(self.playlists[pid])]

    def create(self, title, description="", privacy="UNLISTED"):
        self.calls.append(("create", title, privacy))
        self.units_used += 50
        self.playlists["PLnew"] = []
        return "PLnew"

    def insert(self, pid, vid, position=None):
        self.calls.append(("insert", vid, position))
        self.units_used += 50
        items = self.playlists[pid]
        if self.scramble_inserts and position is None and items:
            position = 0  # land at the top, as rapid inserts sometimes do
        items.insert(len(items) if position is None else position, self._new(pid, vid))

    def add_all(self, pid, vids):
        for v in vids:
            self.insert(pid, v)

    def delete(self, item):
        self.calls.append(("delete", item["videoId"]))
        self.units_used += 50
        for items in self.playlists.values():
            items[:] = [i for i in items if i["item_id"] != item["item_id"]]

    def delete_all(self, pid, items):
        for item in items:
            self.delete(item)

    def move(self, item, position):
        self.calls.append(("move", item["videoId"], position))
        self.units_used += 50
        items = self.playlists[item["playlistId"]]
        moving = next(i for i in items if i["item_id"] == item["item_id"])
        items.remove(moving)
        items.insert(position, moving)

    def vids(self, pid):
        return [i["videoId"] for i in self.playlists[pid]]


class Reader(FakeClient):
    def __init__(self, playlists=None, unavailable=()):
        super().__init__(songs=SONGS)
        self.playlists = playlists or {}
        self.unavailable = set(unavailable)

    def get_playlist(self, pid, limit=None):
        by_id = {s["videoId"]: s for s in SONGS}
        return {"title": pid, "tracks": [{**by_id[v], "setVideoId": None, "isAvailable": v not in self.unavailable}
                                         for v in self.playlists.get(pid, [])]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR
        ytm.STATE_DIR = Path(self.tmp.name)
        ytm.CATALOG_CACHE_FILE = ytm.STATE_DIR / "catalog-cache.json"
        self.plan = Path(self.tmp.name) / "plan.json"

    def tearDown(self):
        ytm.CATALOG_CACHE_FILE, ytm.STATE_DIR = self._orig
        self.tmp.cleanup()

    def write_plan(self, vids):
        self.plan.write_text(json.dumps({"title": "T", "phases": [
            {"name": "Tracks", "tracks": [{"query": QUERIES[v], "videoId": v} for v in vids]}]}))

    def run_cmd(self, fn, *args, **kwargs):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = fn(*args, check_lyrics=False, check_audio=False, **kwargs)
        return rc, out.getvalue()

    def create(self, writer, vids):
        self.write_plan(vids)
        return self.run_cmd(build_playlist.cmd_plan, Reader(), str(self.plan), build_playlist.load_protocol(None),
                            None, dry_run=False, writer_factory=lambda: writer)

    def sync(self, writer, live, vids, dry_run=False, **kw):
        self.write_plan(vids)
        reader = Reader({"PL1": live})
        return self.run_cmd(build_playlist.cmd_sync, reader, "PL1", str(self.plan), build_playlist.load_protocol(None),
                            None, dry_run=dry_run, writer_factory=lambda: writer, **kw)



class WritesTest(Base):
    def test_create_inserts_in_order_and_reports_units(self):
        writer = FakeWriter()
        rc, out = self.create(writer, ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(writer.vids("PLnew"), ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"])
        self.assertEqual(writer.calls[0], ("create", "T", "UNLISTED"))
        self.assertEqual([c[1] for c in writer.calls if c[0] == "insert"], ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"])
        self.assertIn("Data API units used: 201 (~2% of 10,000/day)", out)

    def test_create_that_fails_partway_names_the_playlist(self):
        writer = FakeWriter()
        writer.add_all = mock.Mock(side_effect=build_playlist.QuotaExceeded("quota exhausted"))
        self.write_plan(["aaaaaaaaaa1"])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(build_playlist.QuotaExceeded):
                build_playlist.cmd_plan(Reader(), str(self.plan), build_playlist.load_protocol(None), None,
                                        dry_run=False, check_lyrics=False, check_audio=False,
                                        writer_factory=lambda: writer)
        self.assertIn("list=PLnew", out.getvalue())
        self.assertIn("--sync PLnew", err.getvalue())

    def test_approximate_matches_stay_pinned_when_the_quota_runs_out(self):
        real = build_playlist.build_timeline

        def approximate(*args, **kwargs):
            phases, issues = real(*args, **kwargs)
            phases[0]["tracks"][0]["match"]["status"] = "close"
            return phases, issues

        for command, args in ((build_playlist.cmd_plan, ()), (build_playlist.cmd_sync, ("PL1",))):
            with self.subTest(command.__name__), mock.patch.object(build_playlist, "build_timeline", approximate):
                self.plan.write_text(json.dumps({"phases": [{"name": "Tracks", "tracks": ["Max Cooper - Hope"]}]}))
                writer = FakeWriter({"PL1": []})
                writer.insert = mock.Mock(side_effect=build_playlist.QuotaExceeded("quota exhausted"))
                with self.assertRaises(build_playlist.QuotaExceeded):
                    self.run_cmd(command, Reader({"PL1": []}), *args, str(self.plan),
                                 build_playlist.load_protocol(None), None, dry_run=False, writer_factory=lambda: writer)
                self.assertEqual(json.loads(self.plan.read_text())["phases"][0]["tracks"][0]["videoId"], "aaaaaaaaaa1")

    def test_missing_credentials_print_one_line_not_a_traceback(self):
        script = Path(build_playlist.__file__)
        env = {k: v for k, v in os.environ.items() if not k.startswith("YTM_")}
        proc = subprocess.run([sys.executable, str(script), "--list-playlists"], capture_output=True, text=True,
                              env={**env, "YTM_STATE_DIR": self.tmp.name, "YTM_DATA_DIR": self.tmp.name})
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(proc.stderr.startswith("error: No Data API credentials"), proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_create_repairs_out_of_order_inserts(self):
        writer = FakeWriter(scramble_inserts=True)
        with mock.patch.object(build_playlist.time, "sleep") as sleep:
            rc, out = self.create(writer, ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"])
        self.assertEqual(writer.vids("PLnew"), ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"])
        self.assertIn("repairing", out)
        self.assertEqual(sleep.call_count, build_playlist.VERIFY_READS - 1)

    def _lag_after_writes(self, writer, stale_reads):
        """Make the next `stale_reads` lists after each write return the
        playlist as it was before that write."""
        real_list, state = writer.list_items, {"left": 0, "old": None}

        def wrap(name):
            real = getattr(writer, name)

            def call(*args):
                if not state["left"]:
                    state["old"] = real_list("PL1")
                state["left"] = stale_reads
                return real(*args)
            setattr(writer, name, call)

        for name in ("insert", "delete", "move"):
            wrap(name)

        def lagging(pid):
            if state["left"]:
                state["left"] -= 1
                return state["old"]
            return real_list(pid)
        writer.list_items = lagging

    def test_no_false_warning_when_the_read_after_a_repair_is_stale(self):
        target = ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"]
        writer = FakeWriter({"PL1": ["bbbbbbbbbb2", "aaaaaaaaaa1", "cccccccccc3"]})
        self._lag_after_writes(writer, 1)
        err = io.StringIO()
        with mock.patch.object(build_playlist.time, "sleep"), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(build_playlist._verify_order(writer, "PL1", target))
        self.assertEqual(writer.vids("PL1"), target)
        self.assertEqual(err.getvalue(), "")

    def test_sync_waits_out_several_stale_lists(self):
        live = ["aaaaaaaaaa1", "bbbbbbbbbb2"]
        writer = FakeWriter({"PL1": live})
        self._lag_after_writes(writer, 3)
        with mock.patch.object(build_playlist.time, "sleep"):
            rc, out = self.sync(writer, live, ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"])
        self.assertEqual(writer.vids("PL1"), ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"])
        self.assertNotIn("repairing", out)

    def test_does_not_repair_while_reads_disagree(self):
        target = ["aaaaaaaaaa1", "bbbbbbbbbb2"]
        writer = FakeWriter({"PL1": target})
        items = writer.list_items("PL1")
        writer.list_items = mock.Mock(side_effect=[items[:n % 2] for n in range(build_playlist.VERIFY_READS)])
        writer.calls.clear()
        with mock.patch.object(build_playlist.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(build_playlist._verify_order(writer, "PL1", target))
        self.assertEqual(writer.calls, [])

    def test_verify_waits_out_a_stale_list_instead_of_repairing(self):
        target = ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"]
        writer = FakeWriter({"PL1": target})
        real_list = writer.list_items
        lists = []

        def lagging_list(pid):
            items = real_list(pid)
            lists.append(pid)
            return items[:-1] if len(lists) == 1 else items  # first read misses the last insert

        writer.list_items = lagging_list
        with mock.patch.object(build_playlist.time, "sleep"):
            self.assertTrue(build_playlist._verify_order(writer, "PL1", target))
        self.assertEqual(writer.vids("PL1"), target)
        self.assertFalse([c for c in writer.calls if c[0] in ("insert", "delete", "move")])

    def test_sync_applies_only_the_diff(self):
        live = ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"]
        writer = FakeWriter({"PL1": live})
        rc, out = self.sync(writer, live, ["aaaaaaaaaa1", "dddddddddd4", "cccccccccc3"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(writer.vids("PL1"), ["aaaaaaaaaa1", "dddddddddd4", "cccccccccc3"])
        self.assertEqual([c for c in writer.calls if c[0] != "list"],
                         [("delete", "bbbbbbbbbb2"), ("insert", "dddddddddd4", 1)])
        self.assertIn("applied 2 edit(s)", out)
        self.assertIn("Data API units used: 102", out)  # list + 2 writes + verify list

    def test_sync_dry_run_lists_ops_and_cost_without_a_writer(self):
        live = ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"]

        def no_writer():
            raise AssertionError("dry-run built a writer")

        rc, out = self.sync(no_writer, live, ["aaaaaaaaaa1", "dddddddddd4", "cccccccccc3"], dry_run=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("A live sync would apply 2 edit(s), ~102 (~1% of 10,000/day) Data API units", out)
        self.assertIn("remove  Max Cooper - Four Tones Reflected [bbbbbbbbbb2]", out)
        self.assertIn("insert  Nils Frahm - Says [dddddddddd4] at 2", out)

    def test_sync_dry_run_estimate_equals_ops_times_50_plus_lists(self):
        live = ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"]
        rc, out = self.sync(None, live, ["cccccccccc3", "aaaaaaaaaa1", "bbbbbbbbbb2"], dry_run=True)
        self.assertIn("would apply 1 edit(s), ~52 ", out)

    def test_full_replace(self):
        live = ["aaaaaaaaaa1", "bbbbbbbbbb2"]
        writer = FakeWriter({"PL1": live})
        rc, out = self.sync(writer, live, ["aaaaaaaaaa1", "bbbbbbbbbb2"], full_replace=True)
        self.assertEqual(writer.vids("PL1"), ["aaaaaaaaaa1", "bbbbbbbbbb2"])
        self.assertEqual([c[0] for c in writer.calls if c[0] != "list"], ["insert", "insert", "delete", "delete"])

    def test_quota_warning(self):
        live = ["aaaaaaaaaa1", "bbbbbbbbbb2"]
        writer = FakeWriter({"PL1": live})
        with mock.patch.dict(os.environ, {"YTM_QUOTA_WARN_UNITS": "100"}):
            _, out = self.sync(writer, live, ["cccccccccc3", "dddddddddd4"])
        self.assertIn("over YTM_QUOTA_WARN_UNITS=100", out)
        self.assertEqual(writer.vids("PL1"), ["cccccccccc3", "dddddddddd4"])  # warned, not blocked

    def test_dry_run_says_when_a_create_needs_several_days(self):
        self.write_plan(["aaaaaaaaaa1", "bbbbbbbbbb2"])
        args = Reader(), str(self.plan), build_playlist.load_protocol(None), None, True
        _, out = self.run_cmd(build_playlist.cmd_plan, *args)
        self.assertIn("would use ~151 ", out)
        self.assertNotIn("more than one day's quota", out)
        with mock.patch.object(build_playlist, "DAILY_QUOTA_UNITS", 100):
            _, out = self.run_cmd(build_playlist.cmd_plan, *args)
            self.assertIn("takes about 2 days", out)
            self.assertIn("YTM_WRITER=browser", out)
            with mock.patch.dict(os.environ, {"YTM_WRITER": "browser"}):
                _, out = self.run_cmd(build_playlist.cmd_plan, *args)
        self.assertIn("would use no Data API units", out)
        self.assertNotIn("more than one day's quota", out)

    def test_playlist_built_over_several_days(self):
        """Each run stops at the quota; the next sync adds what's missing."""
        class Limited(FakeWriter):
            left = 3  # creates + inserts still allowed today

            def _spend(self):
                if not self.left:
                    raise build_playlist.QuotaExceeded("quota exhausted")
                self.left -= 1

            def create(self, *args, **kwargs):
                self._spend()
                return super().create(*args, **kwargs)

            def insert(self, *args, **kwargs):
                self._spend()
                return super().insert(*args, **kwargs)

        want = ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3", "dddddddddd4"]
        writer = Limited()
        with self.assertRaises(build_playlist.QuotaExceeded):
            self.create(writer, want)
        self.assertEqual(writer.vids("PLnew"), want[:2])

        def sync():
            return self.run_cmd(build_playlist.cmd_sync, Reader({"PLnew": writer.vids("PLnew")}), "PLnew",
                                str(self.plan), build_playlist.load_protocol(None), None, False,
                                writer_factory=lambda: writer)

        writer.left = 1
        with self.assertRaises(build_playlist.QuotaExceeded):
            sync()
        self.assertEqual(writer.vids("PLnew"), want[:3])
        writer.left = 3
        self.assertEqual(sync()[0], 0)
        self.assertEqual(writer.vids("PLnew"), want)

    def test_prune_deletes_unavailable_items_by_item_id(self):
        writer = FakeWriter({"PL1": ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"]})
        reader = Reader({"PL1": ["aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3"]}, unavailable={"bbbbbbbbbb2"})
        with contextlib.redirect_stdout(io.StringIO()):
            build_playlist.cmd_prune_unavailable(reader, ["PL1"], dry_run=False, writer_factory=lambda: writer)
        self.assertEqual(writer.vids("PL1"), ["aaaaaaaaaa1", "cccccccccc3"])

    def test_list_playlists_uses_the_writer(self):
        writer = FakeWriter({"PL1": []})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build_playlist.cmd_list_playlists(lambda: writer)
        self.assertEqual(json.loads(out.getvalue()), [{"playlistId": "PL1", "title": "PL1", "count": 0}])


class BrowserWriterTest(Base):
    """YTM_WRITER=browser keeps the old ytmusicapi calls."""

    def browser(self, tracks):
        writer = ytm.BrowserWriter.__new__(ytm.BrowserWriter)
        writer.yt = mock.Mock()
        writer.yt.get_playlist.return_value = {"tracks": tracks}
        writer.yt.create_playlist.return_value = "PLnew"
        writer.yt.add_playlist_items.return_value = {"status": "STATUS_SUCCEEDED", "playlistEditResults": []}
        writer.yt.remove_playlist_items.return_value = "STATUS_SUCCEEDED"
        return writer

    def test_create_is_one_batch_add(self):
        writer = self.browser([])
        rc, out = self.create(writer, ["aaaaaaaaaa1", "bbbbbbbbbb2"])
        writer.yt.create_playlist.assert_called_once_with(title="T", description=mock.ANY, privacy_status="UNLISTED")
        writer.yt.add_playlist_items.assert_called_once_with("PLnew", videoIds=["aaaaaaaaaa1", "bbbbbbbbbb2"],
                                                             duplicates=True)
        self.assertNotIn("Data API units", out)

    def test_sync_is_a_full_replace(self):
        live = [{"videoId": "aaaaaaaaaa1", "setVideoId": "S1"}, {"videoId": "bbbbbbbbbb2", "setVideoId": "S2"}]
        writer = self.browser(live)
        self.sync(writer, ["aaaaaaaaaa1", "bbbbbbbbbb2"], ["aaaaaaaaaa1", "cccccccccc3"])
        writer.yt.remove_playlist_items.assert_called_once_with("PL1", live)
        writer.yt.add_playlist_items.assert_called_once_with("PL1", videoIds=["aaaaaaaaaa1", "cccccccccc3"],
                                                             duplicates=True)

    def test_rejected_add_keeps_the_old_tracks(self):
        live = [{"videoId": "aaaaaaaaaa1", "setVideoId": "S1"}]
        writer = self.browser(live)
        writer.yt.add_playlist_items.return_value = {"status": "STATUS_FAILED"}
        with mock.patch.object(ytm.time, "sleep"), self.assertRaisesRegex(ytm.WriteRejected, "STATUS_FAILED"):
            self.sync(writer, ["aaaaaaaaaa1"], ["bbbbbbbbbb2"])
        writer.yt.remove_playlist_items.assert_not_called()

    def test_rejected_remove_or_create_is_an_error(self):
        writer = self.browser([])
        writer.yt.remove_playlist_items.return_value = "STATUS_FAILED"
        with self.assertRaises(ytm.WriteRejected):
            writer.delete_all("PL1", [{"videoId": "aaaaaaaaaa1", "item_id": "S1"}])
        writer.yt.create_playlist.return_value = {"error": "x"}
        with self.assertRaises(ytm.WriteRejected):
            writer.create("T")


if __name__ == "__main__":
    unittest.main()
