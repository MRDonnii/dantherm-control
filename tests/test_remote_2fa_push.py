"""Tests for built-in Tailscale HTTPS, TOTP 2FA, and Web Push in Dantherm Control."""
from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gateway"))

import remote_access
import tailscale_fetch
import webui_auth
import webui_mail
import webui_push
import webui_twofactor as twofa


class FakeProc:
    def __init__(self, stdout_bytes: bytes = b"", returncode: int | None = None):
        self.stdout = io.BytesIO(stdout_bytes)
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def communicate(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.stdout.getvalue(), b""

    def send_signal(self, sig):
        self.returncode = 0

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_tailscale_fetch_supports_pi_armv7l_and_checks_sha256(tmp_path, monkeypatch):
    assert tailscale_fetch.normalize_arch("x86_64") == "amd64"
    assert tailscale_fetch.normalize_arch("aarch64") == "arm64"
    assert tailscale_fetch.normalize_arch("armv7l") == "arm"
    assert tailscale_fetch.normalize_arch("armhf") == "arm"
    assert tailscale_fetch.normalize_arch("riscv64") is None

    class BadResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"not-a-valid-tarball"

    monkeypatch.setattr(tailscale_fetch.urllib.request, "urlopen", lambda *a, **kw: BadResp())
    with pytest.raises(ValueError, match="checksum mismatch"):
        tailscale_fetch.fetch("arm", tmp_path / "out")


def test_remote_access_lifecycle_and_loopback_trust(tmp_path, monkeypatch):
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    for name in ("tailscale", "tailscaled"):
        p = bin_dir / name
        p.write_text("#!/bin/sh\nexit 0\n")
        p.chmod(0o755)
    monkeypatch.setenv("DANTHERM_TAILSCALE_BIN_DIR", str(bin_dir))

    synced_urls: list[tuple[str, str]] = []
    svc = remote_access.RemoteAccessService(
        tmp_path / "state" / "webui-remote-access.json",
        app_port=8080,
        on_public_url=lambda new, prev: synced_urls.append((new, prev)),
    )
    monkeypatch.setattr(svc, "_ensure_loop", lambda: None)

    payload = {"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/xyz"}

    def fake_popen(argv, **kw):
        if argv[0].endswith("tailscaled"):
            return FakeProc(returncode=None)
        if "status" in argv:
            return FakeProc(json.dumps(payload).encode(), returncode=0)
        if "up" in argv:
            return FakeProc(b"https://login.tailscale.com/a/xyz\n", returncode=0)
        return FakeProc(b"", returncode=0)

    monkeypatch.setattr(remote_access, "_popen", fake_popen)

    st = svc.enable("Dantherm Huset")
    assert st["enabled"] is True
    assert st["hostname"] == "dantherm-huset"
    assert st["state"] == "needs_login"
    assert st["login_url"] == "https://login.tailscale.com/a/xyz"

    payload = {
        "BackendState": "Running",
        "Self": {"DNSName": "dantherm-huset.example.ts.net."},
        "CurrentTailnet": {"Name": "example.ts.net"},
        "CertDomains": ["dantherm-huset.example.ts.net"],
    }
    svc.refresh()
    st = svc.status()
    assert st["state"] == "running"
    assert st["https_ok"] is True
    assert st["served"] is True
    assert st["url"] == "https://dantherm-huset.example.ts.net"
    assert synced_urls[-1][0] == "https://dantherm-huset.example.ts.net"

    # Loopback trust check
    headers = {"X-Forwarded-Proto": "https", "Tailscale-User-Login": "alice@example.com"}
    assert remote_access.request_via_tailscale("127.0.0.1", headers, active=True) == (True, "alice@example.com", True)
    assert remote_access.request_via_tailscale("192.168.1.50", headers, active=True) == (False, "", False)
    assert remote_access.request_via_tailscale("127.0.0.1", headers, active=False) == (False, "", False)

    svc.logout()
    assert svc.status()["state"] == "off"
    assert not svc.dir.exists()


def test_two_factor_totp_recovery_and_external_rule(tmp_path):
    auth = webui_auth.AuthManager(tmp_path / "webui-auth.json")
    auth.save("owner", "SuperSecret123!")
    assert auth.requires_two_factor("owner", external=True) is False

    setup = auth.begin_two_factor_setup("owner")
    secret = setup["secret"]
    assert setup["otpauth_uri"].startswith("otpauth://totp/")

    # Wrong code fails
    with pytest.raises(ValueError):
        auth.enable_two_factor("owner", "000000")

    # Right code succeeds and returns 8 recovery codes
    code = twofa.totp_code(secret)
    recovery = auth.enable_two_factor("owner", code, mode="external")
    assert len(recovery) == 8
    assert auth.two_factor_status("owner")["enabled"] is True
    assert auth.requires_two_factor("owner", external=False) is False
    assert auth.requires_two_factor("owner", external=True) is True

    # Mode "always" requires 2FA on LAN too
    auth.set_two_factor_mode("owner", "always")
    assert auth.requires_two_factor("owner", external=False) is True

    # Replay guard rejects the exact same step used during setup, but recovery code works once
    chal = auth.create_two_factor_challenge("owner", remember=True)
    assert auth.verify_two_factor_challenge(chal, code) is None
    res = auth.verify_two_factor_challenge(chal, recovery[0])
    assert res == ("owner", True, True)
    assert auth.two_factor_status("owner")["recovery_remaining"] == 7

    # Used recovery code cannot be reused
    chal2 = auth.create_two_factor_challenge("owner")
    assert auth.verify_two_factor_challenge(chal2, recovery[0]) is None

    # External detection: LAN private IP is local, Tailscale CGNAT / proxy headers are external
    assert twofa.is_external_request("192.168.1.25", {}) is False
    assert twofa.is_external_request("100.64.10.20", {}) is True
    assert twofa.is_external_request("192.168.1.25", {"X-Forwarded-For": "203.0.113.5"}) is True
    assert twofa.is_external_request("127.0.0.1", {}, via_tailscale=True) is True

    # Disable requires right password
    with pytest.raises(PermissionError):
        auth.disable_two_factor("owner", "WrongPassword1!")
    auth.disable_two_factor("owner", "SuperSecret123!")
    assert auth.two_factor_status("owner")["enabled"] is False


@pytest.mark.skipif(not webui_push.HAS_CRYPTO, reason="cryptography not installed")
def test_web_push_crypto_subscribe_and_alarm_delivery(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    push = webui_push.PushService(tmp_path / "webui-push.json", site_name="Dantherm")
    pub_key = push.public_key()
    assert len(pub_key) > 60

    ua = ec.generate_private_key(ec.SECP256R1())
    ua_pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    p256dh = base64.urlsafe_b64encode(ua_pub).rstrip(b"=").decode("ascii")
    auth_b64 = base64.urlsafe_b64encode(b"0123456789abcdef").rstrip(b"=").decode("ascii")

    # Rejects non-HTTPS / private endpoints
    with pytest.raises(ValueError):
        push.subscribe("owner", {"endpoint": "http://push.example.com/sub", "keys": {"p256dh": p256dh, "auth": auth_b64}})
    with pytest.raises(ValueError):
        push.subscribe("owner", {"endpoint": "https://127.0.0.1/sub", "keys": {"p256dh": p256dh, "auth": auth_b64}})

    dev = push.subscribe(
        "owner",
        {"endpoint": "https://fcm.googleapis.com/fcm/send/test-sub-1", "keys": {"p256dh": p256dh, "auth": auth_b64}},
        label="iPhone",
    )
    assert dev["label"] == "iPhone"
    assert push.has_active_subscriptions() is True

    delivered: list[dict] = []

    class FakeResp:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=15):
        delivered.append({"url": req.full_url, "auth": req.get_header("Authorization"), "size": len(req.data or b"")})
        return FakeResp()

    monkeypatch.setattr(webui_push.urllib.request, "urlopen", fake_urlopen)
    res = push.send("Test", "Hej", username="owner")
    assert res == {"sent": 1, "failed": 0, "removed": 0}
    assert delivered[0]["auth"].startswith("vapid t=")
    assert delivered[0]["size"] > 80

    # AlarmMailer delivers push even when SMTP mail is NOT configured
    mail = webui_mail.MailService(tmp_path / "webui-mail.json")
    alarm_state = {"diagnostics_alarms": [{"code": "frost_lock", "severity": "warning", "title": "Frostlås", "text": "Kold flade"}]}
    pushed_alarms: list[tuple[str, dict]] = []
    monkeypatch.setattr(push, "notify_alarm", lambda kind, alarm: pushed_alarms.append((kind, alarm)))
    mailer = webui_mail.AlarmMailer(mail, lambda: alarm_state, push=push)
    events = mailer.check(now=10000.0)
    assert len(events) == 1
    assert pushed_alarms[0][0] == "raised"
    assert pushed_alarms[0][1]["code"] == "frost_lock"
