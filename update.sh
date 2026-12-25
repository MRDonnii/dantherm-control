#!/usr/bin/env bash
set -euo pipefail

[[ ${EUID} -eq 0 ]] || { echo "Run as root." >&2; exit 1; }
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
app=/opt/dantherm-passivelink-webui
admin=/opt/dantherm-webui
state_dir=/var/lib/dantherm-hch5-ha
config=/etc/dantherm-passivelink-webui/controller.yaml
env_file=/etc/dantherm-passivelink-webui/gateway.env
venv=${app}/venv

required_source=(
  gateway/dantherm_controller_gateway.py
  gateway/controller_runtime.py
  gateway/controller_dashboard_server.py
  gateway/dashboard_server.py
  gateway/webui_auth.py
  gateway/webui_twofactor.py
  gateway/webui_push.py
  gateway/tailscale_fetch.py
  gateway/remote_access.py
  gateway/kontrolrum_sso.py
  gateway/webui_mail.py
  gateway/webui_permissions.py
  gateway/week_schedule.py
  gateway/controller_token.py
  gateway/api_keys.py
  gateway/event_log.py
  gateway/balancing_store.py
  gateway/afterheat_valve.py
  gateway/shelly_valve.py
  gateway/afterheat_air_source.py
  gateway/shelly_ble.py
  gateway/webui/index.html
  gateway/webui/controller.html
  gateway/webui/login.html
  gateway/webui/manifest.webmanifest
  gateway/webui/sw.js
  systemd/dantherm-webui-gateway.service
  systemd/dantherm-webui-admin.service
  VERSION
)
for rel in "${required_source[@]}"; do
  [[ -f ${source_dir}/${rel} ]] || { echo "Update source is incomplete: ${rel} missing." >&2; exit 2; }
done
[[ -x ${venv}/bin/python ]] || { echo "Existing HCH5 Control virtualenv is missing; use the installer/recovery path." >&2; exit 2; }
[[ -f ${config} && -f ${env_file} ]] || { echo "Persistent HCH5 Control configuration is missing; refusing in-place update." >&2; exit 2; }
# Bluetooth reserve for the Shelly valve: keep bleak in the venv when the reserve is switched on.
# Best effort only - an update never fails because pip cannot reach the internet.
if grep -qE '"afterheat_shelly_ble": *true' "${state_dir}/controller.json" 2>/dev/null && ! "${venv}/bin/python" -c 'import bleak' 2>/dev/null; then
  "${venv}/bin/pip" install -q 'bleak>=0.22,<2' || echo "Warning: could not install bleak; the Shelly Bluetooth reserve stays off until it is installed." >&2
fi
# Web Push (VAPID / AES-GCM): ensure cryptography is available in the venv (best effort).
if ! "${venv}/bin/python" -c 'import cryptography' 2>/dev/null; then
  "${venv}/bin/pip" install -q 'cryptography>=38' || echo "Warning: could not install cryptography; Web Push notifications stay disabled until installed." >&2
fi
# Optional pressure meter on I2C (1.14.0-beta.45): the bus belongs to the group i2c, and the
# reader needs smbus2. Best effort only - without them the meter just stays switched off.
if getent group i2c >/dev/null && ! id -nG passivelink-webui 2>/dev/null | tr ' ' '\n' | grep -qx i2c; then
  usermod -aG i2c passivelink-webui || echo "Warning: could not add passivelink-webui to the group i2c." >&2
fi
if ! "${venv}/bin/python" -c 'import smbus2' 2>/dev/null; then
  "${venv}/bin/pip" install -q --retries 1 --timeout 15 'smbus2>=0.4,<1' || echo "Warning: could not install smbus2; the pressure meter stays off until it is installed." >&2
fi

read_env() {
  local key=$1
  sed -n "s/^${key}=//p" "${env_file}" | head -1
}
web_port=$(read_env WEBUI_PORT); web_port=${web_port:-8080}
raw_port=$(read_env GATEWAY_PORT); raw_port=${raw_port:-4196}
device=$(read_env RS485_DEVICE)
# The health check never reads an API key. Only whether one that can control
# the unit exists before the update (old token or a key in api-keys.json), so
# the check below can confirm Home Assistant still has one afterwards.
expected_control_keys=0
if [[ -s ${state_dir}/controller-token.json ]] || grep -q '^DANTHERM_CONTROLLER_TOKEN=.' "${env_file}"; then
  expected_control_keys=1
fi
if [[ -f ${state_dir}/api-keys.json ]] && python3 - "${state_dir}/api-keys.json" <<'PY' 2>/dev/null
import json, sys
keys = json.load(open(sys.argv[1])).get("keys") or []
raise SystemExit(0 if any(k.get("scope") in ("control", "admin") for k in keys) else 1)
PY
then
  expected_control_keys=1
fi
[[ ${web_port} =~ ^[0-9]+$ && ${raw_port} =~ ^[0-9]+$ ]] || { echo "Invalid saved port configuration." >&2; exit 2; }
[[ ${device} == /dev/serial/by-id/* ]] || { echo "Saved RS485 device is not a stable /dev/serial/by-id/... path; refusing restart." >&2; exit 2; }
[[ -e ${device} ]] || { echo "Saved RS485 device is currently unavailable: ${device}. Live service is left untouched." >&2; exit 2; }

for legacy in dantherm-gateway.service dantherm-pi-reboot-api.service; do
  if systemctl is-active --quiet "${legacy}" 2>/dev/null; then
    echo "Legacy service ${legacy} is active; it must be stopped/masked before updating to avoid a port conflict." >&2
    exit 2
  fi
done

[[ -d ${state_dir} ]] || { echo "Persistent state directory ${state_dir} is missing; use the installer/recovery path." >&2; exit 2; }
[[ -r ${state_dir} ]] || { echo "Persistent state directory ${state_dir} is not readable; refusing update." >&2; exit 2; }

# While the afterheat frost lock is latched an update waits for thaw, unless
# it is chosen anyway (HCH5_UPDATE_FORCE=1, set by the WebUI's "update anyway").
# Exit code 3 = deferred; nothing has been changed.
if [[ ${HCH5_UPDATE_FORCE:-0} != 1 ]] && python3 - "${state_dir}/controller.json" <<'PY' 2>/dev/null
import json, sys
try:
    latched = json.load(open(sys.argv[1], encoding="utf-8")).get("frost_lock_latched") is True
except Exception:
    latched = False
raise SystemExit(0 if latched else 1)
PY
then
  echo "Frost lock is latched: update deferred until thaw. Run with HCH5_UPDATE_FORCE=1 to update anyway." >&2
  exit 3
fi
[[ ${HCH5_UPDATE_FORCE:-0} == 1 ]] && echo "HCH5_UPDATE_FORCE=1: frost deferral overridden."

stage=$(mktemp -d /tmp/hch5-control-stage.XXXXXX)
update_check=${state_dir}/update-check.json
cleanup(){ rm -rf -- "${stage}"; rm -f -- "${update_check}"; }
trap cleanup EXIT
install -d "${stage}/webui"
install -m 0755 "${source_dir}"/gateway/*.py "${stage}/"
install -m 0644 "${source_dir}"/gateway/webui/* "${stage}/webui/"
install -m 0644 "${source_dir}/VERSION" "${stage}/VERSION"

echo "[1/6] Validating staged Python files..."
"${venv}/bin/python" -m py_compile "${stage}"/*.py
PYTHONPATH="${stage}" "${venv}/bin/python" - <<'PY'
import importlib
modules = (
    "webui_auth",
    "webui_permissions",
    "webui_mail",
    "dashboard_server",
    "controller_core",
    "controller_runtime",
    "controller_dashboard_server",
    "dantherm_controller_gateway",
)
for module in modules:
    importlib.import_module(module)
print("runtime imports: OK")
PY

echo "[2/6] Validating persistent configuration..."
"${venv}/bin/python" - "${config}" <<'PY'
import sys, yaml
with open(sys.argv[1], encoding="utf-8") as handle:
    payload = yaml.safe_load(handle)
if not isinstance(payload, dict):
    raise SystemExit("controller.yaml is not a YAML object")
for section in ("serial", "raw_tcp", "dashboard", "controller"):
    if not isinstance(payload.get(section), dict):
        raise SystemExit(f"controller.yaml missing required section: {section}")
print("controller.yaml: OK")
PY

auth_fingerprint() {
  "${venv}/bin/python" - "$1" <<'PY'
import hashlib, json, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    data = json.load(handle)
if isinstance(data, dict):
    data = dict(data)
    data.pop("last_login", None)
    if isinstance(data.get("users"), list):
        data["users"] = [
            {k: v for k, v in u.items() if k != "last_login"} if isinstance(u, dict) else u
            for u in data["users"]
        ]
print(hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest())
PY
}

auth_file=${state_dir}/webui-auth.json
auth_before=""
if [[ -f ${auth_file} ]]; then
  auth_before=$(auth_fingerprint "${auth_file}")
  "${venv}/bin/python" - "${auth_file}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    data = json.load(handle)
def complete(user):
    return isinstance(user, dict) and all(user.get(key) for key in ("username", "salt", "password_hash"))
# Format 2 (webui_auth.py) holds several users; format 1 held a single owner.
users = data.get("users") if isinstance(data, dict) else None
if not (complete(data) or (isinstance(users, list) and any(complete(user) for user in users))):
    raise SystemExit("webui-auth.json is incomplete")
print("WebUI owner store: OK")
PY
fi
config_before=$(sha256sum "${config}" | awk '{print $1}')
env_before=$(sha256sum "${env_file}" | awk '{print $1}')

required_assets=(index.html controller.html login.html dashboard.js controller.js smartcontrol.js theme.css dashboard.css)
for asset in "${required_assets[@]}"; do
  [[ -s ${stage}/webui/${asset} ]] || { echo "Staged WebUI asset missing/empty: ${asset}" >&2; exit 2; }
done
if command -v node >/dev/null 2>&1; then
  echo "[3/6] Validating staged JavaScript..."
  for js in "${stage}"/webui/*.js; do node --check "${js}"; done
else
  echo "[3/6] node not installed on Pi; JavaScript syntax is covered by GitHub Validate."
fi

backup="/var/backups/hch5-control-update-$(date +%Y%m%d-%H%M%S)"
install -d -m 0700 "${backup}"
tar -czf "${backup}/app-code.tar.gz" --exclude='venv' -C "${app}" .
[[ -f ${admin}/dantherm_pi_admin_api.py ]] && cp -a "${admin}/dantherm_pi_admin_api.py" "${backup}/"
[[ -f ${admin}/diagnostics_report.py ]] && cp -a "${admin}/diagnostics_report.py" "${backup}/"
[[ -f /etc/systemd/system/dantherm-webui-gateway.service ]] && cp -a /etc/systemd/system/dantherm-webui-gateway.service "${backup}/"
[[ -f /etc/systemd/system/dantherm-webui-admin.service ]] && cp -a /etc/systemd/system/dantherm-webui-admin.service "${backup}/"
[[ -f /etc/systemd/system/dantherm-webui-onewire.service ]] && cp -a /etc/systemd/system/dantherm-webui-onewire.service "${backup}/"
if [[ -d /opt/dantherm-passivelink && -f /opt/dantherm-passivelink/onewire_temperature_server.py ]]; then
  install -d -m 0755 "${backup}/passivelink-onewire"
  cp -a /opt/dantherm-passivelink/onewire_temperature_server.py "${backup}/passivelink-onewire/"
  [[ -f /opt/dantherm-passivelink/journal_logging.py ]] && cp -a /opt/dantherm-passivelink/journal_logging.py "${backup}/passivelink-onewire/"
fi
# The API key files (the old token and the hashed keys) go into the root-only
# backup too. The gateway never changes controller-token.json when it moves
# the old token, so a rollback to 1.8.x keeps working with it.
install -d -m 0700 "${backup}/state"
for keyfile in controller-token.json api-keys.json kontrolrum-sso.json; do
  [[ -f ${state_dir}/${keyfile} ]] && cp -a "${state_dir}/${keyfile}" "${backup}/state/"
done
# The controller's own state (controller.json, fireplace/filter/night state, ...):
# a new build may migrate it, so a rollback restores the copy the old build used.
install -d -m 0700 "${backup}/state/runtime"
for statefile in "${state_dir}"/*.json; do
  [[ -f ${statefile} ]] || continue
  case $(basename -- "${statefile}") in
    controller-token.json|api-keys.json|kontrolrum-sso*.json|webui-auth.json|webui-sessions.json|update-check.json) continue ;;
  esac
  cp -a "${statefile}" "${backup}/state/runtime/"
done

rollback_ready=1
rollback() {
  local rc=${1:-1}
  echo "HCH5 Control update failed validation (rc=${rc}); restoring previous build." >&2
  set +e
  trap - TERM
  # Stop first: the new build must not rewrite its state while it is restored.
  systemctl stop dantherm-webui-gateway.service
  if [[ -f ${backup}/app-code.tar.gz ]]; then
    find "${app}" -mindepth 1 -maxdepth 1 ! -name venv -exec rm -rf -- {} +
    tar -xzf "${backup}/app-code.tar.gz" -C "${app}"
    chown -R passivelink-webui:passivelink-webui "${app}"
  fi
  [[ -f ${backup}/dantherm_pi_admin_api.py ]] && install -o root -g root -m 0755 "${backup}/dantherm_pi_admin_api.py" "${admin}/dantherm_pi_admin_api.py"
  [[ -f ${backup}/diagnostics_report.py ]] && install -o root -g root -m 0644 "${backup}/diagnostics_report.py" "${admin}/diagnostics_report.py"
  [[ -f ${backup}/dantherm-webui-gateway.service ]] && install -o root -g root -m 0644 "${backup}/dantherm-webui-gateway.service" /etc/systemd/system/
  [[ -f ${backup}/dantherm-webui-admin.service ]] && install -o root -g root -m 0644 "${backup}/dantherm-webui-admin.service" /etc/systemd/system/
  [[ -f ${backup}/dantherm-webui-onewire.service ]] && install -o root -g root -m 0644 "${backup}/dantherm-webui-onewire.service" /etc/systemd/system/
  if [[ -d ${backup}/passivelink-onewire && -d /opt/dantherm-passivelink ]]; then
    cp -a "${backup}/passivelink-onewire/onewire_temperature_server.py" /opt/dantherm-passivelink/
    [[ -f ${backup}/passivelink-onewire/journal_logging.py ]] && cp -a "${backup}/passivelink-onewire/journal_logging.py" /opt/dantherm-passivelink/
  fi
  # The previous build reads controller-token.json; put it back if it is gone.
  if [[ -f ${backup}/state/controller-token.json && ! -f ${state_dir}/controller-token.json ]]; then
    cp -a "${backup}/state/controller-token.json" "${state_dir}/controller-token.json"
  fi
  if [[ -d ${backup}/state/runtime ]]; then
    for statefile in "${backup}/state/runtime"/*.json; do
      [[ -f ${statefile} ]] && cp -a "${statefile}" "${state_dir}/"
    done
  fi
  systemctl daemon-reload
  systemctl start dantherm-webui-gateway.service
  if [[ -f /etc/systemd/system/dantherm-webui-onewire.service ]] && systemctl is-enabled --quiet dantherm-webui-onewire.service 2>/dev/null; then
    systemctl restart dantherm-webui-onewire.service || true
  fi
  if [[ -f /etc/systemd/system/dantherm-passivelink-onewire.service ]] && systemctl is-active --quiet dantherm-passivelink-onewire.service 2>/dev/null; then
    systemctl restart dantherm-passivelink-onewire.service || true
  fi
  sleep 2
  if systemctl is-active --quiet dantherm-webui-gateway.service \
      && curl -fsS -o /dev/null --max-time 2 "http://127.0.0.1:${web_port}/api/auth/status"; then
    echo "Rollback health check: OK. Previous controller is online again." >&2
  else
    echo "CRITICAL: rollback completed on disk but gateway health check failed." >&2
    systemctl status dantherm-webui-gateway.service --no-pager -l >&2 || true
    journalctl -u dantherm-webui-gateway.service -n 80 --no-pager >&2 || true
  fi
  echo "Rollback backup kept at ${backup}." >&2
}
on_error(){
  local rc=$?
  trap - ERR
  if [[ ${rollback_ready:-0} -eq 1 ]]; then rollback "${rc}"; fi
  exit "${rc}"
}
trap on_error ERR
# The admin helper stops a hanging update with SIGTERM: roll back, never leave half an update.
on_term(){
  trap - ERR TERM
  echo "Update stopped (SIGTERM)." >&2
  if [[ ${rollback_ready:-0} -eq 1 ]]; then rollback 143; fi
  exit 143
}
trap on_term TERM

echo "[4/6] Installing validated files while current process remains running..."
install -d -o passivelink-webui -g passivelink-webui "${app}" "${app}/webui"
install -o passivelink-webui -g passivelink-webui -m 0755 "${source_dir}"/gateway/*.py "${app}/"
install -o passivelink-webui -g passivelink-webui -m 0644 "${source_dir}"/gateway/webui/* "${app}/webui/"
install -o passivelink-webui -g passivelink-webui -m 0644 "${source_dir}/VERSION" "${app}/VERSION"
printf '%s\n' "${HCH5_UPDATE_BUILD:-unknown}" > "${app}/BUILD"
chown passivelink-webui:passivelink-webui "${app}/BUILD"
chmod 0644 "${app}/BUILD"
install -d -m 0755 "${admin}"
install -o root -g root -m 0755 "${source_dir}/gateway/dantherm_pi_admin_api.py" "${admin}/dantherm_pi_admin_api.py"
install -o root -g root -m 0644 "${source_dir}/gateway/diagnostics_report.py" "${admin}/diagnostics_report.py"
install -o root -g root -m 0644 "${source_dir}/systemd/dantherm-webui-gateway.service" /etc/systemd/system/
install -o root -g root -m 0644 "${source_dir}/systemd/dantherm-webui-admin.service" /etc/systemd/system/
if [[ -f ${source_dir}/systemd/dantherm-webui-onewire.service && -f /etc/systemd/system/dantherm-webui-onewire.service ]]; then
  install -o root -g root -m 0644 "${source_dir}/systemd/dantherm-webui-onewire.service" /etc/systemd/system/
fi
if [[ -d /opt/dantherm-passivelink && -f /opt/dantherm-passivelink/onewire_temperature_server.py ]]; then
  ow_owner="root"
  id -u passivelink >/dev/null 2>&1 && ow_owner="passivelink"
  install -o "${ow_owner}" -g "${ow_owner}" -m 0755 "${source_dir}/gateway/onewire_temperature_server.py" /opt/dantherm-passivelink/onewire_temperature_server.py
  install -o "${ow_owner}" -g "${ow_owner}" -m 0644 "${source_dir}/gateway/journal_logging.py" /opt/dantherm-passivelink/journal_logging.py
  /usr/bin/python3 -m py_compile /opt/dantherm-passivelink/onewire_temperature_server.py /opt/dantherm-passivelink/journal_logging.py
fi

echo "[5/6] Validating installed files before restart..."
"${venv}/bin/python" -m py_compile "${app}"/*.py
PYTHONPATH="${app}" "${venv}/bin/python" - <<'PY'
import importlib
for module in ("webui_auth", "webui_permissions", "webui_mail", "dashboard_server", "controller_core", "controller_runtime", "controller_dashboard_server", "dantherm_controller_gateway"):
    importlib.import_module(module)
print("installed runtime imports: OK")
PY
[[ $(sha256sum "${config}" | awk '{print $1}') == "${config_before}" ]] || { echo "Persistent controller config changed during update." >&2; false; }
[[ $(sha256sum "${env_file}" | awk '{print $1}') == "${env_before}" ]] || { echo "Persistent environment changed during update." >&2; false; }
if [[ -n ${auth_before} ]]; then
  [[ -f ${auth_file} ]] || { echo "WebUI owner store disappeared during update." >&2; false; }
  [[ $(auth_fingerprint "${auth_file}") == "${auth_before}" ]] || { echo "WebUI owner store changed during update." >&2; false; }
fi

echo "[6/6] Restarting once and performing live health validation..."
# A one-off read key for this check: only its SHA-256 is written, it works
# from 127.0.0.1 only, expires after 15 minutes and is removed on exit.
check_key="dth_$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n')"
check_hash=$(printf '%s' "${check_key}" | sha256sum | awk '{print $1}')
python3 - "${update_check}" "${check_hash}" <<'PY'
import json, os, sys, time
path, digest = sys.argv[1], sys.argv[2]
tmp = path + ".tmp"
with open(tmp, "w") as handle:
    json.dump({"sha256": digest, "expires": time.time() + 900, "name": "Opdateringstjek"}, handle)
os.chmod(tmp, 0o644)
os.replace(tmp, path)
PY
systemctl daemon-reload
systemctl restart dantherm-webui-gateway.service

healthy_hits=0
stable_pid=""
for _ in $(seq 1 20); do
  sleep 1
  pid=$(systemctl show dantherm-webui-gateway.service -p MainPID --value 2>/dev/null || true)
  if systemctl is-active --quiet dantherm-webui-gateway.service \
      && [[ ${pid} =~ ^[1-9][0-9]*$ ]] \
      && curl -fsS -o /dev/null --max-time 2 "http://127.0.0.1:${web_port}/api/auth/status"; then
    if [[ -z ${stable_pid} || ${stable_pid} == "${pid}" ]]; then
      stable_pid=${pid}; healthy_hits=$((healthy_hits + 1))
    else
      stable_pid=${pid}; healthy_hits=1
    fi
    [[ ${healthy_hits} -ge 5 ]] && break
  else
    healthy_hits=0; stable_pid=""
  fi
done
[[ ${healthy_hits} -ge 5 ]] || { echo "Gateway did not stay healthy with one stable PID for five consecutive checks." >&2; false; }

expected_configured=0; [[ -n ${auth_before} ]] && expected_configured=1
curl -fsS --max-time 3 "http://127.0.0.1:${web_port}/api/auth/status" \
  | python3 -c 'import json,sys; expected=int(sys.argv[1]); data=json.load(sys.stdin); assert isinstance(data.get("configured"), bool); assert (not expected) or data["configured"] is True' "${expected_configured}"

# The first controller cycle may take a while after a restart (MQTT, bus
# arbitration): poll for up to 60 s before the update counts as failed.
controller_healthy=0
for _ in $(seq 1 30); do
  if curl -fsS --max-time 3 -H "Authorization: Bearer ${check_key}" \
      "http://127.0.0.1:${web_port}/api/controller/state" 2>/dev/null \
      | python3 -c 'import json,sys; data=json.load(sys.stdin); assert isinstance(data,dict); assert "active_master" in data; assert data.get("controller_health",{}).get("state") == "healthy"' 2>/dev/null; then
    controller_healthy=1
    break
  fi
  sleep 2
done
[[ ${controller_healthy} -eq 1 ]] || { echo "Controller loop did not become healthy within 60 seconds." >&2; false; }
# The keys survived the update, and Home Assistant still has a key that can
# control the unit if it had one before (moved key, or the old token in
# fallback mode).
curl -fsS --max-time 3 -H "Authorization: Bearer ${check_key}" \
  "http://127.0.0.1:${web_port}/api/controller/access-health" \
  | python3 -c 'import json,sys; need=int(sys.argv[1]); data=json.load(sys.stdin); assert data.get("store") in ("ok","legacy"), data; assert data.get("control_keys",0) >= need, data' "${expected_control_keys}"

python3 - "${raw_port}" <<'PY'
import socket, sys
port = int(sys.argv[1])
with socket.create_connection(("127.0.0.1", port), timeout=2):
    pass
print("raw TCP listener: OK")
PY

# Soak: the new build must keep running and keep a healthy control loop for a
# while before the rollback is given up (HCH5_UPDATE_SOAK_SECONDS, default 300).
soak_seconds=${HCH5_UPDATE_SOAK_SECONDS:-300}
[[ ${soak_seconds} =~ ^[0-9]+$ ]] || soak_seconds=300
echo "Soak: watching the new build for ${soak_seconds} s..."
soak_pid=$(systemctl show dantherm-webui-gateway.service -p MainPID --value 2>/dev/null || true)
soak_failures=0
soak_end=$((SECONDS + soak_seconds))
while (( SECONDS < soak_end )); do
  sleep 15
  pid=$(systemctl show dantherm-webui-gateway.service -p MainPID --value 2>/dev/null || true)
  [[ ${pid} == "${soak_pid}" ]] || { echo "Soak: the gateway restarted (PID ${soak_pid} -> ${pid})." >&2; false; }
  if curl -fsS --max-time 3 -H "Authorization: Bearer ${check_key}" \
      "http://127.0.0.1:${web_port}/api/controller/state" 2>/dev/null \
      | python3 -c 'import json,sys; data=json.load(sys.stdin); assert data.get("controller_health",{}).get("state") == "healthy"' 2>/dev/null; then
    soak_failures=0
  else
    soak_failures=$((soak_failures + 1))
    # A single slow answer is normal on a Pi 3B; three in a row are not.
    [[ ${soak_failures} -lt 3 ]] || { echo "Soak: the controller loop stopped being healthy." >&2; false; }
  fi
done
echo "Soak: OK"
rm -f -- "${update_check}"

[[ $(sha256sum "${config}" | awk '{print $1}') == "${config_before}" ]]
[[ $(sha256sum "${env_file}" | awk '{print $1}') == "${env_before}" ]]
if [[ -n ${auth_before} ]]; then
  [[ $(auth_fingerprint "${auth_file}") == "${auth_before}" ]]
fi

rollback_ready=0
trap - ERR TERM

# After the update is accepted; problems here never fail or roll back the update.
if [[ -f ${source_dir}/scripts/netboot/hch-nfs-watchdog-guard.sh && -f ${source_dir}/scripts/netboot/hch-root-is-nfs ]]; then
  bash "${source_dir}/scripts/netboot/hch-nfs-watchdog-guard.sh" "${source_dir}/scripts/netboot/hch-root-is-nfs" \
    || echo "NFS watchdog guard could not be applied; the update itself is fine." >&2
fi
# The Ugerapport's before/after comparison: which version each update backup
# replaced and when it was installed (read-only, newest backups first, bounded to 25 s).
if [[ -f ${source_dir}/gateway/update_history.py ]]; then
  timeout --kill-after=2s 25s nice -n 19 python3 -B "${source_dir}/gateway/update_history.py" --backfill /var/backups "${state_dir}" \
    && chown passivelink-webui:passivelink-webui "${state_dir}/update-history-backfill.json" \
    || echo "Update history could not be read from the backups; the update itself is fine." >&2
fi
# Housekeeping (never fails the update): drop obsolete .py files / stale
# __pycache__/*.pyc and WebUI bundles that neither the new build nor the
# previous one (still open in browser tabs) uses, and keep the newest 10 update
# backups plus those from the last 37 days (Ugerapport).
python3 - "${app}" "${source_dir}/gateway" <<'PY' \
  || echo "Obsolete Python files could not be pruned; the update itself is fine." >&2
import sys
from pathlib import Path
app_dir, src_dir = Path(sys.argv[1]), Path(sys.argv[2])
keep_py = {p.name for p in src_dir.glob("*.py") if p.is_file()}
keep_stem = {p.stem for p in src_dir.glob("*.py") if p.is_file()}
removed_py = 0
for path in app_dir.glob("*.py"):
    if path.is_file() and path.name not in keep_py:
        path.unlink()
        removed_py += 1
removed_pyc = 0
pycache = app_dir / "__pycache__"
if pycache.is_dir():
    for pyc in pycache.glob("*.pyc"):
        if not pyc.is_file():
            continue
        stem = pyc.name.split(".", 1)[0]
        if stem not in keep_stem:
            pyc.unlink()
            removed_pyc += 1
print(f"Obsolete Python files pruned: {removed_py} (.pyc: {removed_pyc})")
PY
if [[ -f /etc/systemd/system/dantherm-webui-onewire.service ]] && systemctl is-active --quiet dantherm-webui-onewire.service 2>/dev/null; then
  systemctl restart dantherm-webui-onewire.service || echo "OneWire helper restart failed; it picks up the new unit at the next start." >&2
fi
if [[ -f /etc/systemd/system/dantherm-passivelink-onewire.service ]] && systemctl is-active --quiet dantherm-passivelink-onewire.service 2>/dev/null; then
  systemctl restart dantherm-passivelink-onewire.service || echo "PassiveLink OneWire restart failed; it picks up the new code at the next start." >&2
fi
python3 - "${app}/webui" "${source_dir}/gateway/webui" "${backup}/app-code.tar.gz" <<'PY' \
  || echo "Old WebUI bundles could not be pruned; the update itself is fine." >&2
import re, sys, tarfile
from pathlib import Path
live, source, archive = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
pattern = re.compile(rb"v[23]-[A-Za-z0-9_-]+\.[A-Za-z0-9]+")
keep = {p.name for p in source.iterdir() if p.is_file()}
previous = {}
with tarfile.open(archive, "r:gz") as tar:
    for member in tar.getmembers():
        name = member.name.lstrip("./")
        if member.isfile() and name.startswith("webui/") and "/" not in name[6:]:
            if name[6:] == "index.html" or name[6:].startswith("v3-"):
                handle = tar.extractfile(member)
                previous[name[6:]] = handle.read() if handle else b""
todo = ["index.html"]
while todo:
    name = todo.pop()
    for found in pattern.findall(previous.get(name, b"")):
        found = found.decode()
        if found not in keep:
            keep.add(found)
            todo.append(found)
removed = 0
for path in list(live.glob("v2-*")) + list(live.glob("v3-*")) + [live / "classic.html"]:
    if path.is_file() and path.name not in keep:
        path.unlink()
        removed += 1
print(f"WebUI bundles pruned: {removed}")
PY
python3 - /var/backups "${backup}" <<'PY' \
  || echo "Old update backups could not be pruned; the update itself is fine." >&2
import shutil, sys, time
from pathlib import Path
root, current = Path(sys.argv[1]), Path(sys.argv[2])
backups = sorted((p for p in root.glob("hch5-control-update-*") if p.is_dir()), key=lambda p: p.name, reverse=True)
cutoff = time.time() - 37 * 86400
removed = 0
for index, path in enumerate(backups):
    if index < 10 or path == current or path.stat().st_mtime >= cutoff:
        continue
    shutil.rmtree(path, ignore_errors=True)
    removed += 1
print(f"Old update backups removed: {removed}")
PY
# The admin helper only restarts itself after an update it ran. After a manual
# update.sh it would keep running the old helper code (and its last update
# status) until the next reboot, so restart it here.
if [[ ${HCH5_UPDATE_FROM_ADMIN:-0} != 1 ]] && systemctl is-active --quiet dantherm-webui-admin.service; then
  systemctl restart dantherm-webui-admin.service || echo "Admin helper restart failed; it picks up the new code at the next start." >&2
fi
echo "HCH5 Control updated to $(cat "${source_dir}/VERSION")."
echo "Preflight: OK · imports/config/assets/auth/device"
echo "Live health: OK · stable process/WebUI/auth/controller API/API keys/raw TCP"
echo "Persistent config and owner login: preserved"
echo "Backup: ${backup}"
