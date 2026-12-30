"""Build an unsigned TECHO5 owner entry. No listener or installation."""

import json
import sys
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit


def entry(folder: Path, base: str):
    url = urlsplit(base)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Use a base URL without credentials, query or fragment")

    def pin(name):
        raw = (folder / name).read_bytes()
        return {
            "url": base.rstrip("/") + "/" + name,
            "sha256": sha256(raw).hexdigest(),
            "size": len(raw),
        }

    manifest = json.loads((folder / "addon.json").read_bytes())
    version = {
        key: manifest[key]
        for key in (
            "version",
            "api",
            "capabilities",
            "memory_mb",
            "ports",
            "root",
            "drawer",
        )
    }
    cloud = manifest["id"] == "cloud-club"
    if cloud:
        version["looks"] = True
    else:
        version["commands"] = [c["name"] for c in manifest["commands"]]
    version.update(
        disk_mb=10,
        requires=["api1", "screen1", "page1", "face1", "look1", "look2"]
        if cloud
        else ["api1", "screen1", "hold1", "page1"],
        min_techo5={"show": "v1.6.91"},
        boards=["cronos"],
        manifest=pin("addon.json"),
        binaries={arch: pin(manifest["id"] + "-" + arch) for arch in ("arm", "arm64")},
    )
    return {
        "id": manifest["id"],
        "name": "Cloud Club" if cloud else "Mira Kids",
        "author": "Mira Kids contributors",
        "summary": "Local illustrated clock and touch launcher for Mira Kids."
        if cloud
        else "Local quizzes, animal clues and stories with Home Assistant.",
        "repo": "https://github.com/gr33nh07n/mira-techo5",
        "versions": [version],
    }


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python3 kids/entry.py BUILD_DIRECTORY BASE_URL")
    print(json.dumps(entry(Path(sys.argv[1]), sys.argv[2]), indent=2))
