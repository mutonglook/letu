"""备份 / 替换 / 回退 / 辅助进程故障注入测试（无 Qt）。

跑法：python tests/test_update_flow.py
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from letu.updater import BackupError  # noqa: E402
from letu.updater.apply import (ApplyPlan, ApplyResult, preflight, replace_staged,
                                run_from_cli, self_check)  # noqa: E402
from letu.updater.backup import BackupManager, BackupManifest  # noqa: E402

_OLD = b"old version bytes" * 64
_NEW = b"new version bytes" * 64


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestConfigCompat(unittest.TestCase):
    def test_old_settings_and_broken_update_section(self):
        import json
        from letu import config as cfgmod
        import tempfile as _tf

        with _tf.TemporaryDirectory() as td:
            path = Path(td) / "settings.json"
            real = cfgmod.CONFIG_FILE
            try:
                path.write_text(json.dumps({"theme": "dark", "glass": False}),
                                "utf-8")
                cfgmod.CONFIG_FILE = path
                old = cfgmod.Settings.load()
                self.assertEqual(old.theme, "dark")
                self.assertFalse(old.glass)
                self.assertEqual(old.update["timeout"], 8)
                path.write_text(json.dumps({"update": "oops", "theme": 123}),
                                "utf-8")
                broken = cfgmod.Settings.load()
                self.assertIsInstance(broken.update, dict)
                self.assertEqual(broken.theme, "light")
            finally:
                cfgmod.CONFIG_FILE = real


class TestBackup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.install = self.root / "install"
        self.install.mkdir()
        self.backup_root = self.root / "backup"
        self.mgr = BackupManager(self.backup_root)
        self.rel = "乐图.exe"
        (self.install / self.rel).write_bytes(_OLD)
        (self.install / "settings.json").write_bytes(b"{}")
        (self.install / "library.db").write_bytes(b"db")
        self.files = [{"path": self.rel, "sha256": _sha(_OLD), "size": len(_OLD)}]

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_only_manifest_files_and_hardlink(self):
        bm = self.mgr.create(self.install, self.files, "2.5.2", "2.6.0")
        self.assertEqual(len(bm.entries), 1)
        snap = self.mgr.snapshot_dir("2.5.2") / self.rel
        self.assertTrue(snap.is_file())
        self.assertIn(bm.entries[0].storage, ("hardlink", "copy"))
        listing = {p.name for p in self.mgr.snapshot_dir("2.5.2").iterdir()}
        self.assertNotIn("settings.json", listing)
        self.assertNotIn("library.db", listing)
        # 原子替换后快照仍是旧内容（硬链证明 os.replace 不改写 inode）
        tmp_new = self.install / "new.tmp"
        tmp_new.write_bytes(_NEW)
        os.replace(tmp_new, self.install / self.rel)
        self.assertEqual(snap.read_bytes(), _OLD)

    def test_rollback_verifies_snapshot(self):
        bm = self.mgr.create(self.install, self.files, "2.5.2", "2.6.0")
        tmp_new = self.install / "new.tmp"
        tmp_new.write_bytes(_NEW)
        os.replace(tmp_new, self.install / self.rel)   # 绝不原地覆盖硬链
        restored = self.mgr.rollback(self.install, bm)
        self.assertEqual(restored, [self.rel])
        self.assertEqual((self.install / self.rel).read_bytes(), _OLD)
        # 篡改快照 → 拒绝回退
        (self.mgr.snapshot_dir("2.5.2") / self.rel).write_bytes(b"broken")
        with self.assertRaises(BackupError):
            self.mgr.rollback(self.install, bm)

    def test_protected_paths_rejected(self):
        for name in ("settings.json", "library.db"):
            files = [{"path": name, "sha256": _sha(b"{}"), "size": 2}]
            with self.assertRaises(BackupError):
                self.mgr.create(self.install, files, "2.5.2", "2.6.0")

    def test_failed_backup_keeps_previous_snapshot(self):
        """F3：本次备份失败不得删掉上一代可回退快照。"""
        first = self.mgr.create(self.install, self.files, "2.5.2", "2.6.0")
        snap = self.mgr.snapshot_dir("2.5.2") / self.rel
        self.assertTrue(snap.is_file())
        broken = self.files + [{"path": "missing.dll", "sha256": _sha(b"x"),
                                "size": 1}]
        with self.assertRaises(BackupError):
            self.mgr.create(self.install, broken, "2.5.2", "2.6.0")
        self.assertTrue(snap.is_file(), "上一代快照被误删")
        self.assertTrue((self.mgr.snapshot_dir("2.5.2") /
                         "backup_manifest.json").is_file())
        self.assertEqual(BackupManifest.read(self.mgr.snapshot_dir("2.5.2") /
                                             "backup_manifest.json").entries[0].sha256,
                         first.entries[0].sha256)

    def test_prune_never_deletes_rollback_target(self):
        for v in ("2.4.0", "2.5.0", "2.5.2"):
            self.mgr.create(self.install, self.files, v, "2.6.0")
        self.mgr.prune(keep=1, keep_version="2.5.0")
        names = {p.name for p in self.backup_root.iterdir() if p.is_dir()}
        self.assertIn("2.5.0", names)
        self.assertEqual(len(names), 1)

    def test_prune_keeps_one_generation(self):
        for v in ("2.4.0", "2.5.0", "2.5.2"):
            self.mgr.create(self.install, self.files, v, "2.6.0")
        self.mgr.prune(keep=1)
        self.assertEqual(len([p for p in self.backup_root.iterdir() if p.is_dir()]), 1)


class TestApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.install = self.root / "install"
        self.install.mkdir()
        self.staging = self.root / "staging"
        self.staging.mkdir()
        (self.install / "乐图.exe").write_bytes(_OLD)
        (self.staging / "乐图.exe").write_bytes(_NEW)
        self.plan = ApplyPlan(
            target_version="2.6.0", package_path=str(self.staging),
            install_dir=str(self.install), backup_dir=str(self.root / "backup"),
            parent_pid=0, old_version="2.5.2",
            files=[{"path": "乐图.exe", "sha256": _sha(_NEW), "size": len(_NEW)}],
            exe_path=str(self.install / "乐图.exe"),
        )
        self.result_path = self.root / "result.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_roundtrip(self):
        p = self.root / "plan.json"
        self.plan.write(p)
        self.assertEqual(ApplyPlan.read(p).target_version, "2.6.0")
        r = ApplyResult(True, "2.6.0")
        r.write(self.result_path)
        self.assertEqual(ApplyResult.read(self.result_path).version, "2.6.0")

    def test_replace_staged_is_atomic(self):
        replace_staged(self.plan)
        self.assertEqual((self.install / "乐图.exe").read_bytes(), _NEW)
        self.assertFalse(list(self.install.glob(".letu_apply_*")))

    def test_preflight_readonly(self):
        with patch.object(Path, "write_bytes", side_effect=PermissionError("read only")):
            with self.assertRaises(BackupError) as ctx:
                preflight(self.plan)
        self.assertIn("可写目录", str(ctx.exception))

    def test_selfcheck_failure_triggers_rollback(self):
        self.plan.write(self.root / "plan.json")
        with patch("letu.updater.apply.self_check", return_value=False), \
             patch("letu.updater.apply.restart", return_value=True), \
             patch("letu.updater.apply.wait_parent_exit", return_value=None):
            result = run_from_cli(self.root / "plan.json", self.result_path)
        self.assertFalse(result.ok)
        self.assertTrue(result.rolled_back)
        self.assertEqual((self.install / "乐图.exe").read_bytes(), _OLD)

    def test_missing_plan_still_writes_result(self):
        with patch("letu.updater.apply.restart", return_value=True):
            result = run_from_cli(self.root / "nonexistent_plan.json", self.result_path)
        self.assertFalse(result.ok)
        self.assertTrue(self.result_path.exists())

    def test_wait_for_parent_before_replace(self):
        """R8：父进程未退出不得替换；wait 必须先于 backup / replace。"""
        calls: list[str] = []
        self.plan.write(self.root / "plan.json")
        from letu.updater import apply as apply_mod

        def fake_wait(_pid):
            calls.append("wait")

        original_create = apply_mod.BackupManager.create

        def fake_create(*args, **kwargs):
            calls.append("backup")
            mgr = apply_mod.BackupManager(str(self.root / "backup"))
            return original_create(mgr, args[0], args[1], args[2], args[3])

        with patch.object(apply_mod, "wait_parent_exit", side_effect=fake_wait), \
             patch.object(apply_mod.BackupManager, "create", side_effect=fake_create), \
             patch.object(apply_mod, "self_check", return_value=True), \
             patch.object(apply_mod, "restart", return_value=True):
            result = run_from_cli(self.root / "plan.json", self.result_path)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(calls[:2], ["wait", "backup"])

    def test_successful_apply_prunes_and_writes_result(self):
        self.plan.write(self.root / "plan.json")
        with patch("letu.updater.apply.self_check", return_value=True), \
             patch("letu.updater.apply.restart", return_value=True), \
             patch("letu.updater.apply.wait_parent_exit", return_value=None):
            result = run_from_cli(self.root / "plan.json", self.result_path)
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.install / "乐图.exe").read_bytes(), _NEW)
        self.assertEqual(result.version, "2.6.0")

    def test_replace_failure_rolls_back(self):
        self.plan.write(self.root / "plan.json")
        (self.staging / "乐图.exe").unlink()       # 注入"包内文件缺失"
        with patch("letu.updater.apply.self_check", return_value=True), \
             patch("letu.updater.apply.restart", return_value=True), \
             patch("letu.updater.apply.wait_parent_exit", return_value=None):
            result = run_from_cli(self.root / "plan.json", self.result_path)
        self.assertFalse(result.ok)
        self.assertEqual((self.install / "乐图.exe").read_bytes(), _OLD)
        self.assertTrue(result.rolled_back)

    def test_self_check_uses_version_flag(self):
        with patch("letu.updater.apply.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "乐图 2.6.0"
            run.return_value.stderr = ""
            self.assertTrue(self_check(self.install / "乐图.exe", "2.6.0"))
            self.assertFalse(self_check(self.install / "乐图.exe", "9.9.9"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
