import tempfile
import unittest
from pathlib import Path
import zipfile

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
            manifest.replace("<application", '<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES"/><application'),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(release.ReleaseError):
                hosted.check_manifest(invalid, 72)
