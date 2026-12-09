import importlib.util
import pathlib
import sys
import threading
import unittest
from datetime import datetime as RealDateTime
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "fyers_fno_screener"
sys.path.insert(0, str(APP_DIR))

# Prevent the module-level daemon scanner and helper workers from starting
# during import in this isolated test process.
_original_thread_start = threading.Thread.start
threading.Thread.start = lambda self: None
try:
    import app as scanner
finally:
    threading.Thread.start = _original_thread_start


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def get_json(self, silent=False):
        return self.payload


class StopLoop(Exception):
    pass


class FakeDateTime:
    current = RealDateTime(2026, 12, 9, 10, 0, tzinfo=scanner.IST)

    @classmethod
    def now(cls, tz=None):
        return cls.current


class BackgroundScannerTests(unittest.TestCase):
    def setUp(self):
        scanner.latest_scan_payload = None
        scanner.TOKEN = ""
        scanner.background_scan_started = False

    def test_health_endpoint_is_public(self):
        client = scanner.app.test_client()
        response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])

    def test_scan_endpoint_requires_private_login(self):
        client = scanner.app.test_client()
        response = client.get("/api/scan")
        self.assertEqual(response.status_code, 401)

    def test_scan_endpoint_serves_cached_payload_after_login(self):
        payload = {"rows": [{"symbol": "TEST"}], "coverage": 1}
        scanner.latest_scan_payload = payload
        client = scanner.app.test_client()
        with client.session_transaction() as session:
            session["private_ok"] = True
        response = client.get("/api/scan")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), payload)

    def test_background_loop_scans_and_caches_payload(self):
        scanner.TOKEN = "test-token"
        payload = {"rows": [], "coverage": 3, "universe": 3, "matched": 0, "top_gainers": []}
        scanner.datetime = FakeDateTime

        def stop_after_sleep(seconds):
            self.assertEqual(seconds, 60)
            raise StopLoop()

        with patch.object(scanner, "_perform_scan_response", return_value=FakeResponse(payload)) as scan, \
             patch.object(scanner.time, "monotonic", side_effect=[100.0, 100.0]), \
             patch.object(scanner.time, "sleep", side_effect=stop_after_sleep):
            with self.assertRaises(StopLoop):
                scanner.background_scan_loop()
        scan.assert_called_once()
        self.assertEqual(scanner.latest_scan_payload, payload)

    def test_background_loop_waits_without_broker_token(self):
        scanner.TOKEN = ""
        scanner.datetime = FakeDateTime

        def stop_after_sleep(seconds):
            self.assertEqual(seconds, 30)
            raise StopLoop()

        with patch.object(scanner.time, "sleep", side_effect=stop_after_sleep):
            with self.assertRaises(StopLoop):
                scanner.background_scan_loop()

    def test_start_background_scanner_is_idempotent(self):
        class FakeThread:
            starts = 0

            def __init__(self, **kwargs):
                pass

            def start(self):
                FakeThread.starts += 1

        scanner.background_scan_started = False
        with patch.object(scanner.threading, "Thread", FakeThread):
            scanner.start_background_scanner()
            scanner.start_background_scanner()
        self.assertEqual(FakeThread.starts, 1)

    def test_background_loop_does_not_scan_on_weekends(self):
        scanner.TOKEN = "test-token"
        scanner.datetime = type("WeekendDateTime", (), {
            "now": classmethod(lambda cls, tz=None: RealDateTime(2026, 12, 12, 10, 0, tzinfo=scanner.IST))
        })

        def stop_after_sleep(seconds):
            self.assertEqual(seconds, 15)
            raise StopLoop()

        with patch.object(scanner, "_perform_scan_response") as scan, \
             patch.object(scanner.time, "sleep", side_effect=stop_after_sleep):
            with self.assertRaises(StopLoop):
                scanner.background_scan_loop()
        scan.assert_not_called()

    def test_background_loop_does_not_scan_after_market_close(self):
        scanner.TOKEN = "test-token"
        scanner.datetime = type("AfterCloseDateTime", (), {
            "now": classmethod(lambda cls, tz=None: RealDateTime(2026, 12, 9, 15, 0, tzinfo=scanner.IST))
        })

        def stop_after_sleep(seconds):
            self.assertEqual(seconds, 15)
            raise StopLoop()

        with patch.object(scanner, "_perform_scan_response") as scan, \
             patch.object(scanner.time, "sleep", side_effect=stop_after_sleep):
            with self.assertRaises(StopLoop):
                scanner.background_scan_loop()
        scan.assert_not_called()

    def test_gunicorn_post_worker_init_starts_scanner(self):
        import importlib.util
        config_path = APP_DIR / "gunicorn.conf.py"
        spec = importlib.util.spec_from_file_location("oldpal_gunicorn_config", config_path)
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        with patch.object(scanner, "start_background_scanner") as start:
            config.post_worker_init(object())
        start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
