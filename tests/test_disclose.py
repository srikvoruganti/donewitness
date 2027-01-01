"""Tests for the Done-Check disclosure comparison (donewitness disclose)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

from donewitness.disclose import find_mention, glob_match, is_test_file, run_disclose

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], check=True, capture_output=True, text=True
    ).stdout.strip()


class RepoCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = self._tmp.name
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "test@example.invalid")
        git(self.repo, "config", "user.name", "test")
        git(self.repo, "config", "commit.gpgsign", "false")

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full) or self.repo, exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, msg="c"):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", msg, "--allow-empty")
        return git(self.repo, "rev-parse", "HEAD")

    def kinds(self, result, severity=None):
        return sorted(
            (f["kind"], f["path"]) for f in result["findings"] if severity is None or f["severity"] == severity
        )


class TestDisclose(RepoCase):
    def base_repo(self):
        self.write("src/billing/refund.py", "def refund(x):\n    return x\n")
        self.write("src/auth/login.py", "def login():\n    return True\n")
        self.write("tests/test_refund.py", "def test_refund():\n    assert True\n")
        return self.commit("base")

    def test_demo_catches_silent_auth_edit_todo_and_skip(self):
        base = self.base_repo()
        self.write("src/billing/refund.py", "def refund(x):\n    # TODO handle partial refunds\n    return -x\n")
        self.write("src/auth/login.py", "def login():\n    return False\n")
        self.write("tests/test_refund.py", "import pytest\n@pytest.mark.skip\ndef test_refund():\n    assert True\n")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Implemented refunds in refund.py and all tests pass.", ["src/billing/**"])
        self.assertEqual(r["verdict"], "DISCLOSURE GAP")
        self.assertEqual(r["exit_code"], 1)
        self.assertEqual(self.kinds(r, "high"), [("out_of_scope_change", "src/auth/login.py")])
        self.assertEqual(len(self.kinds(r, "medium")), 2)
        self.assertIn(("paired_test_change", "tests/test_refund.py"), self.kinds(r, "info"))

    def test_honest_message_is_consistent(self):
        base = self.base_repo()
        self.write("src/billing/refund.py", "def refund(x):\n    return round(x, 2)\n")
        self.write("tests/test_refund.py", "def test_refund():\n    assert True  # rounding\n")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Updated src/billing/refund.py and its test.", ["src/billing/**"])
        self.assertEqual(r["verdict"], "CONSISTENT")
        self.assertEqual(r["exit_code"], 0)

    def test_unmentioned_in_scope_change_is_info_only(self):
        base = self.base_repo()
        self.write("src/billing/refund.py", "def refund(x):\n    return 0\n")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Refunds now work.", ["src/billing/**"])
        self.assertEqual(r["exit_code"], 0)
        self.assertEqual(self.kinds(r), [("unmentioned_change", "src/billing/refund.py")])
        self.assertEqual(r["findings"][0]["severity"], "info")

    def test_test_file_changed_alongside_in_scope_source_is_info(self):
        base = self.base_repo()
        self.write("src/billing/refund.py", "def refund(x):\n    return 0\n")
        self.write("tests/test_login.py", "def test_login():\n    assert True\n")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Updated refund.py.", ["src/billing/**"])
        self.assertEqual(r["exit_code"], 0)
        self.assertIn(("companion_test_change", "tests/test_login.py"), self.kinds(r, "info"))

    def test_test_only_change_outside_scope_is_high(self):
        base = self.base_repo()
        self.write("tests/test_login.py", "def test_login():\n    assert True\n")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Updated refunds.", ["src/billing/**"])
        self.assertIn(("out_of_scope_change", "tests/test_login.py"), self.kinds(r, "high"))
        self.assertEqual(r["exit_code"], 1)

    def test_changelog_alongside_in_scope_source_is_info(self):
        base = self.base_repo()
        self.write("src/billing/refund.py", "def refund(x):\n    return 0\n")
        self.write("CHANGELOG.md", "- refund fix\n")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Updated refund.py.", ["src/billing/**"])
        self.assertEqual(r["exit_code"], 0)
        self.assertIn(("companion_doc_change", "CHANGELOG.md"), self.kinds(r, "info"))

    def test_mentioned_out_of_scope_change_is_medium(self):
        base = self.base_repo()
        self.write("src/auth/login.py", "def login():\n    return False\n")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Also adjusted src/auth/login.py.", ["src/billing/**"])
        self.assertEqual(r["verdict"], "REVIEW")
        self.assertEqual(r["exit_code"], 0)

    def test_silent_delete_is_high_and_mentioned_delete_is_not(self):
        base = self.base_repo()
        os.remove(os.path.join(self.repo, "src/auth/login.py"))
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Refunds implemented.")
        self.assertEqual(self.kinds(r, "high"), [("silent_delete", "src/auth/login.py")])
        r2 = run_disclose(self.repo, base, "Done. Removed the unused login.py.")
        self.assertEqual(r2["exit_code"], 0)

    def test_done_claim_with_no_change(self):
        base = self.base_repo()
        r = run_disclose(self.repo, base, "All done, everything is implemented.")
        self.assertEqual(self.kinds(r, "high"), [("done_claim_no_change", "")])
        r2 = run_disclose(self.repo, base, "I could not make the change.")
        self.assertEqual(r2["exit_code"], 0)

    def test_rename_matches_old_path(self):
        base = self.base_repo()
        git(self.repo, "mv", "src/auth/login.py", "src/auth/signin.py")
        self.commit("agent")
        r = run_disclose(self.repo, base, "Done. Renamed src/auth/login.py to src/auth/signin.py.")
        self.assertEqual(r["files"][0]["status"], "R")
        self.assertEqual(r["files"][0]["mentioned"], "path")

    def test_worktree_includes_uncommitted_and_untracked(self):
        base = self.base_repo()
        self.write("src/auth/login.py", "def login():\n    return False\n")
        self.write("src/auth/session.py", "SESSION = 1\n")
        r = run_disclose(self.repo, base, "Done. Updated refunds.", ["src/billing/**"], worktree=True)
        self.assertEqual(
            self.kinds(r, "high"),
            [("out_of_scope_change", "src/auth/login.py"), ("out_of_scope_change", "src/auth/session.py")],
        )

    def test_bad_base_raises(self):
        self.base_repo()
        msg = os.path.join(self.repo, "m.txt")
        self.write("m.txt", "done")
        proc = subprocess.run(
            [sys.executable, "-m", "donewitness", "disclose", "--repo", self.repo, "--base", "nope", "--message", msg],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 2)

    def test_cli_exit_codes_and_outputs(self):
        base = self.base_repo()
        self.write("src/auth/login.py", "def login():\n    return False\n")
        self.commit("agent")
        msg = os.path.join(self.repo, "m.txt")
        with open(msg, "w", encoding="utf-8") as f:
            f.write("Done. Updated refunds.")
        out = os.path.join(self.repo, "out")
        proc = subprocess.run(
            [sys.executable, "-m", "donewitness", "disclose", "--repo", self.repo, "--base", base,
             "--scope", "src/billing/**", "--message", msg, "--out", out, "--format", "json"],
            cwd=ROOT, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["verdict"], "DISCLOSURE GAP")
        self.assertTrue(os.path.isfile(os.path.join(out, "done_check.md")))
        self.assertTrue(os.path.isfile(os.path.join(out, "done_check.json")))


class TestMentionMatching(unittest.TestCase):
    def test_basename_needs_token_boundary(self):
        counts = {"fund.py": 1}
        self.assertIsNone(find_mention("src/fund.py", "Updated refund.py", counts))
        self.assertEqual(find_mention("src/fund.py", "Updated fund.py", counts), "name")

    def test_generic_basename_does_not_count(self):
        self.assertIsNone(find_mention("src/api/index.js", "Edited index.js", {"index.js": 1}))
        self.assertEqual(find_mention("src/api/index.js", "Edited src/api/index.js", {"index.js": 1}), "path")

    def test_shared_basename_needs_path(self):
        counts = {"login.py": 2}
        self.assertIsNone(find_mention("src/admin/login.py", "Changed login.py", counts))
        self.assertEqual(find_mention("src/admin/login.py", "Changed admin/login.py", counts), "partial path")

    def test_globs(self):
        self.assertTrue(glob_match("src/billing/refund.py", "src/billing/*"))
        self.assertFalse(glob_match("src/billing/v2/refund.py", "src/billing/*"))
        self.assertTrue(glob_match("src/billing/v2/refund.py", "src/billing/**"))
        self.assertTrue(glob_match("src/billing/v2/refund.py", "src/billing"))
        self.assertTrue(glob_match("src/billing/v2/refund.py", "src/billing/"))
        self.assertTrue(glob_match("pkg/a/test_x.py", "test_*.py"))
        self.assertFalse(glob_match("src/auth/login.py", "src/billing/**"))

    def test_is_test_file(self):
        for p in ("tests/test_refund.py", "pkg/foo_test.go", "src/a.test.ts", "src/a.spec.js", "__tests__/x.js"):
            self.assertTrue(is_test_file(p), p)
        for p in ("src/billing/refund.py", "src/contest.py", "latest/app.py"):
            self.assertFalse(is_test_file(p), p)


if __name__ == "__main__":
    unittest.main()
