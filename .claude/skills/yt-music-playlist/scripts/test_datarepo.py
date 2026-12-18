"""datarepo.sh against throwaway git repos with a local bare remote, and
import_local_data.py on tmp dirs (run: python3 -m unittest discover scripts)."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import import_local_data

SCRIPTS = Path(__file__).resolve().parent
HAVE_GIT = shutil.which("git") is not None


def git(cwd, *args, env=None):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env).stdout


@unittest.skipUnless(HAVE_GIT, "git not installed")
class DataRepoScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.env = {**os.environ, "HOME": str(base), "GIT_CONFIG_NOSYSTEM": "1", "YTM_PY": sys.executable}
        self.env.pop("YTM_DATA_DIR", None)
        self.remote = base / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True, env=self.env)
        self.root = self.clone("mine")
        (self.root / ".ytm-data-root").write_text("")
        git(self.root, "add", "-A", env=self.env)
        git(self.root, "commit", "-qm", "init", env=self.env)
        git(self.root, "push", "-q", "-u", "origin", "main", env=self.env)
        self.env["YTM_DATA_ROOT"] = str(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def clone(self, name):
        path = Path(self.tmp.name) / name
        subprocess.run(["git", "clone", "-q", str(self.remote), str(path)], check=True, capture_output=True, env=self.env)
        git(path, "config", "user.email", "t@example.com", env=self.env)
        git(path, "config", "user.name", "T", env=self.env)
        return path

    def run_script(self, *args, env=None):
        return subprocess.run(["bash", str(SCRIPTS / "datarepo.sh"), *args], capture_output=True, text=True,
                              env=env or self.env)

    def remote_log(self):
        return git(self.remote, "log", "--format=%s", "main", env=self.env).split()

    def test_save_commits_and_pushes(self):
        (self.root / "ketamine-infusion-playlist").mkdir()
        (self.root / "ketamine-infusion-playlist" / "exclude-playlists.json").write_text("[]\n")
        result = self.run_script("save", "Finalize Water")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "main", env=self.env).strip(), "Finalize Water")

    def test_clean_tree_is_a_no_op(self):
        result = self.run_script("save", "nothing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing to save", result.stdout)
        self.assertEqual(self.remote_log(), ["init"])

    def test_save_rebases_onto_unrelated_remote_changes(self):
        other = self.clone("other")
        (other / "b.json").write_text("{}\n")
        git(other, "add", "-A", env=self.env)
        git(other, "commit", "-qm", "theirs", env=self.env)
        git(other, "push", "-q", env=self.env)
        (self.root / "a.json").write_text("{}\n")
        result = self.run_script("save", "mine")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "main", env=self.env).strip(), "mine")

    def test_conflict_exits_3_with_no_rebase_in_progress(self):
        other = self.clone("other")
        (other / "x.json").write_text('{"theirs": 1}\n')
        git(other, "add", "-A", env=self.env)
        git(other, "commit", "-qm", "theirs", env=self.env)
        git(other, "push", "-q", env=self.env)
        (self.root / "x.json").write_text('{"mine": 1}\n')
        result = self.run_script("save", "mine")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("x.json", result.stderr)
        git_dir = Path(git(self.root, "rev-parse", "--git-dir", env=self.env).strip())
        git_dir = git_dir if git_dir.is_absolute() else self.root / git_dir
        self.assertFalse((git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists())
        self.assertEqual(git(self.root, "log", "-1", "--format=%s", env=self.env).strip(), "mine")
        self.assertNotIn("mine", self.remote_log())

    def test_pull(self):
        other = self.clone("other")
        (other / "new.json").write_text("{}\n")
        git(other, "add", "-A", env=self.env)
        git(other, "commit", "-qm", "theirs", env=self.env)
        git(other, "push", "-q", env=self.env)
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "new.json").exists())

    def test_pull_conflict_leaves_no_rebase_in_progress(self):
        (self.root / "x.json").write_text('{"mine": 1}\n')
        git(self.root, "add", "-A", env=self.env)
        git(self.root, "commit", "-qm", "mine", env=self.env)
        (self.root / "wip.json").write_text("{}\n")  # uncommitted: autostashed, then restored
        other = self.clone("other")
        (other / "x.json").write_text('{"theirs": 1}\n')
        git(other, "add", "-A", env=self.env)
        git(other, "commit", "-qm", "theirs", env=self.env)
        git(other, "push", "-q", env=self.env)
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("x.json", result.stderr)
        git_dir = Path(git(self.root, "rev-parse", "--git-dir", env=self.env).strip())
        git_dir = git_dir if git_dir.is_absolute() else self.root / git_dir
        self.assertFalse((git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists())
        self.assertEqual((self.root / "x.json").read_text(), '{"mine": 1}\n')
        self.assertTrue((self.root / "wip.json").exists())

    def test_legacy_mode_is_a_no_op(self):
        env = {k: v for k, v in self.env.items() if k != "YTM_DATA_ROOT"}
        env["YTM_DATA_REPO_NAME"] = "no-such-data-repo-for-tests"
        result = self.run_script("save", "x", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("legacy mode", result.stdout)


class ImportLocalDataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.state, self.exclude, self.to = base / "state", base / "exclude", base / "data"
        for d in (self.state, self.exclude, self.to):
            d.mkdir()
        (self.exclude / "exclude-playlists.json").write_text('[{"id": "PLx", "name": "Water"}]\n')
        (self.state / "voice-verdicts.json").write_text("{}\n")
        (self.state / "gemini-api-key").write_text("secret\n")
        (self.state / "browser.json").write_text("{}\n")
        (self.state / "catalog-cache.json").write_text("{}\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_import(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = import_local_data.main(["--to", str(self.to), "--from-state", str(self.state),
                                         "--from-exclude", str(self.exclude), *extra])
        return rc, out.getvalue()

    def files(self):
        return sorted(str(p.relative_to(self.to)) for p in self.to.rglob("*") if p.is_file())

    def test_copies_only_the_allowlist(self):
        rc, _ = self.run_import()
        self.assertEqual(rc, 0)
        self.assertEqual(self.files(), [".ytm-data-root", "README.md",
                                        "ketamine-infusion-playlist/exclude-playlists.json",
                                        "yt-music-playlist/voice-verdicts.json"])
        self.assertEqual(json.loads((self.to / "ketamine-infusion-playlist" / "exclude-playlists.json").read_text()),
                         [{"id": "PLx", "name": "Water"}])

    def test_dry_run_writes_nothing(self):
        rc, out = self.run_import("--dry-run")
        self.assertEqual((rc, self.files()), (0, []))
        self.assertIn("would copy", out)

    def test_differing_target_refused_without_force(self):
        target = self.to / "yt-music-playlist" / "voice-verdicts.json"
        target.parent.mkdir()
        target.write_text('{"keep": 1}\n')
        rc, out = self.run_import()
        self.assertEqual(rc, 1)
        self.assertIn("REFUSED", out)
        self.assertEqual(target.read_text(), '{"keep": 1}\n')
        rc, _ = self.run_import("--force")
        self.assertEqual((rc, target.read_text()), (0, "{}\n"))


if __name__ == "__main__":
    unittest.main()
