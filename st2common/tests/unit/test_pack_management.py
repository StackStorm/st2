# Copyright 2020 The StackStorm Authors.
# Copyright 2019 Extreme Networks, Inc.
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

from __future__ import absolute_import

import hashlib
import os
import shutil
import stat
import sys
import tempfile
import threading
import unittest

import mock
from lockfile import LockFile
from lockfile import LockTimeout
from oslo_config import cfg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PACK_ACTIONS_DIR = os.path.join(BASE_DIR, "../../../contrib/packs/actions")
PACK_ACTIONS_DIR = os.path.abspath(PACK_ACTIONS_DIR)

sys.path.insert(0, PACK_ACTIONS_DIR)

from st2common.util.monkey_patch import use_select_poll_workaround

use_select_poll_workaround()

import st2common.util.pack_management as pack_management
from st2common.util.pack_management import download_pack
from st2common.util.pack_management import eval_repo_url
import st2tests.config as tests_config

__all__ = ["InstallPackTestCase", "PackManagementLockSecurityTestCase"]


class InstallPackTestCase(unittest.TestCase):
    def test_eval_repo(self):
        result = eval_repo_url("stackstorm/st2contrib")
        self.assertEqual(result, "https://github.com/stackstorm/st2contrib")

        result = eval_repo_url("git@github.com:StackStorm/st2contrib.git")
        self.assertEqual(result, "git@github.com:StackStorm/st2contrib.git")

        result = eval_repo_url("gitlab@gitlab.com:StackStorm/st2contrib.git")
        self.assertEqual(result, "gitlab@gitlab.com:StackStorm/st2contrib.git")

        repo_url = "https://github.com/StackStorm/st2contrib.git"
        result = eval_repo_url(repo_url)
        self.assertEqual(result, repo_url)

        repo_url = "https://git-wip-us.apache.org/repos/asf/libcloud.git"
        result = eval_repo_url(repo_url)
        self.assertEqual(result, repo_url)


class PackManagementLockSecurityTestCase(unittest.TestCase):
    def setUp(self):
        super(PackManagementLockSecurityTestCase, self).setUp()
        tests_config.parse_args()
        self.base_path = tempfile.mkdtemp(prefix="st2-base-")
        self.user_home = tempfile.mkdtemp(prefix="st2-home-")
        self.repo_base = tempfile.mkdtemp(prefix="st2-packs-")

        cfg.CONF.set_override(name="base_path", override=self.base_path, group="system")
        self.addCleanup(cfg.CONF.clear_override, name="base_path", group="system")

        expand_patch = mock.patch.object(
            os.path, "expanduser", return_value=self.user_home
        )
        self.addCleanup(expand_patch.stop)
        expand_patch.start()

    def tearDown(self):
        shutil.rmtree(self.base_path, ignore_errors=True)
        shutil.rmtree(self.user_home, ignore_errors=True)
        shutil.rmtree(self.repo_base, ignore_errors=True)
        super(PackManagementLockSecurityTestCase, self).tearDown()

    def _run_mocked_download(self, pack_url, force=False, lock_spy=None):
        with mock.patch.object(
            pack_management, "get_repo_url", return_value=(pack_url, "1.0.0")
        ), mock.patch.object(pack_management, "clone_repo"), mock.patch.object(
            pack_management, "get_pack_metadata", return_value={"name": "test"}
        ), mock.patch.object(
            pack_management, "get_pack_ref", return_value="test"
        ), mock.patch.object(
            pack_management, "verify_pack_version", return_value=True
        ), mock.patch.object(
            pack_management, "move_pack", return_value=(True, "Success.")
        ):
            if lock_spy is not None:
                with mock.patch.object(
                    pack_management, "LockFile", side_effect=lock_spy
                ):
                    return download_pack(
                        pack="test",
                        abs_repo_base=self.repo_base,
                        force=force,
                        force_owner_group=False,
                        force_permissions=False,
                    )
            return download_pack(
                pack="test",
                abs_repo_base=self.repo_base,
                force=force,
                force_owner_group=False,
                force_permissions=False,
            )

    def test_download_pack_uses_private_lock_dir_and_sha256_not_tmp_md5(self):
        pack_url = "https://github.com/StackStorm-Exchange/stackstorm-secure-test"
        expected_sha256 = hashlib.sha256(pack_url.encode("utf-8")).hexdigest()
        md5_name = hashlib.md5(
            pack_url.encode("utf-8"), usedforsecurity=False
        ).hexdigest()
        captured_lock_paths = []

        def spy_lockfile(path, *args, **kwargs):
            captured_lock_paths.append(path)
            return LockFile(path, *args, **kwargs)

        result = self._run_mocked_download(pack_url, lock_spy=spy_lockfile)
        self.assertEqual(result[2], (True, "Success."))
        self.assertEqual(len(captured_lock_paths), 1)

        lock_path = captured_lock_paths[0]
        expected_locks_dir = os.path.join(self.base_path, "locks")
        self.assertEqual(lock_path, os.path.join(expected_locks_dir, expected_sha256))
        self.assertNotEqual(lock_path, "/tmp/%s" % md5_name)
        self.assertFalse(lock_path.startswith("/tmp/%s" % md5_name))

        self.assertTrue(os.path.isdir(expected_locks_dir))
        self.assertFalse(os.path.islink(expected_locks_dir))
        self.assertEqual(stat.S_IMODE(os.lstat(expected_locks_dir).st_mode), 0o700)

    def test_lock_dir_falls_back_when_base_path_is_world_writable_or_unwritable(self):
        pack_url = "https://github.com/StackStorm-Exchange/stackstorm-fallback-test"
        expected_sha256 = hashlib.sha256(pack_url.encode("utf-8")).hexdigest()

        # 1. World-writable base_path (e.g., /tmp) must fall back to user private dir
        cfg.CONF.set_override(name="base_path", override="/tmp", group="system")
        lock_path = pack_management.get_pack_lock_path(pack_url)
        expected_fallback_dir = os.path.join(self.user_home, ".st2packs", "locks")
        self.assertEqual(
            lock_path, os.path.join(expected_fallback_dir, expected_sha256)
        )
        self.assertEqual(stat.S_IMODE(os.lstat(expected_fallback_dir).st_mode), 0o700)

        # 2. Unwritable base_path must fall back to user private dir
        unwritable_base = os.path.join(self.base_path, "readonly")
        os.mkdir(unwritable_base, 0o500)
        try:
            cfg.CONF.set_override(
                name="base_path", override=unwritable_base, group="system"
            )
            lock_path_2 = pack_management.get_pack_lock_path(pack_url)
            self.assertEqual(
                lock_path_2, os.path.join(expected_fallback_dir, expected_sha256)
            )
        finally:
            os.chmod(unwritable_base, 0o700)

    def test_lock_dir_rejects_symlink(self):
        pack_url = "https://github.com/StackStorm-Exchange/stackstorm-symlink-dir"
        victim_dir = tempfile.mkdtemp(prefix="st2-victim-locks-")
        try:
            os.symlink(victim_dir, os.path.join(self.base_path, "locks"))
            with self.assertRaises(ValueError):
                self._run_mocked_download(pack_url)
            self.assertEqual(os.listdir(victim_dir), [])
        finally:
            shutil.rmtree(victim_dir, ignore_errors=True)

    def test_download_pack_rejects_symlinked_lock_file_even_with_force(self):
        pack_url = "https://github.com/StackStorm-Exchange/stackstorm-symlink-lock"
        locks_dir = os.path.join(self.base_path, "locks")
        os.mkdir(locks_dir, 0o700)
        lock_name = hashlib.sha256(pack_url.encode("utf-8")).hexdigest()
        lock_file_path = os.path.join(locks_dir, "%s.lock" % lock_name)

        victim_file = os.path.join(self.repo_base, "victim.txt")
        with open(victim_file, "w") as fp:
            fp.write("keep-me")

        os.symlink(victim_file, lock_file_path)

        with self.assertRaises(ValueError):
            self._run_mocked_download(pack_url, force=False)
        with self.assertRaises(ValueError):
            self._run_mocked_download(pack_url, force=True)

        # Victim file and symlink target must never be deleted or modified
        self.assertTrue(os.path.isfile(victim_file))
        with open(victim_file, "r") as fp:
            self.assertEqual(fp.read(), "keep-me")

    def test_download_pack_serializes_concurrent_operations(self):
        pack_url = "https://github.com/StackStorm-Exchange/stackstorm-concurrent"
        lock_path = pack_management.get_pack_lock_path(pack_url)

        original_acquire = LockFile.acquire

        def short_timeout_acquire(self_lock, timeout=None):
            return original_acquire(self_lock, timeout=0.1)

        lock_acquired = threading.Event()
        release_lock = threading.Event()

        def hold_lock_in_worker():
            worker_lock = LockFile(lock_path)
            worker_lock.acquire()
            try:
                lock_acquired.set()
                release_lock.wait(timeout=5)
            finally:
                worker_lock.release()

        worker = threading.Thread(target=hold_lock_in_worker)
        worker.start()
        self.assertTrue(lock_acquired.wait(timeout=5))
        try:
            with mock.patch.object(LockFile, "acquire", short_timeout_acquire):
                with self.assertRaises(LockTimeout):
                    self._run_mocked_download(pack_url, force=False)
        finally:
            release_lock.set()
            worker.join(timeout=5)

        # Once released, download succeeds cleanly
        result = self._run_mocked_download(pack_url, force=False)
        self.assertEqual(result[2], (True, "Success."))

    def test_lock_dir_falls_back_when_base_path_locks_owned_by_another_uid(self):
        locks_dir = os.path.join(self.base_path, "locks")
        os.mkdir(locks_dir, 0o755)

        real_fstat = os.fstat
        other_uid = os.geteuid() + 1

        def fake_fstat(fd):
            st = real_fstat(fd)
            if st.st_ino == os.lstat(locks_dir).st_ino:
                attrs = list(st)
                attrs[stat.ST_UID] = other_uid
                return os.stat_result(attrs)
            return st

        expected_fallback_dir = os.path.join(self.user_home, ".st2packs", "locks")
        with mock.patch("os.fstat", side_effect=fake_fstat):
            resolved = pack_management.get_pack_locks_dir()

        self.assertEqual(resolved, expected_fallback_dir)
        self.assertEqual(stat.S_IMODE(os.lstat(expected_fallback_dir).st_mode), 0o700)

    def test_lock_dir_rejects_non_directory_file(self):
        locks_file = os.path.join(self.base_path, "locks")
        with open(locks_file, "w") as fp:
            fp.write("not-a-dir")

        with self.assertRaises(ValueError):
            pack_management.get_pack_locks_dir()

    def test_lock_dir_skips_symlinked_base_path_even_when_locks_exists(self):
        real_base = tempfile.mkdtemp(prefix="st2-real-base-")
        real_locks = os.path.join(real_base, "locks")
        os.mkdir(real_locks, 0o700)
        symlink_base = os.path.join(self.base_path, "linked-base")
        os.symlink(real_base, symlink_base)

        expected_fallback_dir = os.path.join(self.user_home, ".st2packs", "locks")
        try:
            for configured in (symlink_base, symlink_base + os.path.sep):
                cfg.CONF.set_override(
                    name="base_path", override=configured, group="system"
                )
                resolved = pack_management.get_pack_locks_dir()
                self.assertEqual(resolved, expected_fallback_dir)
                self.assertNotEqual(resolved, real_locks)
        finally:
            shutil.rmtree(real_base, ignore_errors=True)

    def test_validate_private_directory_tightens_permissions_via_fchmod(self):
        locks_dir = os.path.join(self.base_path, "locks")
        os.mkdir(locks_dir, 0o755)
        os.chmod(locks_dir, 0o755)

        with mock.patch("os.fchmod", wraps=os.fchmod) as spy_fchmod:
            resolved = pack_management.get_pack_locks_dir()

        self.assertEqual(resolved, locks_dir)
        spy_fchmod.assert_called_once()
        self.assertEqual(spy_fchmod.call_args[0][1], 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(locks_dir).st_mode), 0o700)
