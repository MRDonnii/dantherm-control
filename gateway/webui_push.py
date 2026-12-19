"""Standard Web Push notifications (RFC 8030 / 8291 aes128gcm / 8292 VAPID).

Works with iOS 16.4+ (installed PWA on home screen), Android Chrome and desktop
browsers over HTTPS (e.g. via built-in Tailscale HTTPS).

VAPID keys and device subscriptions are stored in ``webui-push.json`` (0600)
next to ``webui-auth.json``. Endpoints and subscription keys are never logged.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

LOG = logging.getLogger("hch5-push")

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    HAS_CRYPTO = True
except Exception:  # noqa: BLE001 - graceful degradation before cryptography is installed
    HAS_CRYPTO = False

SEVERITIES = ("info", "warning", "critical")
MAX_SUBSCRIPTIONS_PER_USER = 12
DEFAULT_SUBJECT = "mailto:dantherm@localhost"


def _b64u_enc(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_dec(text: str) -> bytes:
    s = str(text or "").strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


def _hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt, ikm, hashlib.sha256).digest()


def _hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    out = b""
    prev = b""
    counter = 1
    while len(out) < length:
        prev = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha256).digest()
        out += prev
        counter += 1
    return out[:length]


def encrypt_aes128gcm(payload: bytes, ua_public_bytes: bytes, auth_secret: bytes) -> bytes:
    """Encrypt Web Push payload per RFC 8291 (aes128gcm content coding)."""
    if not HAS_CRYPTO:
        raise RuntimeError("cryptography mangler")
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public_bytes)
    as_priv = ec.generate_private_key(ec.SECP256R1())
    as_pub_bytes = as_priv.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    shared = as_priv.exchange(ec.ECDH(), ua_pub)
    salt = os.urandom(16)

    prk_key = _hkdf_extract(auth_secret, shared)
    key_info = b"WebPush: info\x00" + ua_public_bytes + as_pub_bytes
    ikm = _hkdf_expand(prk_key, key_info, 32)

    prk = _hkdf_extract(salt, ikm)
    cek = _hkdf_expand(prk, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf_expand(prk, b"Content-Encoding: nonce\x00", 12)

    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    rs = (4096).to_bytes(4, "big")
    header = salt + rs + bytes([len(as_pub_bytes)]) + as_pub_bytes
    return header + ciphertext


def vapid_auth_header(endpoint: str, priv_pem: bytes, pub_raw: bytes, subject: str = DEFAULT_SUBJECT) -> str:
    """Build RFC 8292 Authorization: vapid t=..., k=... header."""
    if not HAS_CRYPTO:
        raise RuntimeError("cryptography mangler")
    parsed = urlparse(endpoint)
    aud = f"{parsed.scheme}://{parsed.netloc}"
    header = _b64u_enc(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = _b64u_enc(
        json.dumps(
            {"aud": aud, "exp": int(time.time()) + 12 * 3600, "sub": subject},
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    priv = serialization.load_pem_private_key(priv_pem, password=None)
    der_sig = priv.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    jwt = f"{header}.{claims}.{_b64u_enc(raw_sig)}"
    return f"vapid t={jwt}, k={_b64u_enc(pub_raw)}"


def validate_endpoint(endpoint: str) -> str:
    url = str(endpoint or "").strip()
    if len(url) > 2048:
        raise ValueError("Push-endpoint er for langt")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Push-endpoint skal bruge HTTPS")
    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise ValueError("Ugyldigt push-endpoint")
    ip = None
    with contextlib.suppress(ValueError):
        ip = ipaddress.ip_address(host)
    if ip is not None and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast):
        raise ValueError("Ugyldigt push-endpoint")
    return url


def _endpoint_host(endpoint: str) -> str:
    try:
        return urlparse(endpoint).hostname or "ukendt"
    except Exception:
        return "ukendt"


class PushService:
    """Manages VAPID keys, per-user push subscriptions, preferences, and delivery."""

    def __init__(self, path: str | Path, *, site_name: str = "Dantherm Control") -> None:
        self.path = Path(path)
        self.site_name = site_name
        self.lock = threading.RLock()

    @property
    def available(self) -> bool:
        return HAS_CRYPTO

    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, ValueError):
            pass
        return {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def _ensure_keys(self, data: dict[str, Any]) -> tuple[bytes, bytes]:
        if not HAS_CRYPTO:
            raise RuntimeError("Python-pakken 'cryptography' mangler på Pi'en")
        vapid = data.get("vapid") or {}
        if vapid.get("private_pem") and vapid.get("public_b64"):
            return vapid["private_pem"].encode("ascii"), _b64u_dec(vapid["public_b64"])
        priv = ec.generate_private_key(ec.SECP256R1())
        priv_pem = priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        pub_raw = priv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        data["vapid"] = {
            "private_pem": priv_pem.decode("ascii"),
            "public_b64": _b64u_enc(pub_raw),
            "created_at": int(time.time()),
        }
        self._save(data)
        return priv_pem, pub_raw

    def public_key(self) -> str:
        if not HAS_CRYPTO:
            return ""
        with self.lock:
            data = self._load()
            _, pub_raw = self._ensure_keys(data)
            return _b64u_enc(pub_raw)

    def preferences(self, data: dict[str, Any] | None = None) -> dict[str, Any]:
        d = self._load() if data is None else data
        p = d.get("preferences") or {}
        sev = str(p.get("min_severity") or "warning").lower()
        if sev not in SEVERITIES:
            sev = "warning"
        return {
            "enabled": p.get("enabled", True) is not False,
            "min_severity": sev,
            "resolved": p.get("resolved", True) is not False,
        }

    def update_preferences(self, *, enabled: bool | None = None, min_severity: str | None = None, resolved: bool | None = None) -> dict[str, Any]:
        with self.lock:
            data = self._load()
            prefs = self.preferences(data)
            if enabled is not None:
                prefs["enabled"] = bool(enabled)
            if min_severity is not None:
                sev = str(min_severity).lower()
                if sev not in SEVERITIES:
                    raise ValueError("Ugyldigt alarmniveau")
                prefs["min_severity"] = sev
            if resolved is not None:
                prefs["resolved"] = bool(resolved)
            data["preferences"] = prefs
            self._save(data)
            return prefs

    def status(self, username: str) -> dict[str, Any]:
        with self.lock:
            data = self._load()
            pub = self.public_key() if HAS_CRYPTO else ""
            subs = [s for s in (data.get("subscriptions") or []) if s.get("username") == username]
            devices = [
                {
                    "id": s.get("id"),
                    "label": s.get("label") or "Enhed",
                    "host": _endpoint_host(s.get("endpoint", "")),
                    "created_at": s.get("created_at"),
                    "last_ok": s.get("last_ok"),
                }
                for s in subs
            ]
            return {
                "available": HAS_CRYPTO,
                "public_key": pub,
                "devices": devices,
                "total_devices": len(data.get("subscriptions") or []),
                "preferences": self.preferences(data),
            }

    def has_active_subscriptions(self) -> bool:
        if not HAS_CRYPTO:
            return False
        with self.lock:
            data = self._load()
            return bool(self.preferences(data).get("enabled") and (data.get("subscriptions") or []))

    def subscribe(self, username: str, subscription: dict[str, Any], label: str = "") -> dict[str, Any]:
        if not HAS_CRYPTO:
            raise ValueError("Push-notifikationer kræver Python-pakken 'cryptography'")
        if not isinstance(subscription, dict):
            raise ValueError("Ugyldigt push-abonnement")
        endpoint = validate_endpoint(subscription.get("endpoint", ""))
        keys = subscription.get("keys") or {}
        p256dh = str(keys.get("p256dh") or "").strip()
        auth = str(keys.get("auth") or "").strip()
        try:
            pub_bytes = _b64u_dec(p256dh)
            auth_bytes = _b64u_dec(auth)
        except Exception as exc:
            raise ValueError("Ugyldige push-nøgler") from exc
        if len(pub_bytes) != 65 or pub_bytes[0] != 4 or len(auth_bytes) != 16:
            raise ValueError("Ugyldigt push-nøgleformat")
        clean_label = str(label or "Telefon / Browser").strip()[:80] or "Enhed"
        now = int(time.time())
        with self.lock:
            data = self._load()
            self._ensure_keys(data)
            subs: list[dict[str, Any]] = list(data.get("subscriptions") or [])
            subs = [s for s in subs if s.get("endpoint") != endpoint]
            user_subs = [s for s in subs if s.get("username") == username]
            if len(user_subs) >= MAX_SUBSCRIPTIONS_PER_USER:
                oldest_id = user_subs[0].get("id")
                subs = [s for s in subs if s.get("id") != oldest_id]
            entry = {
                "id": secrets.token_hex(8),
                "username": username,
                "label": clean_label,
                "endpoint": endpoint,
                "p256dh": p256dh,
                "auth": auth,
                "created_at": now,
                "last_ok": None,
            }
            subs.append(entry)
            data["subscriptions"] = subs
            self._save(data)
            return {"id": entry["id"], "label": entry["label"], "host": _endpoint_host(endpoint)}

    def unsubscribe(self, username: str, *, sub_id: str = "", endpoint: str = "") -> bool:
        with self.lock:
            data = self._load()
            subs = list(data.get("subscriptions") or [])
            before = len(subs)
            subs = [
                s
                for s in subs
                if not (
                    s.get("username") == username
                    and ((sub_id and s.get("id") == sub_id) or (endpoint and s.get("endpoint") == endpoint))
                )
            ]
            if len(subs) == before:
                return False
            data["subscriptions"] = subs
            self._save(data)
            return True

    def _deliver_one(self, sub: dict[str, Any], payload_bytes: bytes, priv_pem: bytes, pub_raw: bytes, urgency: str = "normal") -> tuple[bool, int]:
        endpoint = str(sub.get("endpoint") or "")
        body = encrypt_aes128gcm(payload_bytes, _b64u_dec(sub["p256dh"]), _b64u_dec(sub["auth"]))
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Encoding": "aes128gcm",
            "TTL": "86400",
            "Urgency": urgency,
            "Authorization": vapid_auth_header(endpoint, priv_pem, pub_raw),
        }
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return 200 <= resp.status < 300, int(resp.status)
        except urllib.error.HTTPError as exc:
            return False, int(exc.code)
        except Exception as exc:
            LOG.warning("Push delivery to %s failed: %s", _endpoint_host(endpoint), type(exc).__name__)
            return False, 0

    def send(
        self,
        title: str,
        body: str,
        *,
        url: str = "/",
        tag: str = "dantherm",
        urgency: str = "normal",
        username: str | None = None,
    ) -> dict[str, int]:
        if not HAS_CRYPTO:
            return {"sent": 0, "failed": 0, "removed": 0}
        with self.lock:
            data = self._load()
            subs = list(data.get("subscriptions") or [])
            if username:
                subs = [s for s in subs if s.get("username") == username]
            if not subs:
                return {"sent": 0, "failed": 0, "removed": 0}
            priv_pem, pub_raw = self._ensure_keys(data)
        payload = json.dumps(
            {"title": title[:120], "body": body[:300], "url": url, "tag": tag},
            separators=(",", ":"),
        ).encode("utf-8")
        sent = failed = 0
        dead_ids: set[str] = set()
        ok_ids: set[str] = set()
        for sub in subs:
            ok, code = self._deliver_one(sub, payload, priv_pem, pub_raw, urgency=urgency)
            if ok:
                sent += 1
                ok_ids.add(str(sub.get("id")))
            else:
                failed += 1
                if code in (404, 410):
                    dead_ids.add(str(sub.get("id")))
        if ok_ids or dead_ids:
            now = int(time.time())
            with self.lock:
                data = self._load()
                updated = []
                for s in data.get("subscriptions") or []:
                    sid = str(s.get("id"))
                    if sid in dead_ids:
                        continue
                    if sid in ok_ids:
                        s["last_ok"] = now
                    updated.append(s)
                data["subscriptions"] = updated
                self._save(data)
        return {"sent": sent, "failed": failed, "removed": len(dead_ids)}

    def notify_alarm(self, event: str, alarm: dict[str, Any]) -> None:
        if not self.has_active_subscriptions():
            return
        prefs = self.preferences()
        if event == "resolved" and not prefs.get("resolved", True):
            return
        severity = str(alarm.get("severity") or "warning").lower()
        if severity not in SEVERITIES:
            severity = "warning"
        min_idx = SEVERITIES.index(prefs.get("min_severity", "warning"))
        if event != "resolved" and SEVERITIES.index(severity) < min_idx:
            return
        title_txt = str(alarm.get("title") or alarm.get("code") or "Alarm")
        text = str(alarm.get("text") or "")
        if event == "resolved":
            title = f"{self.site_name} · Løst: {title_txt}"
            body = text or "Alarmen er ikke længere aktiv."
            urgency = "normal"
        else:
            prefix = "Kritisk" if severity == "critical" else "Advarsel" if severity == "warning" else "Info"
            title = f"{self.site_name} · {prefix}: {title_txt}"
            body = text or "Se Diagnostik & Alarmer i Dantherm Control."
            urgency = "high" if severity == "critical" else "normal"
        threading.Thread(
            target=self.send,
            kwargs={"title": title, "body": body, "url": "/", "tag": f"alarm-{alarm.get('code', 'hch5')}", "urgency": urgency},
            daemon=True,
        ).start()
