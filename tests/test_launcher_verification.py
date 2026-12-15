"""Execute the manual launcher compatibility step with isolated Cargo and binary stubs."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/ci/vendor/pyyaml-6.0.3.zip"))
import yaml  # noqa: E402

TEST_FILTERS = (
    "tags_never_mix",
    "combined_release_is_used_for_launcher_and_legacy_release_is_older",
    "launcher_releases_never_fall_back_to_game_repository",
)
EXPECTED = [
    "cargo test --locked --manifest-path launcher/Cargo.toml --lib " + name for name in TEST_FILTERS
] + [
    "cargo build --locked --release --manifest-path launcher/Cargo.toml --bin horizon-launcher",
    "launcher --version",
]


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "Linux Bash diagnostic step")
class LauncherVerification(unittest.TestCase):
    def run_diagnostic(self, fail_at=""):
        workflow = yaml.safe_load((ROOT / ".github/workflows/launcher.yml").read_text(encoding="utf-8"))
        step = next(s for s in workflow["jobs"]["launcher-check"]["steps"]
                    if s.get("name") == "Verify unified release routing and version")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cargo = root / "cargo"
            cargo.write_text(
                '#!/bin/bash\n'
                'printf "cargo %s\\n" "$*" >> "$CALLS"\n'
                'if [[ -n "$FAIL_AT" && "$*" == *"$FAIL_AT"* ]]; then exit 23; fi\n',
                encoding="utf-8",
            )
            binary = root / "launcher/target/release/horizon-launcher"
            binary.parent.mkdir(parents=True)
            binary.write_text(
                '#!/bin/bash\n'
                'printf "launcher %s\\n" "$*" >> "$CALLS"\n'
                'if [[ "$FAIL_AT" == "--version" ]]; then exit 23; fi\n'
                'printf "horizon-launcher 0.2.99\\n"\n',
                encoding="utf-8",
            )
            for executable in (cargo, binary):
                executable.chmod(0o755)
            calls = root / "calls"
            calls.touch()
            result = subprocess.run(
                ["bash", "-c", step["run"]], cwd=root, capture_output=True, text=True,
                env={**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"],
                     "CALLS": str(calls), "FAIL_AT": fail_at},
            )
            return result, calls.read_text(encoding="utf-8").splitlines()

    def test_all_routing_checks_build_and_version_smoke_run_in_order(self):
        result, calls = self.run_diagnostic()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, EXPECTED)
        self.assertEqual(result.stdout.strip(), "horizon-launcher 0.2.99")

    def test_a_failure_stops_the_diagnostic(self):
        for index, fail_at in enumerate((*TEST_FILTERS, "build --locked", "--version")):
            with self.subTest(fail_at=fail_at):
                result, calls = self.run_diagnostic(fail_at)
                self.assertEqual(result.returncode, 23, result.stderr)
                self.assertEqual(calls, EXPECTED[:index + 1])


if __name__ == "__main__":
    unittest.main()
