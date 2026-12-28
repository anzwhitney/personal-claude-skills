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
import merge_keyed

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
        (self.root / "my-skill").mkdir()
        (self.root / "my-skill" / "exclude-playlists.json").write_text("[]\n")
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

    def cloud_checkout(self, *clone_args):
        """A clone on a claude/ branch with no upstream and no local main."""
        path = Path(self.tmp.name) / "cloud"
        subprocess.run(["git", "clone", "-q", *clone_args, self.remote.as_uri(), str(path)], check=True,
                       capture_output=True, env=self.env)
        git(path, "config", "user.email", "t@example.com", env=self.env)
        git(path, "config", "user.name", "T", env=self.env)
        git(path, "branch", "-q", "--unset-upstream", env=self.env)
        git(path, "branch", "-qm", "claude/session-x", env=self.env)
        self.env["YTM_DATA_ROOT"] = str(path)
        return path

    def branch(self, path):
        return git(path, "branch", "--show-current", env=self.env).strip()

    def push_from_mine(self, name):
        (self.root / name).write_text("{}\n")
        git(self.root, "add", "-A", env=self.env)
        git(self.root, "commit", "-qm", "theirs", env=self.env)
        git(self.root, "push", "-q", env=self.env)

    def test_pull_moves_a_cloud_branch_to_the_default_branch(self):
        path = self.cloud_checkout()
        self.push_from_mine("new.json")
        (path / "wip.json").write_text("{}\n")
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.branch(path), "main")
        self.assertTrue((path / "new.json").exists())
        self.assertTrue((path / "wip.json").exists())

    def test_pull_when_the_default_branch_already_exists_locally(self):
        path = self.cloud_checkout()
        git(path, "branch", "-q", "--no-track", "main", env=self.env)
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.branch(path), "main")

    def test_save_from_a_cloud_branch_pushes_to_the_default_branch(self):
        path = self.cloud_checkout()
        self.push_from_mine("new.json")
        (path / "a.json").write_text("{}\n")
        result = self.run_script("save", "cloud")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.remote_log(), ["cloud", "theirs", "init"])
        self.assertNotIn("claude/", git(self.remote, "branch", env=self.env))

    def test_save_from_a_shallow_single_branch_cloud_clone(self):
        git(self.root, "push", "-q", "origin", "main:refs/heads/other", env=self.env)
        path = self.cloud_checkout("--depth=1", "--single-branch", "--branch", "other")
        self.push_from_mine("new.json")
        (path / "a.json").write_text("{}\n")
        result = self.run_script("save", "cloud")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.remote_log(), ["cloud", "theirs", "init"])

    def test_cloud_branch_with_its_own_commits_is_left_alone(self):
        path = self.cloud_checkout()
        (path / "a.json").write_text("{}\n")
        git(path, "add", "-A", env=self.env)
        git(path, "commit", "-qm", "stray", env=self.env)
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("has commits that aren't on main", result.stderr)
        self.assertEqual(self.branch(path), "claude/session-x")

    def test_unreachable_remote_is_reported(self):
        path = self.cloud_checkout()
        git(path, "remote", "set-url", "origin", str(Path(self.tmp.name) / "gone.git"), env=self.env)
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("couldn't fetch the remote's default branch", result.stderr)
        self.assertEqual(self.branch(path), "claude/session-x")

    def test_other_branches_without_upstream_are_left_alone(self):
        git(self.root, "switch", "-q", "-c", "experiment", env=self.env)
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(self.branch(self.root), "experiment")

    def write_cache(self, repo, data, name="audio-features.json"):
        path = repo / "yt-music-playlist" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(merge_keyed.dump_per_line(data))
        return path

    def diverge(self, base, theirs, mine, name="audio-features.json"):
        """Upstream holds theirs; my checkout has uncommitted changes."""
        path = self.write_cache(self.root, base, name)
        git(self.root, "add", "-A", env=self.env)
        git(self.root, "commit", "-qm", "base", env=self.env)
        git(self.root, "push", "-q", env=self.env)
        other = self.clone("other")
        self.write_cache(other, theirs, name)
        git(other, "commit", "-qam", "theirs", env=self.env)
        git(other, "push", "-q", env=self.env)
        self.write_cache(self.root, mine, name)
        return path

    def test_save_merges_neighbouring_tracks(self):
        path = self.diverge({"a": 1, "z": 1}, {"a": 1, "m": 2, "z": 1}, {"a": 1, "n": 3, "z": 1})
        result = self.run_script("save", "mine")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_text(), merge_keyed.dump_per_line({"a": 1, "m": 2, "n": 3, "z": 1}))
        self.assertEqual(self.remote_log()[0], "mine")

    def test_pull_merges_into_uncommitted_changes(self):
        path = self.diverge({"a": 1}, {"a": 1, "m": 2}, {"a": 1, "n": 3})
        result = self.run_script("pull")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(path.read_text()), {"a": 1, "m": 2, "n": 3})

    def test_same_cached_track_takes_the_remotes(self):
        path = self.diverge({"a": 1}, {"a": 2}, {"a": 3, "n": 3})
        result = self.run_script("save", "mine")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(path.read_text()), {"a": 2, "n": 3})

    def test_same_voice_verdict_is_a_conflict(self):
        path = self.diverge({"a": 1}, {"a": 2}, {"a": 3}, "voice-verdicts.json")
        result = self.run_script("save", "mine")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("voice-verdicts.json", result.stderr)
        self.assertEqual(json.loads(path.read_text()), {"a": 3})

    def test_drivers_are_registered_once(self):
        self.run_script("pull")
        self.run_script("pull")
        attrs = (self.root / ".git" / "info" / "attributes").read_text().splitlines()
        self.assertEqual(len(attrs), len(set(attrs)))
        self.assertEqual(git(self.root, "status", "--porcelain", env=self.env), "")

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
                                         "--from-exclude", str(self.exclude), "--data-subdir", "my-skill", *extra])
        return rc, out.getvalue()

    def files(self):
        return sorted(str(p.relative_to(self.to)) for p in self.to.rglob("*") if p.is_file())

    def test_copies_only_the_allowlist(self):
        rc, _ = self.run_import()
        self.assertEqual(rc, 0)
        self.assertEqual(self.files(), [".ytm-data-root", "README.md",
                                        "my-skill/exclude-playlists.json",
                                        "yt-music-playlist/voice-verdicts.json"])
        self.assertEqual(json.loads((self.to / "my-skill" / "exclude-playlists.json").read_text()),
                         [{"id": "PLx", "name": "Water"}])

    def test_exclude_lists_are_optional_but_need_both_options(self):
        base = ["--to", str(self.to), "--from-state", str(self.state)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                import_local_data.main([*base, "--from-exclude", str(self.exclude)])
            self.assertEqual(import_local_data.main(base), 0)
        self.assertEqual(self.files(), [".ytm-data-root", "README.md", "yt-music-playlist/voice-verdicts.json"])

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
