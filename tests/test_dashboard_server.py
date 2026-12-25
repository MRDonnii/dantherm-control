import http.cookiejar, importlib.util, json, re, tempfile, time, unittest, urllib.error, urllib.request
from pathlib import Path
ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("dashboard_server", ROOT / "gateway/dashboard_server.py")
MODULE = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(MODULE)
class DashboardTests(unittest.TestCase):
    def test_webui_fonts_are_served_with_a_font_type(self):
        # The Fleetdeck design ships Inter as hashed .woff2 files next to the bundle.
        self.assertEqual(MODULE.ASSET_TYPES[".woff2"], "font/woff2")
    def test_boot_mode_supports_netboot_and_sd_card(self):
        self.assertEqual(MODULE.classify_boot_mode("root=/dev/nfs nfsroot=10.0.0.10:/netboot"), "Netboot (NFS)")
        self.assertEqual(MODULE.classify_boot_mode("root=/dev/mmcblk0p2 rootwait"), "SD-kort")
        self.assertEqual(MODULE.classify_boot_mode("root=PARTUUID=abcd-02 rootwait"), "Lokal disk/SD")

    def test_gateway_availability_is_not_overwritten_by_onewire(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = MODULE.DashboardHttpServer("127.0.0.1", 0, {"bus_traffic": True, "bus_last_frame_age": 0.4}, "Test", None, web_root=ROOT / "gateway/webui", history_path=Path(tmp) / "history.sqlite3")
            self.assertTrue(server.snapshot()["available"])
    def test_recovery_uses_extract_exhaust_side(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {"bus_traffic": True, "bus_last_frame_age": 0.2, "outdoor_temp": 12.0, "extract_temp": 19.2, "exhaust_temp": 12.6, "heat_recovery_efficiency": 151}
            server = MODULE.DashboardHttpServer("127.0.0.1", 0, state, "Test", None, web_root=ROOT / "gateway/webui", history_path=Path(tmp) / "history.sqlite3")
            snapshot = server.snapshot()
            self.assertAlmostEqual(snapshot["heat_recovery_efficiency"], 91.7, places=1)
            self.assertEqual(snapshot["heat_recovery_efficiency_raw"], 151)
    def test_recovery_remains_available_at_small_valid_temperature_span(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {"bus_traffic": True, "bus_last_frame_age": 0.2, "outdoor_temp": 21.1, "extract_temp": 22.1, "exhaust_temp": 21.3}
            server = MODULE.DashboardHttpServer("127.0.0.1", 0, state, "Test", None, web_root=ROOT / "gateway/webui", history_path=Path(tmp) / "history.sqlite3")
            self.assertAlmostEqual(server.snapshot()["heat_recovery_efficiency"], 80.0, places=1)
    def test_history_rejects_invalid_recovery_and_applies_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MODULE.HistoryStore(Path(tmp) / "history.sqlite3", retention_days=1, sample_seconds=10); now = time.time()
            store.record({"co2": 800, "heat_recovery_efficiency": 151}, now=now - 90000); store.last_sample = 0
            store.record({"co2": 850, "heat_recovery_efficiency": 82}, now=now); rows = store.query("24h")
            self.assertEqual(len(rows), 1); self.assertEqual(rows[0]["co2"], 850); self.assertEqual(rows[0]["heat_recovery_efficiency"], 82)
    def test_history_migrates_existing_database_for_system_metrics(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute(
                    "CREATE TABLE samples (ts INTEGER PRIMARY KEY, co2 REAL, supply_temp REAL, "
                    "heating_coil_after_temperature REAL, hrc2_t5_temperature REAL)"
                )
                db.execute(
                    "INSERT INTO samples VALUES (?, ?, ?, ?, ?)",
                    (int(time.time()) - 20, 700, 21.5, 23.2, 22.4),
                )
            store = MODULE.HistoryStore(path, sample_seconds=10)
            self.assertTrue(store.available)
            store.record({
                "system_cpu_usage_percent": 25,
                "pi_cpu_temperature": 43,
                "system_memory_used_percent": 40,
                "heating_coil_after_temperature": 22.5,
                "heating_coil_after_temperature_sample_monotonic": time.monotonic(),
                "heating_coil_frost_temperature": 6.8,
                "heating_coil_frost_temperature_sample_monotonic": time.monotonic(),
            }, now=time.time())
            rows = store.query("1h")
            self.assertEqual(rows[0]["co2"], 700)
            self.assertIsNone(rows[0]["supply_temp"])
            self.assertIsNone(rows[0]["heating_coil_after_temperature"])
            self.assertIsNone(rows[0]["hrc2_t5_temperature"])
            self.assertEqual(rows[-1]["system_cpu_usage_percent"], 25)
            self.assertEqual(rows[-1]["pi_cpu_temperature"], 43)
            self.assertEqual(rows[-1]["heating_coil_after_temperature"], 22.5)
            self.assertEqual(rows[-1]["heating_coil_frost_temperature"], 6.8)

    def test_stale_t2_t2ah_and_t5_are_hidden_from_state_and_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            stale = time.monotonic() - 46
            fresh = time.monotonic()
            state = {
                "supply_temp": 21.5,
                "supply_temperature": 21.5,
                "supply_temperature_sample_monotonic": stale,
                "heating_coil_after_temperature": 23.2,
                "heating_coil_after_temperature_sample_monotonic": fresh,
                "hrc2_t5_temperature": 23.2,
                "hrc2_t5_temperature_sample_monotonic": stale,
            }
            server = MODULE.DashboardHttpServer(
                "127.0.0.1", 0, state, "Test", None,
                history_path=Path(tmp) / "history.sqlite3",
            )

            snapshot = server.snapshot()
            row = server.history.query("1h")[-1]

            self.assertIsNone(snapshot["supply_temp"])
            self.assertEqual(snapshot["heating_coil_after_temperature"], 23.2)
            self.assertIsNone(snapshot["hrc2_t5_temperature"])
            self.assertIsNone(row["supply_temp"])
            self.assertEqual(row["heating_coil_after_temperature"], 23.2)
            self.assertIsNone(row["hrc2_t5_temperature"])

    def test_never_sampled_t2_t2ah_and_t5_are_not_exposed_or_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {
                "supply_temp": 21.5,
                "supply_temperature": 21.5,
                "heating_coil_after_temperature": 23.2,
                "hrc2_t5_temperature": 23.2,
            }
            server = MODULE.DashboardHttpServer(
                "127.0.0.1", 0, state, "Test", None,
                history_path=Path(tmp) / "history.sqlite3",
            )

            snapshot = server.snapshot()
            row = server.history.query("1h")[-1]

            for field in (
                "supply_temp",
                "supply_temperature",
                "heating_coil_after_temperature",
                "hrc2_t5_temperature",
            ):
                self.assertIsNone(snapshot[field])
            for field in (
                "supply_temp",
                "heating_coil_after_temperature",
                "hrc2_t5_temperature",
            ):
                self.assertIsNone(row[field])

    def test_history_range_with_two_partial_edge_buckets_is_bounded(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            store = MODULE.HistoryStore(Path(tmp) / "history.sqlite3")
            end = 9_000_061
            rows = [(end - 86400 + i * 120, 800) for i in range(721)]
            with store._connect() as db:
                db.executemany("INSERT INTO samples (ts, co2) VALUES (?, ?)", rows)
            with patch.object(MODULE.time, "time", return_value=end):
                result = store.query("24h")
            self.assertEqual(len(result), 720)
            self.assertEqual(result[-1]["ts"], end)

    def test_system_snapshot_has_resource_fields_and_onewire_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = MODULE.DashboardHttpServer("127.0.0.1", 0, {}, "Test", None, history_path=Path(tmp) / "history.sqlite3")
            # CI and development hosts need not run the Pi's systemd services.
            run = server._run
            def command(*args, **kwargs):
                if args[:2] == ("/usr/bin/systemctl", "show") and "onewire" in args[2]:
                    return "ActiveState=active\nSubState=running"
                return run(*args, **kwargs)
            server._run = command
            snapshot = server._system_snapshot()
            for key in ("system_memory_used_percent", "system_uptime_seconds", "system_load_1m", "system_cpu_temperature", "system_root_free_gb"):
                self.assertIn(key, snapshot)
            self.assertEqual(snapshot["service_onewire_activestate"], "active")
    def test_server_serves_assets_and_has_no_write_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = MODULE.DashboardHttpServer("127.0.0.1", 0, {"bus_traffic": True, "bus_last_frame_age": 0.2}, "Test", None, web_root=ROOT / "gateway/webui", history_path=Path(tmp) / "history.sqlite3"); server.start(); port = server.server.server_address[1]
            try:
                server.auth.path=Path(tmp)/"auth.json"; server.auth.save("admin","long-test-password",False)
                index = urllib.request.urlopen(f"http://127.0.0.1:{port}/").read()
                self.assertIn(b"Dantherm Control", index)
                self.assertIn(b"/assets/v3-", index)
                self.assertIn(b"/assets/favicon.svg", index)
                icon = urllib.request.urlopen(f"http://127.0.0.1:{port}/assets/favicon.svg")
                self.assertEqual(icon.headers.get_content_type(), "image/svg+xml")
                self.assertIn(b"<svg", icon.read())
                touch = urllib.request.urlopen(f"http://127.0.0.1:{port}/assets/apple-touch-icon.png")
                self.assertEqual(touch.headers.get_content_type(), "image/png")
                self.assertIn(b":root", urllib.request.urlopen(f"http://127.0.0.1:{port}/assets/dashboard.css").read())
                self.assertTrue(json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/state.json"))["available"])
                # Login off still needs the per-start CSRF token (fase 2, runtime-4).
                request = urllib.request.Request(f"http://127.0.0.1:{port}/api/control", data=b"{}", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as error: urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 403)
                request = urllib.request.Request(f"http://127.0.0.1:{port}/api/control", data=b"{}", method="POST",
                                                 headers={"X-CSRF-Token": server.auth.open_csrf})
                with self.assertRaises(urllib.error.HTTPError) as error: urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 405)
            finally: server.stop()
    def test_basic_auth_protects_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = MODULE.DashboardHttpServer("127.0.0.1", 0, {}, "Test", None, web_root=ROOT / "gateway/webui", history_path=Path(tmp) / "history.sqlite3")
            server.auth.path=Path(tmp)/"auth.json"; server.auth.save("admin","long-test-password",True); server.start(); port = server.server.server_address[1]
            try:
                self.assertTrue(urllib.request.urlopen(f"http://127.0.0.1:{port}/").geturl().endswith("/login"))
                self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{port}/assets/brand-mark.svg").headers.get_content_type(), "image/svg+xml")
                self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{port}/assets/icon-192.png").headers.get_content_type(), "image/png")
                self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{port}/assets/icon-512.png").headers.get_content_type(), "image/png")
                self.assertEqual(json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/manifest.webmanifest"))["name"], "Dantherm Control")
                opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                request=urllib.request.Request(f"http://127.0.0.1:{port}/api/auth/login",data=json.dumps({"username":"admin","password":"long-test-password"}).encode(),headers={"Content-Type":"application/json"},method="POST")
                self.assertEqual(opener.open(request).status,200); self.assertIn(b"Dantherm Control",opener.open(f"http://127.0.0.1:{port}/").read())
            finally: server.stop()
    def test_webui_v2_airflow_and_navigation_contract(self):
        overview = (ROOT / "frontend-v2/src/pages/OverviewPage.tsx").read_text()
        diagram = (ROOT / "frontend-v2/src/components/Hch5UnitDiagram.tsx").read_text()
        shell = (ROOT / "frontend-v2/src/components/AppShell.tsx").read_text()
        app = (ROOT / "frontend-v2/src/App.tsx").read_text()
        main = (ROOT / "frontend-v2/src/main.tsx").read_text()
        self.assertIn("Luftstrømme og temperaturer", overview)
        self.assertIn("Filter · udeluft", diagram)
        self.assertIn("Filter · udsugning", diagram)
        # Oriented like the real HCH5: outdoor air enters on the right.
        filter_x = {
            label: int(x) for x, label in re.findall(r'<Filter x=\{(\d+)\}[^>]*? label="(Filter · \w+)"', diagram)
        }
        self.assertGreater(filter_x["Filter · udeluft"], filter_x["Filter · udsugning"])
        self.assertIn("Ekstern eftervarme · HAC1", diagram)
        self.assertIn("Bypass-spjæld", diagram)
        self.assertIn("afterheat_setpoint", overview)
        self.assertNotIn("afterheat_valve", overview)
        self.assertNotIn('first(unit, "heating_coil_after_temperature", "supply_temp")', overview)
        self.assertNotIn('first(unit, "hrc2_t5_temperature", "room_temp", "extract_temp")', overview)
        thermostat = (ROOT / "frontend-v2/src/components/AfterheatThermostat.tsx").read_text()
        self.assertIn("<AfterheatThermostat", overview)
        self.assertIn("<small>I HAC1</small>", thermostat)
        self.assertIn('heating ? "Varmer"', thermostat)
        # Technician pages carry the permission that shows them in the menu.
        self.assertIn('["/technique", "Teknik", "gauge", "diagnostics", "Teknik og drift"]', shell)
        self.assertIn('["/updates", "Opdateringer", "refresh", "system", "System og adgang"]', shell)
        self.assertIn('["/rooms", "Rum", "door", "configure", "Opsætning"]', shell)
        self.assertIn('guarded("/rooms", <RoomsPage/>)', app)
        self.assertIn('availableUpdate && session.can("system") && <NavLink className="topbar-update-tab" to="/updates"', shell)
        self.assertIn('guarded("/technique"', app)
        self.assertIn('guarded("/updates"', app)
        self.assertIn("<UpdatesPage />", app)
        self.assertIn("HashRouter", main)
        self.assertNotIn("<iframe", app.lower())
        self.assertNotIn("window.location.assign(\"/controller\")", shell)
    def test_read_only_system_snapshot_has_no_control_surface(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = MODULE.DashboardHttpServer("127.0.0.1", 0, {}, "Test", None, web_root=ROOT / "gateway/webui", history_path=Path(tmp) / "history.sqlite3")
            snapshot = server.snapshot()
            self.assertIn("system_hostname", snapshot)
            self.assertIn("network_stack", snapshot)
            self.assertFalse(any(key.startswith(("password", "secret", "token")) for key in snapshot))
if __name__ == "__main__": unittest.main()
