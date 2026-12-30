"""Create the display signing key on HA. Only export its raw public part."""

import os
import stat
import subprocess
import sys
from pathlib import Path


def public_key(config):
    folder = Path(config) / ".storage" / "mira_kids"
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError("Private folder required")
    dest = folder / "display.pem"
    if not dest.exists():
        key = subprocess.check_output(["openssl", "genpkey", "-algorithm", "ED25519"])
        with os.fdopen(
            os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600),
            "wb",
        ) as f:
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
    info = dest.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError("Private file required")
    der = subprocess.check_output(
        ["openssl", "pkey", "-in", str(dest), "-pubout", "-outform", "DER"],
        stdin=subprocess.DEVNULL,
    )
    if len(der) != 44 or not der.startswith(bytes.fromhex("302a300506032b6570032100")):
        raise ValueError("Expected an Ed25519 public key")
    return der[12:].hex()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage on HA: python3 pair.py CONFIG_DIRECTORY")
    print(public_key(sys.argv[1]))
