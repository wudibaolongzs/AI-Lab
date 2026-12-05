import json
import os
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

import app
import hint_guard


class WebEnhancementTests(unittest.TestCase):
    def setUp(self):
        hint_guard.reset()
        self.server = app.create_server(0)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _connect(self):
        return HTTPConnection("127.0.0.1", self.port, timeout=5)

    def test_hint_sse_streams_progress_and_final_result(self):
        body = json.dumps({
            "exercise_id": "average",
            "code": "def average(nums):\n    return sum(nums) / (len(nums) - 1)\n",
            "level": 1,
        }).encode("utf-8")
        conn = self._connect()
        try:
            with patch.dict(os.environ, {"AGENTARTS_WORKFLOW_URL": "", "AGENTARTS_API_KEY": ""}, clear=False):
                conn.request("POST", "/api/hint", body=body, headers={
                    "Host": f"127.0.0.1:{self.port}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream, application/json",
                })
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))
                raw = resp.read().decode("utf-8")
        finally:
            conn.close()

        events = []
        for block in raw.strip().split("\n\n"):
            event_name = ""
            data_str = ""
            for line in block.splitlines():
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_str = line[5:].strip()
            if event_name and data_str:
                events.append((event_name, json.loads(data_str)))

        progress_steps = [payload["step"] for name, payload in events if name == "progress"]
        self.assertIn("extract", progress_steps)
        self.assertIn("validate", progress_steps)
        results = [payload for name, payload in events if name == "result"]
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result["source"], "local")
        self.assertEqual(result["case_id"], "C01")
        self.assertIn("elapsed_ms", result)
        self.assertIsInstance(result["elapsed_ms"], int)
        self.assertTrue(result["hint"])

    def test_system_status_exposes_metrics_without_leaking_secrets(self):
        secret_key = "sk-super-secret-agentarts-key-12345"
        secret_url = "https://gateway.example.com/runtimes/secret-id/invocations"
        conn = self._connect()
        try:
            with patch.dict(os.environ, {
                "AI_PROVIDER": "agentarts",
                "AGENTARTS_WORKFLOW_URL": secret_url,
                "AGENTARTS_API_KEY": secret_key,
                "AI_HINT_PROTECTION": "1",
            }, clear=False):
                conn.request("GET", "/api/system/status", headers={"Host": f"127.0.0.1:{self.port}"})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                raw = resp.read().decode("utf-8")
        finally:
            conn.close()

        self.assertNotIn(secret_key, raw)
        self.assertNotIn(secret_url, raw)
        data = json.loads(raw)
        self.assertEqual(data["ai"]["provider"], "agentarts")
        self.assertTrue(data["ai"]["configured"])
        self.assertTrue(data["ai"]["protection_enabled"])
        self.assertIn("guard", data["ai"])
        self.assertEqual(data["ai"]["guard"]["cache_capacity"], 256)
        self.assertGreaterEqual(data["catalog"]["local"], 28)
        self.assertIsInstance(data["recent_traces"], list)

    def test_hint_guard_stats_reports_cache_and_circuit(self):
        guard = hint_guard.HintGuard(clock=lambda: 100.0)
        status, _ = guard.begin("k1")
        self.assertEqual(status, "allowed")
        guard.finish("k1", {"hint": "ok", "case_id": "C01", "source": "agentarts"})
        stats = guard.stats()
        self.assertEqual(stats["cache_size"], 1)
        self.assertEqual(stats["active_requests"], 0)
        self.assertEqual(stats["recent_calls_60s"], 1)
        self.assertFalse(stats["circuit_open"])

    def test_default_and_all_scope_cover_all_28_local_exercises_only(self):
        import agentarts
        from exercise import EXERCISES, check_submission

        expected_local = {k for k, v in EXERCISES.items() if v.get("engine") != "luogu_remote"}
        self.assertEqual(len(expected_local), 28)

        for raw_scope in ("", "all", "*"):
            with patch.dict(os.environ, {"AGENTARTS_EXERCISES": raw_scope}, clear=False):
                cloud = agentarts._cloud_exercises()
                self.assertEqual(cloud, expected_local)

        # Verify a non-legacy local exercise (e.g. double_sum and a bounded_v1 exercise) invokes cloud
        for ex_id in ("double_sum", "ex_leap_year"):
            result = check_submission(EXERCISES[ex_id]["starter_code"], ex_id)
            self.assertEqual(result["status"], "failed")
            failed_id = next(c["id"] for c in result["cases"] if c["status"] != "passed")
            fake_payload = ({"hint": "请检查边界条件与返回结果。", "case_id": failed_id}, "exec-28-test")
            with patch.dict(os.environ, {
                "AI_PROVIDER": "agentarts",
                "AGENTARTS_WORKFLOW_URL": "https://example.test/invocations",
                "AGENTARTS_API_KEY": "synthetic-key",
                "AGENTARTS_EXERCISES": "all",
                "AI_HINT_PROTECTION": "0",
            }, clear=False), patch("agentarts._invoke", return_value=fake_payload) as mock_invoke:
                reply = agentarts.get_hint(ex_id, result, 1)
            self.assertEqual(reply["source"], "agentarts")
            self.assertEqual(reply["case_id"], failed_id)
            self.assertEqual(mock_invoke.call_args.args[6], ex_id)

        # Remote Luogu exercise IDs must not be accepted into AGENTARTS_EXERCISES
        remote_id = next(k for k, v in EXERCISES.items() if v.get("engine") == "luogu_remote")
        with patch.dict(os.environ, {"AGENTARTS_EXERCISES": remote_id}, clear=False):
            self.assertIsNone(agentarts._cloud_exercises())


if __name__ == "__main__":
    unittest.main()
