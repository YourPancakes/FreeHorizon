import datetime as dt
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "ci"))
import runner_watch as rw  # noqa: E402

NOW = dt.datetime(2026, 11, 10, 12, 0, tzinfo=dt.timezone.utc)
LIGHT = ["self-hosted", "linux", "horizon-light"]
GAME = ["self-hosted", "linux", "horizon-game"]
MAC_NIGHTLY = ["self-hosted", "macOS", "horizon-nightly"]
REPO = "YourPancakes/FreeHorizon"


def job(labels, hours_ago, status="queued", name="j"):
    created = (NOW - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"name": name, "labels": labels, "status": status, "created_at": created, "html_url": f"https://x/{name}"}


class WaitingJobs(unittest.TestCase):
    def test_a_job_waiting_past_the_limit_in_an_idle_pool_counts(self):
        waiting = rw.waiting_jobs([job(LIGHT, 3, name="triage")], NOW, 2)
        self.assertEqual([j["name"] for j in waiting], ["triage"])
        self.assertAlmostEqual(waiting[0]["waited_h"], 3)

    def test_recent_jobs_github_hosted_jobs_and_finished_jobs_do_not(self):
        jobs = [job(LIGHT, 1), job(["ubuntu-latest"], 9), job(GAME, 9, status="completed")]
        self.assertEqual(rw.waiting_jobs(jobs, NOW, 2), [])

    def test_a_busy_pool_is_not_offline_but_another_idle_pool_still_is(self):
        jobs = [job(GAME, 7, name="parity"), job(GAME, 0.5, status="in_progress"), job(MAC_NIGHTLY, 5, name="mac")]
        self.assertEqual([j["name"] for j in rw.waiting_jobs(jobs, NOW, 2)], ["mac"])

    def test_linux_game_job_does_not_hide_a_mac_only_wait(self):
        jobs = [
            job(GAME, 0.5, status="in_progress", name="running parity"),
            job(["self-hosted", "horizon-game", "macOS"], 4, name="mac nightly"),
            job(["horizon-game", "self-hosted"], 4, name="generic parity"),
        ]
        self.assertEqual([j["name"] for j in rw.waiting_jobs(jobs, NOW, 2)], ["mac nightly"])


class Plan(unittest.TestCase):
    def test_opens_once_then_updates_then_closes(self):
        waiting = rw.waiting_jobs([job(LIGHT, 3), job(LIGHT, 5, name="claim"), job(MAC_NIGHTLY, 4)], NOW, 2)
        action, text = rw.plan(waiting, None, NOW, REPO)
        self.assertEqual(action, "open")
        self.assertIn("| `horizon-light` | 2 | 5 h | [claim](https://x/claim) |", text)
        self.assertIn("SELF_HOSTED_CI", text)  # the fix for the light pool is named
        self.assertIn("old Mac Nightly runner", text)  # and what the Mac pool stops
        self.assertNotIn("parity job waits", text)  # pools with nothing waiting are left out
        self.assertIn(f"https://github.com/{REPO}/blob/main/docs/operations.md", text)
        self.assertEqual(rw.plan(waiting, 42, NOW, REPO)[0], "update")
        self.assertEqual(rw.plan([], 42, NOW, REPO)[0], "close")
        self.assertEqual(rw.plan([], None, NOW, REPO), (None, ""))

    def test_an_unknown_label_set_is_still_reported_by_its_labels(self):
        waiting = rw.waiting_jobs([job(["self-hosted", "gpu-box"], 3)], NOW, 2)
        self.assertIn("| `gpu-box` | 1 |", rw.plan(waiting, None, NOW, REPO)[1])


class AllJobs(unittest.TestCase):
    def test_reads_every_page_of_runs_and_jobs(self):
        calls = []
        runs = [{"workflow_runs": [{"id": 1}, {"id": 2}]}, {"workflow_runs": [{"id": 3}]}]
        # Run 1 has two different job pages; dropping the second must fail this test.
        jobs = {1: [[{"id": 11}], [{"id": 12}]], 2: [[{"id": 21}]], 3: [[{"id": 31}]]}

        def fake_gh(*arguments):
            calls.append(arguments)
            url = arguments[3]
            if "status=queued" in url:
                return json.dumps(runs)
            if "status=in_progress" in url:
                return json.dumps([{"workflow_runs": []}])
            run = int(url.split("/runs/")[1].split("/")[0])
            return json.dumps([{"jobs": page} for page in jobs[run]])

        with mock.patch.object(rw, "gh", fake_gh):
            self.assertEqual([job["id"] for job in rw.all_jobs("o/r", "2026-11-15")], [11, 12, 21, 31])
        self.assertTrue(all("--paginate" in call for call in calls))


class RepositoryScope(unittest.TestCase):
    def test_ci_reads_and_writes_only_the_current_repository(self):
        queued = job(LIGHT, 3)
        queued["created_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)).isoformat()
        queued["html_url"] = f"https://github.com/{REPO}/actions/runs/1/job/2"
        for existing, jobs, action in ((None, [queued], "create"), (42, [queued], "edit"),
                                       (42, [], "close")):
            with self.subTest(action=action):
                def fake_gh(*args):
                    if args[0] == "api":
                        self.assertTrue(args[3].startswith(f"repos/{REPO}/actions/runs"))
                        if "/jobs?" in args[3]:
                            return json.dumps([{"jobs": jobs}])
                        return json.dumps([{"workflow_runs": [{"id": 1}] if "status=queued" in args[3] else []}])
                    self.assertEqual(args[args.index("--repo") + 1], REPO)
                    if args[:2] == ("issue", "list"):
                        return json.dumps([{"number": existing, "title": rw.TITLE}] if existing else [])
                    self.assertEqual(args[:2], ("issue", action))
                    if action != "close":
                        self.assertIn(f"https://github.com/{REPO}/blob/main/docs/operations.md", args[-1])
                    return ""

                with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO}), \
                        mock.patch.object(sys, "argv", ["runner_watch.py"]), \
                        mock.patch.object(rw, "gh", side_effect=fake_gh) as gh:
                    self.assertEqual(rw.main(), 0)
                    self.assertEqual(gh.call_args.args[:2], ("issue", action))

    def test_missing_or_conflicting_repository_fails_before_network(self):
        for env, args in (({}, []), ({"GITHUB_REPOSITORY": REPO}, ["--repo", "other/project"])):
            with self.subTest(env=env, args=args), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, "argv", ["runner_watch.py", *args]), mock.patch.object(rw, "gh") as gh:
                with self.assertRaises(SystemExit) as exc:
                    rw.main()
                self.assertEqual(exc.exception.code, 2)
                gh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
