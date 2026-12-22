"""Regression tests for fail-closed confirmation, risk downgrade prevention,
CLI confirmation handling, and log/state redaction.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.audit import AuditLogger  # noqa: E402
from core.protocol import E_PERMISSION_DENIED, ok  # noqa: E402
from core.redact import REDACTED  # noqa: E402
from core.runner import TaskRunner  # noqa: E402
from core.security import RiskLevel, classify  # noqa: E402
from core.state import StateStore, StepRecord, TaskRecord  # noqa: E402
from providers.base import CapabilityInfo  # noqa: E402


class StubProvider:
    name = "stub"
    domain = "browser"

    def __init__(self):
        self.calls = []

    def detect(self):
        return CapabilityInfo(self.name, self.domain, True, "stub",
                              ["open", "click", "fill", "delete", "pay"])

    def refresh_state(self):
        return None

    def dispatch(self, action, params):
        self.calls.append((action, dict(params)))
        return ok(self.name, action, {"ok": True}, params)


class StubRouter:
    def __init__(self, provider):
        self.providers = {provider.name: provider}

    def route(self, domain, use_com=False):
        return SimpleNamespace(provider="stub", reason="stub",
                               ladder=["stub"], domain=domain)


def _runner(tmpdir, confirm_callback=None):
    provider = StubProvider()
    runner = TaskRunner(
        StubRouter(provider),
        state_dir=os.path.join(tmpdir, "state"),
        audit_dir=os.path.join(tmpdir, "audit"),
        confirm_callback=confirm_callback,
    )
    return runner, provider


class ClassifyDowngradeTests(unittest.TestCase):
    def test_override_cannot_lower_destructive_action(self):
        decision = classify("delete", "READ")
        self.assertEqual(decision.level, RiskLevel.DESTRUCTIVE)
        self.assertTrue(decision.requires_confirmation)

    def test_override_cannot_lower_write_action(self):
        decision = classify("fill", "READ")
        self.assertEqual(decision.level, RiskLevel.WRITE)

    def test_override_can_raise_click_to_destructive(self):
        decision = classify("click", "DESTRUCTIVE")
        self.assertEqual(decision.level, RiskLevel.DESTRUCTIVE)

    def test_unknown_override_is_ignored(self):
        decision = classify("delete", "NOT_A_LEVEL")
        self.assertEqual(decision.level, RiskLevel.DESTRUCTIVE)


class FailClosedRunnerTests(unittest.TestCase):
    def test_destructive_without_callback_is_denied_and_not_dispatched(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, provider = _runner(tmp, confirm_callback=None)
            result = runner.run({
                "task_id": "no-callback",
                "domain": "browser",
                "steps": [{"step_id": "s1", "action": "delete",
                           "params": {"path": "secret.txt"}}],
            })
            self.assertEqual(result["task"]["status"], "FAILED")
            err = result["steps"][0]["error"]
            self.assertEqual(err["type"], E_PERMISSION_DENIED)
            self.assertEqual(provider.calls, [])

    def test_destructive_refused_callback_is_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, provider = _runner(tmp, confirm_callback=lambda *a: False)
            result = runner.run({
                "task_id": "refused",
                "domain": "browser",
                "steps": [{"step_id": "s1", "action": "pay",
                           "params": {"amount": 10}}],
            })
            self.assertEqual(result["steps"][0]["error"]["type"], E_PERMISSION_DENIED)
            self.assertEqual(provider.calls, [])

    def test_destructive_callback_exception_fails_closed(self):
        def boom(*_args):
            raise RuntimeError("ui crashed")

        with tempfile.TemporaryDirectory() as tmp:
            runner, provider = _runner(tmp, confirm_callback=boom)
            result = runner.run({
                "task_id": "boom",
                "domain": "browser",
                "steps": [{"step_id": "s1", "action": "kill_process",
                           "params": {"pid": 1}}],
            })
            self.assertEqual(result["steps"][0]["error"]["type"], E_PERMISSION_DENIED)
            self.assertEqual(provider.calls, [])

    def test_destructive_granted_callback_executes(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, provider = _runner(tmp, confirm_callback=lambda *a: True)
            result = runner.run({
                "task_id": "granted",
                "domain": "browser",
                "steps": [{"step_id": "s1", "action": "delete",
                           "params": {"path": "tmp.txt"}}],
            })
            self.assertEqual(result["task"]["status"], "SUCCESS")
            self.assertEqual(provider.calls[0][0], "delete")

    def test_risk_downgrade_cannot_bypass_destructive_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, provider = _runner(tmp, confirm_callback=None)
            result = runner.run({
                "task_id": "downgrade",
                "domain": "browser",
                "steps": [{"step_id": "s1", "action": "delete",
                           "risk": "READ",
                           "params": {"path": "x"}}],
            })
            self.assertEqual(result["steps"][0]["error"]["type"], E_PERMISSION_DENIED)
            self.assertEqual(provider.calls, [])

    def test_write_without_callback_still_executes(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, provider = _runner(tmp, confirm_callback=None)
            result = runner.run({
                "task_id": "write-ok",
                "domain": "browser",
                "steps": [{"step_id": "s1", "action": "fill",
                           "params": {"selector": "#q", "value": "hello"}}],
            })
            self.assertEqual(result["task"]["status"], "SUCCESS")
            self.assertEqual(provider.calls[0][0], "fill")


class PersistenceRedactionTests(unittest.TestCase):
    def test_audit_log_redacts_secrets_and_raw_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            logger = AuditLogger(tmp)
            rec = logger.log(
                task_id="t1", step_id="s1", provider="stub", action="fill",
                target={"selector": "#password", "value": "s3cret",
                        "password": "hunter2",
                        "url": "https://example.test/login?token=abcd"},
                success=True, duration_ms=3,
            )
            self.assertEqual(rec["target"]["selector"], "#password")
            self.assertEqual(rec["target"]["value"], REDACTED)
            self.assertEqual(rec["target"]["password"], REDACTED)
            self.assertIn("token=", rec["target"]["url"])
            self.assertNotIn("abcd", rec["target"]["url"])
            with open(logger._file(), encoding="utf-8") as fh:
                dumped = fh.read()
            self.assertNotIn("s3cret", dumped)
            self.assertNotIn("hunter2", dumped)
            self.assertIn("#password", dumped)

    def test_state_file_redacts_step_params_before_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(tmp)
            task = TaskRecord(task_id="state-1", session_id="sess", domain="browser")
            task.steps.append(StepRecord(
                "s1", "stub", "fill",
                target={"selector": "#user", "value": "raw-secret-value",
                        "api_key": "xyz"},
            ))
            store.save(task)
            path = store._path("state-1")
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
            data = json.loads(raw)
            self.assertEqual(data["steps"][0]["target"]["selector"], "#user")
            self.assertEqual(data["steps"][0]["target"]["value"], REDACTED)
            self.assertEqual(data["steps"][0]["target"]["api_key"], REDACTED)
            self.assertNotIn("raw-secret-value", raw)
            self.assertNotIn("xyz", raw)
            # in-memory record stays intact for the running task
            self.assertEqual(task.steps[0].target["value"], "raw-secret-value")

    def test_runner_persists_redacted_fill_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _ = _runner(tmp, confirm_callback=None)
            runner.run({
                "task_id": "persist-fill",
                "domain": "browser",
                "steps": [{"step_id": "s1", "action": "fill",
                           "params": {"selector": "#q",
                                      "value": "do-not-write-me"}}],
            })
            with open(os.path.join(tmp, "state", "persist-fill.json"),
                      encoding="utf-8") as fh:
                state_raw = fh.read()
            self.assertNotIn("do-not-write-me", state_raw)
            audit_dir = os.path.join(tmp, "audit")
            audit_files = os.listdir(audit_dir)
            self.assertTrue(audit_files)
            with open(os.path.join(audit_dir, audit_files[0]),
                      encoding="utf-8") as fh:
                audit_raw = fh.read()
            self.assertNotIn("do-not-write-me", audit_raw)
            self.assertIn("#q", audit_raw)


class CliConfirmationTests(unittest.TestCase):
    def test_cli_build_wires_confirm_callback(self):
        from cli import main as cli_main

        args = SimpleNamespace(webmcp=False, visual=False, headed=False,
                               profile=None, cdp=None)
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                _, _, runner = cli_main._build(args)
            finally:
                os.chdir(old)
        self.assertIs(runner.confirm_callback, cli_main.cli_confirm_callback)

    def test_noninteractive_destructive_confirmation_fails_closed(self):
        from cli import main as cli_main
        from core.security import classify as classify_risk

        risk = classify_risk("delete")
        with mock.patch.object(cli_main, "_is_interactive", return_value=False):
            with mock.patch("sys.stderr", new=io.StringIO()):
                granted = cli_main.cli_confirm_callback("task", "s1", risk)
        self.assertFalse(granted)

    def test_interactive_destructive_requires_explicit_yes(self):
        from cli import main as cli_main
        from core.security import classify as classify_risk

        risk = classify_risk("pay")
        with mock.patch.object(cli_main, "_is_interactive", return_value=True):
            with mock.patch("sys.stderr", new=io.StringIO()):
                with mock.patch("sys.stdin", new=io.StringIO("n\n")):
                    self.assertFalse(cli_main.cli_confirm_callback("t", "s", risk))
                with mock.patch("sys.stdin", new=io.StringIO("yes\n")):
                    self.assertTrue(cli_main.cli_confirm_callback("t", "s", risk))

    def test_cli_write_does_not_require_prompt(self):
        from cli import main as cli_main
        from core.security import classify as classify_risk

        risk = classify_risk("fill")
        with mock.patch.object(cli_main, "_is_interactive", return_value=False):
            self.assertTrue(cli_main.cli_confirm_callback("t", "s", risk))

    def test_cli_run_denies_destructive_without_tty(self):
        from cli import main as cli_main

        with tempfile.TemporaryDirectory() as tmp:
            task_path = os.path.join(tmp, "task.json")
            with open(task_path, "w", encoding="utf-8") as f:
                json.dump({
                    "task_id": "cli-deny",
                    "domain": "browser",
                    "steps": [{"step_id": "s1", "action": "delete",
                               "params": {"path": "x", "password": "nope"}}],
                }, f)
            stdout = io.StringIO()
            old = os.getcwd()
            try:
                os.chdir(tmp)
                with mock.patch.object(cli_main, "_is_interactive", return_value=False):
                    with mock.patch("sys.stdout", new=stdout):
                        with mock.patch("sys.stderr", new=io.StringIO()):
                            rc = cli_main.main(["run", task_path])
            finally:
                os.chdir(old)
            self.assertEqual(rc, 1)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["steps"][0]["error"]["type"], E_PERMISSION_DENIED)
            state_path = os.path.join(tmp, "logs", "state", "cli-deny.json")
            self.assertTrue(os.path.exists(state_path))
            with open(state_path, encoding="utf-8") as fh:
                state_raw = fh.read()
            self.assertNotIn("nope", state_raw)


if __name__ == "__main__":
    unittest.main()
