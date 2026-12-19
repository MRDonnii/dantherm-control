"""TOTP two-factor authentication (RFC 6238) + recovery codes + external-request detection.

Pure standard library (zero external packages). Designed to match EV Ledger's
two-factor model: by default 2FA is required when logging in from outside the
LAN (via Tailscale HTTPS or a reverse proxy), or optionally on every login
(mode="always").
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import struct
import time
from collections.abc import Mapping
from urllib.parse import quote

TOTP_PERIOD = 30
TOTP_DIGITS = 6
TOTP_WINDOW = 1
RECOVERY_COUNT = 8
RECOVERY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
ISSUER = "Dantherm Control"

PROXY_HEADERS = (
    "cf-connecting-ip",
    "cf-ray",
    "cf-visitor",
    "tailscale-user-login",
    "tailscale-user-name",
    "x-forwarded-for",
    "x-forwarded-proto",
    "x-forwarded-host",
    "forwarded",
)


def generate_secret(nbytes: int = 20) -> str:
    return base64.b32encode(secrets.token_bytes(nbytes)).decode("ascii").rstrip("=")


def _b32decode(secret: str) -> bytes:
    cleaned = "".join(secret.strip().upper().split())
    pad = "=" * ((8 - len(cleaned) % 8) % 8)
    return base64.b32decode(cleaned + pad, casefold=True)


def totp_code(secret: str, *, for_time: float | None = None, step_offset: int = 0) -> str:
    ts = time.time() if for_time is None else for_time
    counter = int(ts // TOTP_PERIOD) + step_offset
    key = _b32decode(secret)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[off : off + 4])[0] & 0x7FFFFFFF) % (10**TOTP_DIGITS)
    return f"{code:0{TOTP_DIGITS}d}"


def verify_totp(
    secret: str,
    code: str,
    *,
    last_step: int | None = None,
    for_time: float | None = None,
) -> int | None:
    """Return the matched TOTP time step on success, else None (with replay guard)."""
    cleaned = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(cleaned) != TOTP_DIGITS or not secret:
        return None
    ts = time.time() if for_time is None else for_time
    base_step = int(ts // TOTP_PERIOD)
    for offset in range(-TOTP_WINDOW, TOTP_WINDOW + 1):
        step = base_step + offset
        if last_step is not None and step <= last_step:
            continue
        try:
            expected = totp_code(secret, for_time=step * TOTP_PERIOD)
        except Exception:
            return None
        if hmac.compare_digest(expected, cleaned):
            return step
    return None


def otpauth_uri(secret: str, username: str, issuer: str = ISSUER) -> str:
    label = quote(f"{issuer}:{username}", safe=":")
    return (
        f"otpauth://totp/{label}?secret={quote(secret)}&issuer={quote(issuer)}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD}"
    )


def generate_recovery_codes(count: int = RECOVERY_COUNT) -> list[str]:
    codes: list[str] = []
    for _ in range(count):
        part1 = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(4))
        part2 = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(4))
        codes.append(f"{part1}-{part2}")
    return codes


def normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def hash_recovery_code(code: str, salt: str | None = None) -> str:
    norm = normalize_recovery_code(code)
    s = salt or secrets.token_hex(12)
    dk = hashlib.pbkdf2_hmac("sha256", norm.encode("utf-8"), s.encode("ascii"), 100_000)
    return f"pbkdf2$100000${s}${dk.hex()}"


def verify_recovery_code(code: str, stored_hashes: list[str]) -> int | None:
    """Return index of matched recovery code hash, or None."""
    norm = normalize_recovery_code(code)
    if len(norm) < 6:
        return None
    for idx, entry in enumerate(stored_hashes or []):
        parts = str(entry).split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2":
            continue
        try:
            rounds = int(parts[1])
            salt = parts[2]
            expected = parts[3]
        except ValueError:
            continue
        dk = hashlib.pbkdf2_hmac("sha256", norm.encode("utf-8"), salt.encode("ascii"), rounds).hex()
        if hmac.compare_digest(dk, expected):
            return idx
    return None


def _is_private_lan(addr: str) -> bool:
    if not addr:
        return False
    try:
        ip = ipaddress.ip_address(addr.strip())
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # CGNAT (100.64.0.0/10) is Tailscale VPN — always external!
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.IPv4Network("100.64.0.0/10"):
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def is_external_request(peer_ip: str, headers: Mapping[str, str], *, via_tailscale: bool = False) -> bool:
    """True when the request came via Tailscale, a proxy, or a non-LAN IP."""
    if via_tailscale:
        return True
    low = {str(k).lower(): str(v).strip() for k, v in headers.items()}
    if any(low.get(h) for h in PROXY_HEADERS):
        return True
    return not _is_private_lan(peer_ip)
