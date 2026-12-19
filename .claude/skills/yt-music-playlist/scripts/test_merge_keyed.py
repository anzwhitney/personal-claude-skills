"""The data repo's merge driver (run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import merge_keyed


class MergeTest(unittest.TestCase):
    def test_changes_on_one_side(self):
        base = {"same": 1, "edit": 1, "gone": 1}
        merged, conflicts = merge_keyed.merge(base, {"same": 1, "edit": 1, "gone": 1, "o": 1}, {"same": 1, "edit": 2, "t": 1})
        self.assertEqual((merged, conflicts), ({"same": 1, "edit": 2, "o": 1, "t": 1}, []))
        merged, conflicts = merge_keyed.merge(base, {"same": 1, "edit": 2}, base)
        self.assertEqual((merged, conflicts), ({"same": 1, "edit": 2}, []))

    def test_same_change_on_both_sides(self):
        self.assertEqual(merge_keyed.merge({}, {"a": 1}, {"a": 1}), ({"a": 1}, []))

    def test_different_changes_keep_ours(self):
        self.assertEqual(merge_keyed.merge({"a": 0}, {"a": 1}, {"a": 2}), ({"a": 1}, ["a"]))
        self.assertEqual(merge_keyed.merge({"a": 0}, {"a": 1}, {}), ({"a": 1}, ["a"]))
        self.assertEqual(merge_keyed.merge({"a": 0}, {}, {"a": 2}), ({}, ["a"]))


class DriverTest(unittest.TestCase):
    def run_driver(self, base, ours, theirs, *options):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / n for n in "OAB"]
            for path, text in zip(paths, (base, ours, theirs)):
                path.write_text(text)
            with contextlib.redirect_stderr(io.StringIO()):
                rc = merge_keyed.main([*options, *map(str, paths)])
            return rc, paths[1].read_text()

    def test_empty_base(self):
        rc, out = self.run_driver("", '{"a": 1}', '{"b": 2}', "--on-conflict", "ours")
        self.assertEqual((rc, json.loads(out)), (0, {"a": 1, "b": 2}))

    def test_fail_leaves_ours(self):
        rc, out = self.run_driver('{"a": 0}', '{"a": 1}', '{"a": 2}', "--on-conflict", "fail")
        self.assertEqual((rc, out), (1, '{"a": 1}'))

    def test_invalid_json_is_a_conflict(self):
        self.assertEqual(self.run_driver("{}", "{}", "{oops", "--on-conflict", "ours")[0], 1)

    def test_indented(self):
        _, out = self.run_driver("{}", '{"b": {"x": 1}}', '{"a": 2}', "--on-conflict", "ours", "--indented")
        self.assertEqual(out, merge_keyed.dump_indented({"b": {"x": 1}, "a": 2}))


if __name__ == "__main__":
    unittest.main()
