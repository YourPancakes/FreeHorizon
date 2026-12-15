import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sync  # noqa: E402

UP = ("name: x\non:\n  schedule:\n    - cron: '0 1 * * *'\n  workflow_run:\n"
      "    workflows: [a]\n    types: [completed]\n  workflow_dispatch:\n"
      "    inputs:\n      force:\n        type: boolean\njobs:\n  a:\n    runs-on: x\n")


class ManualTriggerPolicy(unittest.TestCase):
    def test_removes_automatic_events_and_keeps_steps(self):
        out = sync.enforce_manual_trigger(UP)
        self.assertNotIn("schedule", out)
        self.assertNotIn("workflow_run", out)
        self.assertIn("workflow_dispatch:", out)
        self.assertIn("inputs:", out)
        self.assertIn("runs-on: x", out)

    def test_adds_dispatch_when_missing(self):
        out = sync.enforce_manual_trigger("on:\n  schedule:\n    - cron: '1'\njobs: {}\n")
        self.assertIn("workflow_dispatch:", out)
        self.assertNotIn("schedule", out)

    def test_idempotent(self):
        once = sync.enforce_manual_trigger(UP)
        self.assertEqual(once, sync.enforce_manual_trigger(once))

    def test_unknown_event_rejected(self):
        with self.assertRaises(sync.SyncError):
            sync.enforce_manual_trigger("on:\n  push:\n    branches: [main]\n")

    def test_duplicate_key_rejected(self):
        with self.assertRaises(sync.SyncError):
            sync.enforce_manual_trigger("on:\n  schedule:\n  schedule:\n")

    def test_missing_on_rejected(self):
        with self.assertRaises(sync.SyncError):
            sync.enforce_manual_trigger("name: x\njobs: {}\n")

    def test_special_paths_policy(self):
        self.assertEqual(sync.SPECIAL_PATHS, {
            "README.md", ".github/workflows/nightly-build.yml",
            ".github/workflows/release.yml"})



class ForkWorkflowPolicyTests(unittest.TestCase):
    def test_manual_and_callable_inputs_survive_automatic_event_removal(self):
        source = ("on:\n  push:\n    branches: [main]\n  schedule:\n    - cron: '0 1 * * *'\n"
                  "  workflow_dispatch:\n    inputs:\n      force:\n        type: boolean\n"
                  "  workflow_call:\n    inputs:\n      ref:\n        type: string\n"
                  "jobs:\n  a:\n    runs-on: x\n")
        actual = sync.manual_workflow_events(source)
        self.assertEqual(actual, ("on:\n  workflow_dispatch:\n    inputs:\n      force:\n        type: boolean\n"
                                  "  workflow_call:\n    inputs:\n      ref:\n        type: string\n"
                                  "\njobs:\n  a:\n    runs-on: x\n"))
        self.assertEqual(sync.manual_workflow_events(actual), actual)

    def test_automatic_only_workflows_are_dropped_unless_explicit_manual_check(self):
        source = "on:\n  pull_request:\n    paths: ['src/**']\njobs: {}\n"
        self.assertIsNone(sync.manual_workflow_events(source))
        self.assertEqual(sync.manual_workflow_events(source, allow_manual=True),
                         "on:\n  workflow_dispatch:\n\njobs: {}\n")

    def test_unknown_inline_trigger_fails_closed(self):
        with self.assertRaises(sync.SyncError):
            sync.manual_workflow_events("on: [push, workflow_dispatch]\njobs: {}\n")

    def test_upstream_import_removes_bots_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / ".github/workflows"
            directory.mkdir(parents=True)
            manual = "on:\n  workflow_dispatch:\njobs: {}\n"
            for name in ("claim-command.yml", "runner-watch.yml", "launcher.yml"):
                (directory / name).write_text(manual, encoding="utf-8")
            (directory / "new-bot.yml").write_text("on:\n  schedule:\n    - cron: '0 1 * * *'\njobs: {}\n")
            (directory / "mod-registry.yml").write_text("on:\n  pull_request:\njobs: {}\n")
            self.assertEqual(sync.enforce_fork_workflows(root), {
                ".github/workflows/claim-command.yml", ".github/workflows/runner-watch.yml",
                ".github/workflows/new-bot.yml", ".github/workflows/mod-registry.yml",
            })
            self.assertEqual((directory / "launcher.yml").read_text(), manual)
            self.assertEqual((directory / "mod-registry.yml").read_text(),
                             "on:\n  workflow_dispatch:\n\njobs: {}\n")
            self.assertEqual(sync.enforce_fork_workflows(root), set())


if __name__ == "__main__":
    unittest.main()
