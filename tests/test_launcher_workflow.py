"""The fork's launcher workflow is manual, read-only and never publishes a release."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/ci/vendor/pyyaml-6.0.3.zip"))
import yaml  # noqa: E402

WORKFLOWS = ROOT / ".github/workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


class LauncherWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = load("launcher.yml")

    def test_only_manual_diagnostic_when_explicitly_enabled(self):
        triggers = self.workflow.get("on", self.workflow.get(True))
        self.assertEqual(triggers, {"workflow_dispatch": None})
        self.assertEqual(set(self.workflow["jobs"]), {"launcher-check"})
        job = self.workflow["jobs"]["launcher-check"]
        self.assertEqual(job["if"], "vars.OFFLINEHORIZON_GITHUB_BUILDS == '1'")
        self.assertRegex(job["runs-on"], r"^ubuntu-(?:latest|\d+\.\d+)$")

    def test_diagnostic_has_no_publish_permissions_or_signing_secrets(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        for name, job in self.workflow["jobs"].items():
            with self.subTest(job=name):
                self.assertEqual(job.get("permissions", self.workflow["permissions"]), {"contents": "read"})
                self.assertNotIn("environment", job)
                self.assertNotIn("uses", job, "no delegated publishing workflow")
                self.assertNotIn("secrets.", str(job))
                for step in job["steps"]:
                    self.assertNotRegex(step.get("run", ""), r"\bgh\s+release\s+(create|upload|edit|delete)\b")
                    self.assertNotRegex(step.get("uses", ""), r"(?i)(release|sign|publish|upload-artifact)@")


class UnifiedReleaseTests(unittest.TestCase):
    def test_launcher_and_game_share_the_release_version_and_tag(self):
        jobs = load("offline-game.yml")["jobs"]
        source, build, release = (jobs[name] for name in ("source", "build", "release"))
        self.assertEqual(source["outputs"]["version"], "${{ steps.version.outputs.version }}")
        self.assertEqual(source["outputs"]["tag"], "${{ steps.version.outputs.tag }}")
        self.assertEqual(build["needs"], "source")
        self.assertEqual(build["env"]["HORIZON_VERSION"], "${{ needs.source.outputs.version }}")
        launcher = next(step for step in build["steps"] if step.get("name") == "Build launcher for the same game release")
        self.assertEqual(launcher["env"]["HORIZON_LAUNCHER_VERSION"], build["env"]["HORIZON_VERSION"])
        self.assertEqual(launcher["env"]["HORIZON_LAUNCHER_TAG"], "${{ needs.source.outputs.tag }}")
        self.assertTrue({"source", "build", "promote"} <= set(release["needs"]))
        publish = next(step for step in release["steps"] if re.search(r"\bgh release create\b", step.get("run", "")))
        self.assertEqual(publish["env"]["TAG"], launcher["env"]["HORIZON_LAUNCHER_TAG"])
        self.assertEqual(publish["env"]["VERSION"], launcher["env"]["HORIZON_LAUNCHER_VERSION"])


class ManualWorkflowPolicyTests(unittest.TestCase):
    def test_no_active_workflow_has_an_automatic_trigger(self):
        files = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
        self.assertTrue(files)
        for path in files:
            with self.subTest(workflow=path.name):
                workflow = load(path.name)
                events = workflow.get("on", workflow.get(True))
                if isinstance(events, str):
                    events = {events}
                elif isinstance(events, dict):
                    events = set(events)
                else:
                    self.fail(f"Unexpected workflow trigger format: {events!r}")
                self.assertTrue(events)
                self.assertLessEqual(events, {"workflow_dispatch", "workflow_call"})

    def test_combined_build_requires_explicit_confirmation(self):
        workflow = load("offline-game.yml")
        events = workflow.get("on", workflow.get(True))
        confirmation = events["workflow_dispatch"]["inputs"]["confirmation"]
        self.assertIs(confirmation["required"], True)
        self.assertIn("inputs.confirmation == 'build'", workflow["jobs"]["source"]["if"])


if __name__ == "__main__":
    unittest.main()
