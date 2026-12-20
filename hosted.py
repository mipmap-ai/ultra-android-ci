"""Build an unsigned Ultra Android App Bundle on an ephemeral Linux runner."""

import os
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from mipmap.play import release

from transport import digest, encrypt, private_home

ANDROID = "{http://schemas.android.com/apk/res/android}"
MOBILE = release.ROOT / "apps/mobile"
PROJECT = MOBILE / "android"
BUNDLE = PROJECT / "app/build/outputs/bundle/release/app-release.aab"


def check_manifest(xml, code):
    manifest = ElementTree.fromstring(xml)
    if (
        manifest.get("package") != release.PACKAGE
        or manifest.get(ANDROID + "versionCode") != str(code)
        or manifest.find("application") is None
        or manifest.find("application").get(ANDROID + "debuggable", "false") != "false"
        or any(
            item.get(ANDROID + "name") == "android.permission.REQUEST_INSTALL_PACKAGES"
            for item in manifest.findall("uses-permission")
        )
    ):
        raise release.ReleaseError(
            "Unexpected Ultra Android package, version or permissions"
        )


def check_unsigned(bundle):
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        if (
            "base/assets/index.android.bundle" not in names
            or "base/dex/classes.dex" not in names
        ):
            raise release.ReleaseError("Incomplete Ultra Android bundle")
        if any(
            name.startswith("META-INF/") and name.endswith((".RSA", ".DSA", ".EC"))
            for name in names
        ):
            raise release.ReleaseError("Unexpected signature on the unsigned bundle")


def inspect_bundle(bundle, code):
    check_unsigned(bundle)
    with zipfile.ZipFile(bundle) as archive:
        abis = {
            name.split("/")[2]
            for name in archive.namelist()
            if name.startswith("base/lib/") and name.endswith(".so")
        }
        if abis != {"arm64-v8a"}:
            raise release.ReleaseError("Unexpected native architecture")
    tool = Path(os.environ["RUNNER_TEMP"]) / "bundletool.jar"
    java = ["java", "-jar", str(tool)]
    subprocess.run(
        [*java, "validate", f"--bundle={bundle}"], check=True, stdout=subprocess.DEVNULL
    )
    xml = subprocess.check_output([*java, "dump", "manifest", f"--bundle={bundle}"])
    check_manifest(xml, code)
    fingerprint = digest(bundle)
    print(
        f"Verified unsigned {release.PACKAGE} code {code}, arm64, {bundle.stat().st_size} bytes, SHA-256 {fingerprint}"
    )
    return fingerprint


def build_unsigned(code):
    if PROJECT.exists():
        raise release.ReleaseError(
            "A clean checkout without a generated Android project is required"
        )
    env = dict(os.environ, CI="1", EXPO_NO_DOTENV="1")
    subprocess.run(
        ["pnpm", "exec", "vp", "test", "run", *release.TESTS],
        cwd=MOBILE,
        env=env,
        check=True,
    )
    config = release.android_push_config()
    env.update(
        APP_VARIANT="production",
        ULTRA_ANDROID_PLAY="1",
        ULTRA_ANDROID_GOOGLE_SERVICES_FILE=str(config),
        ULTRA_ANDROID_VERSION_CODE=str(code),
        NODE_ENV="production",
    )
    subprocess.run(
        ["pnpm", "exec", "expo", "prebuild", "--platform", "android", "--no-install"],
        cwd=MOBILE,
        env=env,
        check=True,
    )
    copied = PROJECT / "app/google-services.json"
    if copied.is_symlink() or digest(copied) != digest(config):
        raise release.ReleaseError("Unexpected Firebase configuration")
    copied.chmod(0o600)
    subprocess.run(
        [
            "./gradlew",
            "--no-daemon",
            "--max-workers=2",
            release.release_jvm_args(PROJECT),
            "-I",
            str(Path(__file__).with_name("unsigned.gradle")),
            "-PreactNativeArchitectures=arm64-v8a",
            ":app:bundleRelease",
        ],
        cwd=PROJECT,
        env=env,
        check=True,
    )
    return inspect_bundle(BUNDLE, code)


def main():
    os.umask(0o077)
    code = int(os.environ["VERSION_CODE"])
    if not 1 <= code <= release.MAX_CODE:
        raise ValueError("Invalid version code")
    revision = release.verify_source(os.environ["REVISION"])
    print("Preparing Ultra", revision, flush=True)
    with private_home(release, {"ANDROID_FIREBASE": "google-services.json"}):
        fingerprint = build_unsigned(code)
    encrypt(BUNDLE, Path(os.environ["RUNNER_TEMP"]) / "unsigned.cms")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"digest={fingerprint}", file=output)


if __name__ == "__main__":
    try:
        main()
    except OSError as exc:
        sys.exit(f"Unsigned build failed (OS error {exc.errno})")
    except Exception as exc:  # noqa: BLE001 - suppress sensitive diagnostics at the CLI boundary
        # Configuration parsers may include raw input in the error message.
        sys.exit(f"Unsigned build failed ({type(exc).__name__})")
