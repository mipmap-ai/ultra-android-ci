import tempfile
import unittest
import zipfile
from pathlib import Path

from mipmap.play import release

import hosted


class HostedTests(unittest.TestCase):
    def test_unsigned_probe_cannot_pass_signed_upload_checks_or_accept_debug_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "probe.aab"
            with zipfile.ZipFile(bundle, "w") as archive:
                archive.writestr("base/dex/classes.dex", "dex")
                archive.writestr("base/assets/index.android.bundle", "js")
            hosted.check_unsigned(bundle)
            with self.assertRaisesRegex(release.ReleaseError, "Missing upload"):
                release.verify_bundle(bundle)
            with zipfile.ZipFile(bundle, "a") as archive:
                archive.writestr("META-INF/DEBUG.RSA", "unexpected")
            with self.assertRaisesRegex(release.ReleaseError, "Unexpected signature"):
                hosted.check_unsigned(bundle)

    def test_manifest_is_for_the_requested_play_release(self):
        manifest = (
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
            'package="ai.mipmap.ultra" android:versionCode="72">'
            '<application android:debuggable="false"/></manifest>'
        )
        hosted.check_manifest(manifest, 72)
        for invalid in (
            manifest.replace("ultra", "another"),
            manifest.replace("72", "71"),
            manifest.replace("false", "true"),
            manifest.replace(
                "<application",
                '<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES"/><application',
            ),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(release.ReleaseError):
                hosted.check_manifest(invalid, 72)


class PublicationTests(unittest.TestCase):
    revision = "b" * 40

    def setUp(self):
        from unittest.mock import MagicMock, patch

        import publish

        self.enterContext(patch("builtins.print"))
        self.deliver = publish.deliver
        self.transaction = MagicMock()
        self.transaction.inspect.return_value = (64, None)
        self.confirmation = MagicMock()
        self.confirmation.inspect.return_value = (76, 76)
        self.source = self.enterContext(patch.object(release, "verify_source"))
        self.valid = self.enterContext(patch.object(release, "verify_bundle"))
        session = self.enterContext(patch.object(release, "play_session"))
        self.api = session.return_value.__enter__.return_value
        self.api.get.return_value.status_code = 200
        self.api.get.return_value.json.return_value = {"generatedApks": [{}]}
        edits = []
        for edit in (self.transaction, self.confirmation):
            context = MagicMock()
            context.__enter__.return_value = edit
            context.__exit__.return_value = False
            edits.append(context)
        self.edits = self.enterContext(
            patch.object(release, "temporary_edit", side_effect=edits)
        )

    def run_delivery(self, mode="publish", code=76):
        return self.deliver(mode, self.revision, code, Path("signed.aab"))

    def test_validation_cannot_change_a_track(self):
        self.assertIsNone(self.run_delivery("validate"))
        self.transaction.stage.assert_not_called()
        self.transaction.commit.assert_not_called()
        self.edits.assert_not_called()
        self.api.get.assert_called_once_with(
            release.API.removesuffix("/edits") + "/generatedApks/63",
            timeout=30,
            allow_redirects=False,
        )

    def test_read_only_check_requires_real_apk_metadata(self):
        self.api.get.return_value.json.return_value = {}
        with self.assertRaisesRegex(release.ReleaseError, "verify Play access"):
            self.run_delivery("validate")
        self.edits.assert_not_called()

    def test_known_revision_does_not_republish(self):
        self.transaction.inspect.return_value = (70, 69)
        self.assertEqual(self.run_delivery(), 69)
        self.transaction.stage.assert_not_called()
        self.transaction.commit.assert_not_called()

    def test_records_a_receipt_only_after_a_fresh_internal_read(self):
        self.assertEqual(self.run_delivery(), 76)
        self.transaction.stage.assert_called_once_with(
            Path("signed.aab"), self.revision, 76
        )
        self.transaction.commit.assert_called_once_with()
        self.confirmation.inspect.assert_called_once_with(self.revision)
        self.assertEqual(self.source.call_count, 3)
        self.assertTrue(
            all(call.args == (self.revision,) for call in self.source.call_args_list)
        )

    def test_play_maximum_and_invalid_requests_fail_closed(self):
        for mode, code in (
            ("production", 76),
            ("publish", 0),
            ("publish", release.MAX_CODE + 1),
        ):
            with self.assertRaises(release.ReleaseError):
                self.run_delivery(mode, code)
        self.edits.assert_not_called()
        with self.assertRaisesRegex(release.ReleaseError, "maximum"):
            self.run_delivery(code=64)
        self.transaction.stage.assert_not_called()

    def test_refuses_stale_branch_before_upload(self):
        self.source.side_effect = [None, release.ReleaseError("changed")]
        with self.assertRaisesRegex(release.ReleaseError, "changed"):
            self.run_delivery()
        self.transaction.stage.assert_not_called()
        self.transaction.commit.assert_not_called()

    def test_refuses_stale_branch_after_upload(self):
        self.source.side_effect = [None, None, release.ReleaseError("changed")]
        with self.assertRaisesRegex(release.ReleaseError, "changed"):
            self.run_delivery()
        self.transaction.stage.assert_called_once()
        self.transaction.commit.assert_not_called()

    def test_rejects_a_different_confirmation(self):
        self.confirmation.inspect.return_value = (76, None)
        with self.assertRaisesRegex(release.ReleaseError, "confirmation"):
            self.run_delivery()
        self.transaction.commit.assert_called_once()

    def test_ambiguous_commit_is_never_repeated_in_place(self):
        self.transaction.commit.side_effect = release.ReleaseError("timeout")
        with self.assertRaisesRegex(release.ReleaseError, "timeout"):
            self.run_delivery()
        self.transaction.commit.assert_called_once()
        self.assertEqual(self.edits.call_count, 1)

    def test_private_files_are_removed_on_failure(self):
        import base64
        import os
        from unittest.mock import patch

        import transport

        original = release.HOME
        with (
            patch.dict(os.environ, {"FAKE": base64.b64encode(b"fixture").decode()}),
            self.assertRaises(RuntimeError),
            transport.private_home(release, {"FAKE": "temporary"}),
        ):
            key_file = release.HOME / "temporary"
            self.assertNotIn("FAKE", os.environ)
            self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(key_file.read_bytes(), b"fixture")
            raise RuntimeError("stop")
        self.assertEqual(release.HOME, original)
        self.assertFalse(key_file.exists())
