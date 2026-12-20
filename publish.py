"""Check a transferred bundle, sign, and publish only to Ultra's internal track."""

import os
import re
import subprocess
import sys
from pathlib import Path

from mipmap.play import release

from hosted import inspect_bundle
from transport import decrypt, digest, private_home


def java_tool(name, *args):
    tool = Path(os.environ["JAVA_HOME"]) / "bin" / name
    result = subprocess.run(
        [tool, "-J-Duser.language=en", "-J-Duser.country=US", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if result.returncode:
        raise release.ReleaseError(f"{name} failed with exit {result.returncode}")
    return result.stdout


def sign(unsigned, signed):
    key = release.private_file("upload.p12")
    password = release.private_file("upload.pass")
    store = ["-storetype", "PKCS12", "-keystore", key, "-storepass:file", password]
    listing = java_tool("keytool", "-list", "-v", *store)
    aliases = re.findall(r"^Alias name: (.+)$", listing, flags=re.MULTILINE)
    if len(aliases) != 1 or listing.count("Entry type: PrivateKeyEntry") != 1:
        raise release.ReleaseError("Expected exactly one Android upload key")
    (alias,) = aliases
    java_tool(
        "jarsigner",
        *store,
        "-keypass:file",
        password,
        "-signedjar",
        signed,
        unsigned,
        alias,
    )
    result = java_tool("jarsigner", "-verify", "-strict", *store, signed, alias)
    if "jar verified." not in result:
        raise release.ReleaseError("Upload certificate did not verify")
    release.verify_bundle(signed)
    print("Verified signed release and upload certificate", digest(signed), flush=True)


def deliver(mode, revision, code, signed):
    if mode not in ("validate", "publish") or not 1 <= code <= release.MAX_CODE:
        raise release.ReleaseError("Invalid Android release request")
    release.verify_source(revision)
    release.verify_bundle(signed)
    if mode == "validate":
        # A new edit could invalidate a concurrent legacy release. Use known
        # Play-generated APK metadata instead, without opening any edit.
        url = release.API.removesuffix("/edits") + "/generatedApks/63"
        with release.play_session() as session:
            response = session.get(url, allow_redirects=False, timeout=30)
            if response.status_code != 200 or not response.json().get("generatedApks"):
                raise release.ReleaseError("Could not verify Play access to Ultra")
        print("Verified Google Play access. No edit or upload.")
        return None
    with release.temporary_edit() as edit:
        maximum, existing = edit.inspect(revision)
        print(
            "Google Play access verified. Highest Android version code",
            maximum,
            flush=True,
        )
        if existing is not None:
            print(
                f"Confirmed existing Google Play internal version {existing} for {revision}"
            )
            return existing
        if code <= maximum:
            raise release.ReleaseError("Version code must be above the Play maximum")
        release.verify_source(revision)
        edit.stage(signed, revision, code)
        release.verify_source(revision)
        edit.commit()
    # A lost commit response is reconciled by the next manual run via inspect.
    with release.temporary_edit() as verification:
        _, observed = verification.inspect(revision)
        if observed != code:
            raise release.ReleaseError("Internal track confirmation failed")
    print(f"Confirmed Google Play internal version {code} for {revision}")
    return code


def main(action):
    os.umask(0o077)
    work = Path(os.environ["RUNNER_TEMP"])
    unsigned, signed = work / "ultra.aab", work / "signed.aab"
    revision = os.environ["REVISION"]
    code = int(os.environ["VERSION_CODE"])
    if not re.fullmatch("[a-f0-9]{40}", revision) or not 1 <= code <= release.MAX_CODE:
        raise ValueError("Invalid Android release identity")
    if action == "inspect":
        decrypt(work / "delivery/unsigned.cms", unsigned, os.environ["BUNDLE_DIGEST"])
        inspect_bundle(unsigned, code)
    elif action == "sign":
        with private_home(
            release, {"UPLOAD_P12": "upload.p12", "UPLOAD_PASSWORD": "upload.pass"}
        ):
            if digest(unsigned) != os.environ["BUNDLE_DIGEST"]:
                raise release.ReleaseError("Changed bundle before signing")
            sign(unsigned, signed)
    elif action in ("validate", "publish"):
        with private_home(release, {"PLAY_PUBLISHER": "publisher.json"}):
            result = deliver(action, revision, code, signed)
        if result is not None:
            with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                print(f"published={result}", file=output)
    else:
        raise ValueError("Unknown action")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except release.ReleaseError as exc:
        # These messages come only from the pinned release helper and this file.
        sys.exit(str(exc))
    except Exception as exc:  # noqa: BLE001 - suppress sensitive diagnostics at the CLI boundary
        # Avoid response bodies, tool output, and credentials in a public job log.
        sys.exit(f"Protected release step failed ({type(exc).__name__})")
