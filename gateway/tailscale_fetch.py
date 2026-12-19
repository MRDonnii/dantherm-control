#!/usr/bin/env python3
"""Download the official Tailscale static binaries (amd64, arm64, arm/armv7l).

SHA-256 is checked against the values below (taken from
https://pkgs.tailscale.com/stable/<file>.sha256). Standard library only.

Usage: tailscale_fetch.py <arch> <dest-dir>   arch: amd64 | arm64 | arm
"""
from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

VERSION = "1.106.4"
SHA256 = {
    "amd64": "b2ed0c7b6109669d690ceef57e9112a0fc24f45c5cafacdc2ae999a91d1050f1",
    "arm64": "60f9338104b1fef6cb1a9bfc2343ada46af245f31ec725851df267b8fa4d987d",
    "arm": "6ecc5b5f00c904fb2d43c4cde328093e7fce112f3b4a844012d455dc4671550a",
}
ALIASES = {
    "x86_64": "amd64",
    "aarch64": "arm64",
    "arm64/v8": "arm64",
    "armv7l": "arm",
    "armv6l": "arm",
    "armhf": "arm",
}
BINARIES = ("tailscale", "tailscaled")
MARKER = "VERSION"


def normalize_arch(arch: str) -> str | None:
    arch = ALIASES.get(arch.lower(), arch.lower())
    return arch if arch in SHA256 else None


def installed_version(dest: Path) -> str:
    try:
        if all((dest / b).is_file() for b in BINARIES):
            return (dest / MARKER).read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def fetch(arch: str, dest: Path) -> None:
    name = f"tailscale_{VERSION}_{arch}.tgz"
    with urllib.request.urlopen(f"https://pkgs.tailscale.com/stable/{name}", timeout=120) as resp:
        data = resp.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256[arch]:
        raise ValueError(f"checksum mismatch for {name}: {digest}")
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for binary in BINARIES:
            src = tf.extractfile(f"tailscale_{VERSION}_{arch}/{binary}")
            if src is None:
                raise ValueError(f"{binary} missing in {name}")
            tmp = dest / f".{binary}.new"
            tmp.write_bytes(src.read())
            tmp.chmod(0o755)
            os.replace(tmp, dest / binary)
    (dest / MARKER).write_text(VERSION, encoding="utf-8")


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: tailscale_fetch.py <arch> <dest-dir>", file=sys.stderr)
        return 2
    arch = normalize_arch(sys.argv[1])
    if arch is None:
        print(f"Tailscale: unsupported arch {sys.argv[1]!r}", file=sys.stderr)
        return 2
    try:
        fetch(arch, Path(sys.argv[2]))
    except (OSError, ValueError, KeyError, tarfile.TarError) as exc:
        print(f"Tailscale: {exc}", file=sys.stderr)
        return 1
    print(f"Tailscale {VERSION} ({arch}) OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
