# Copyright 2026 The StackStorm Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from pathlib import Path
import subprocess
import tempfile

import mock
from git.exc import GitCommandError
from unittest import TestCase

from pack_mgmt.get_installed import GetInstalled


class GetInstalledTestCase(TestCase):
    def setUp(self):
        super(GetInstalledTestCase, self).setUp()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.packs = self.root / "packs"
        self.packs.mkdir()
        patcher = mock.patch(
            "pack_mgmt.get_installed.get_packs_base_paths",
            return_value=[str(self.packs)],
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.action = GetInstalled()

    @staticmethod
    def _git(path, *args):
        return subprocess.run(
            ["git", "-C", str(path), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def _configure(self, path):
        self._git(path, "config", "user.email", "synthetic-test@example.invalid")
        self._git(path, "config", "user.name", "Synthetic Test")

    def _fixture(self, branch="main"):
        origin = self.root / "origin"
        origin.mkdir()
        self._git(origin, "init", "--bare")
        self._git(origin, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        source = self.root / "source"
        source.mkdir()
        self._git(source, "init")
        self._git(source, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        self._configure(source)
        (source / "pack.yaml").write_text("name: Test pack\nversion: 1.0.0\n")
        self._git(source, "add", "pack.yaml")
        self._git(source, "commit", "-m", "Initial commit")
        self._git(source, "remote", "add", "origin", str(origin))
        self._git(source, "push", "-u", "origin", branch)
        pack = self.packs / "test"
        self._git(self.packs, "clone", str(origin), str(pack))
        self._configure(pack)
        return source, pack

    def _commit(self, path, name):
        (path / name).write_text(name + "\n")
        self._git(path, "add", name)
        self._git(path, "commit", "-m", name)

    def test_main_default(self):
        self._fixture()
        result = self.action.run("test")
        self.assertEqual(result["pack"]["name"], "Test pack")
        self.assertNotIn("commits", result["git_status"])

    def test_master_default(self):
        self._fixture("master")
        self.assertNotIn("commits", self.action.run("test")["git_status"])

    def test_origin_head_preferred_when_master_exists(self):
        source, pack = self._fixture()
        self._git(source, "branch", "master")
        self._git(source, "push", "origin", "master")
        self._git(pack, "fetch")
        self._commit(pack, "local.txt")
        self.assertIn(
            "1 commits ahead origin/main.", self.action.run("test")["git_status"]
        )

    def test_explicit_branch(self):
        source, pack = self._fixture()
        self._git(source, "branch", "release")
        self._git(source, "push", "origin", "release")
        self._git(pack, "fetch")
        self._commit(pack, "local.txt")
        self.assertIn(
            "1 commits ahead origin/release.",
            self.action.run("test", "release")["git_status"],
        )

    def test_ahead_and_behind(self):
        source, pack = self._fixture()
        self._commit(pack, "local.txt")
        self._commit(source, "remote.txt")
        self._git(source, "push")
        self._git(pack, "fetch")
        self.assertIn(
            "1 commits ahead and 1 commits behind origin/main.",
            self.action.run("test")["git_status"],
        )

    def test_tracking_branch_when_origin_head_missing(self):
        _, pack = self._fixture()
        self._git(pack, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self._commit(pack, "local.txt")
        self.assertIn(
            "1 commits ahead origin/main.", self.action.run("test")["git_status"]
        )

    def test_detached_head_when_one_remote_branch_exists(self):
        _, pack = self._fixture()
        self._git(pack, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self._git(pack, "checkout", "--detach", "HEAD")
        self._commit(pack, "local.txt")
        self.assertIn(
            "1 commits ahead origin/main.", self.action.run("test")["git_status"]
        )

    def test_legacy_master_without_origin_head(self):
        _, pack = self._fixture("master")
        self._git(pack, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self._commit(pack, "local.txt")
        self.assertIn(
            "1 commits ahead origin/master.", self.action.run("test")["git_status"]
        )

    def test_ambiguous_origin_without_head_or_tracking(self):
        source, pack = self._fixture()
        self._git(source, "branch", "release")
        self._git(source, "push", "origin", "release")
        self._git(pack, "fetch")
        self._git(pack, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self._git(pack, "checkout", "--detach", "HEAD")
        self._commit(pack, "local.txt")
        self.assertNotIn("commits", self.action.run("test")["git_status"])

    def test_missing_origin_remote(self):
        _, pack = self._fixture()
        self._git(pack, "remote", "remove", "origin")
        self.assertNotIn("commits", self.action.run("test")["git_status"])

    def test_explicit_missing_branch_is_error(self):
        self._fixture()
        with self.assertRaises(GitCommandError):
            self.action.run("test", "nonexistent")
