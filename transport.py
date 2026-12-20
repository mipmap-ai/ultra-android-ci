"""Ephemeral files for the transfer between GitHub-hosted runners."""

import base64
import hashlib
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def private_value(name, path):
    data = base64.b64decode(os.environ.pop(name), validate=True)
    if not data:
        raise ValueError(f"Missing {name}")
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "wb"
    ) as f:
        f.write(data)


@contextmanager
def private_home(release, mapping):
    original = release.HOME
    with tempfile.TemporaryDirectory() as directory:
        release.HOME = Path(directory)
        try:
            for env, name in mapping.items():
                private_value(env, release.HOME / name)
            yield
        finally:
            release.HOME = original


def encrypt(bundle, output):
    with tempfile.TemporaryDirectory() as directory:
        cert = Path(directory) / "recipient.pem"
        private_value("TRANSFER_CERT", cert)
        subprocess.run(
            [
                "openssl",
                "cms",
                "-encrypt",
                "-binary",
                "-aes-256-gcm",
                "-outform",
                "DER",
                "-in",
                bundle,
                "-out",
                output,
                cert,
            ],
            check=True,
            capture_output=True,
        )


def decrypt(archive, bundle, expected):
    with tempfile.TemporaryDirectory() as directory:
        key = Path(directory) / "recipient.key"
        private_value("TRANSFER_KEY", key)
        subprocess.run(
            [
                "openssl",
                "cms",
                "-decrypt",
                "-binary",
                "-inform",
                "DER",
                "-inkey",
                key,
                "-in",
                archive,
                "-out",
                bundle,
            ],
            check=True,
            capture_output=True,
        )
    if digest(bundle) != expected:
        raise ValueError("Bundle digest changed during transfer")
