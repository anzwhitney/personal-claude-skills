"""cloud/preflight.sh in local mode (no network: no clone, no probes) and
syntax checks of the cloud scripts (run: python3 -m unittest discover scripts)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLOUD = Path(__file__).resolve().parent / "cloud"


def have_deps():
    try:
        import google.auth  # noqa: F401
        import ytmusicapi  # noqa: F401
    except ImportError:
        return False
    return True


class SyntaxTest(unittest.TestCase):
    def test_bash_n(self):
        for script in ("setup.sh", "preflight.sh"):
            subprocess.run(["bash", "-n", str(CLOUD / script)], check=True)


class SetupTest(unittest.TestCase):
    def test_refuses_to_replace_a_dir_that_isnt_a_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            precious = Path(tmp) / "not-a-venv"
            precious.mkdir()
            (precious / "keep.txt").write_text("x")
            env = {**os.environ, "HOME": tmp, "YTM_VENV": str(precious), "YTM_SETUP_NO_AUDIO": "1"}
            result = subprocess.run(["bash", str(CLOUD / "setup.sh")], capture_output=True, text=True, env=env,
                                    stdin=subprocess.DEVNULL)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("isn't a venv", result.stderr)
            self.assertTrue((precious / "keep.txt").exists())


@unittest.skipUnless(have_deps() and shutil.which("git"), "needs the venv's packages and git")
class PreflightTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith("YTM_") and k != "CLAUDE_CODE_REMOTE"}
        self.env.update(HOME=str(base), YTM_PY=sys.executable, YTM_STATE_DIR=str(base / "state"),
                        YTM_DATA_REPO_NAME="no-such-data-repo-for-tests", GIT_CONFIG_NOSYSTEM="1")
        self.base = base

    def tearDown(self):
        self.tmp.cleanup()

    def run_preflight(self):
        result = subprocess.run(["bash", str(CLOUD / "preflight.sh")], capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_legacy_without_credentials(self):
        out = self.run_preflight()
        self.assertIn("venv OK", out)
        self.assertIn("data root LEGACY", out)
        self.assertIn("google-oauth.json MISSING", out)
        self.assertIn("writer dataapi", out)
        self.assertNotIn("reachable", out)

    def test_credentials_never_echoed(self):
        secret = "1//refresh-token-value-xyz"
        self.env["YTM_GOOGLE_OAUTH_JSON"] = ('{"client_id": "c", "client_secret": "s", "refresh_token": "%s"}' % secret)
        out = self.run_preflight()
        self.assertIn("YTM_GOOGLE_OAUTH_JSON set", out)
        self.assertNotIn(secret, out)

    def test_pulls_the_data_repo(self):
        git = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, env=self.env)
        remote, root, other = self.base / "remote.git", self.base / "data", self.base / "other"
        git("init", "-q", "--bare", "-b", "main", str(remote))
        git("clone", "-q", str(remote), str(root))
        for repo in (root,):
            git("config", "user.email", "t@example.com", cwd=repo)
            git("config", "user.name", "T", cwd=repo)
        (root / ".ytm-data-root").write_text("")
        git("add", "-A", cwd=root)
        git("commit", "-qm", "init", cwd=root)
        git("push", "-q", "-u", "origin", "main", cwd=root)
        git("clone", "-q", str(remote), str(other))
        git("config", "user.email", "t@example.com", cwd=other)
        git("config", "user.name", "T", cwd=other)
        (other / "new.json").write_text("{}\n")
        git("add", "-A", cwd=other)
        git("commit", "-qm", "theirs", cwd=other)
        git("push", "-q", cwd=other)

        self.env["YTM_DATA_ROOT"] = str(root)
        out = self.run_preflight()
        self.assertIn(f"data root {root} (pulled)", out)
        self.assertTrue((root / "new.json").exists())

        git("switch", "-q", "-c", "claude/session-x", cwd=root)
        out = self.run_preflight()
        self.assertIn("switched from claude/session-x to main", out)
        self.assertIn(f"data root {root} (pulled)", out)


if __name__ == "__main__":
    unittest.main()
