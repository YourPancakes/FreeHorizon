#!/usr/bin/env python3
"""Manually stage one fully green official revision and dispatch its build once.

The release workflow still promotes only after its existing checks pass.
No polling, retries or automatic Nightly publication are performed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

from sync import (DEFAULT_UPSTREAM, _api_int, _api_str, ci_gate_enabled,
                  latest_green_upstream_sha, sync_token, upstream_sha)

STATE = Path(os.environ.get("SYNC_GREEN_STATE", "/work/.last-green-upstream.json"))
FORK = "YourPancakes/FreeHorizon"
API = "https://api.github.com"
SHA = re.compile(r"^[0-9a-f]{40}$")
CANDIDATE = re.compile(r"^offlinehorizon/candidate/([0-9a-f]{40})-([0-9a-f]{12})(?:-([0-9a-f]{12}))?$")
STATE_VERSION = 15  # Enforce four-platform release equivalence before skipping builds.
WORKFLOW = f"repos/{FORK}/actions/workflows/offline-game.yml"


def github_json(path: str, token: str) -> dict:
    request = urllib.request.Request(
        f"{API}/{path}",
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {token}",
                 "User-Agent": "FreeHorizon-green-watcher"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError("Unexpected GitHub response")
    return data


def fork_main(token: str) -> str:
    value = github_json(f"repos/{FORK}/git/ref/heads/main", token).get("object", {}).get("sha")
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("Invalid fork main SHA")
    return value


def read_state() -> dict:
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("Invalid green-upstream state")
        return state
    except FileNotFoundError:
        return {}


def write_state(state: dict) -> None:
    state = dict(state, policy_version=STATE_VERSION)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(dir=STATE.parent, prefix=".watcher-")
    temp = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(json.dumps(state, sort_keys=True) + "\n")
        temp.replace(STATE)
    finally:
        temp.unlink(missing_ok=True)


def run_sync(green: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("sync.py")), "--once", "--upstream-sha", green],
        capture_output=True, text=True, timeout=3600, check=False,
    )
    if proc.stdout:
        print(proc.stdout.rstrip(), flush=True)
    if proc.stderr:
        print(proc.stderr.rstrip(), file=sys.stderr, flush=True)
    if proc.returncode:
        raise RuntimeError(f"sync.py failed ({proc.returncode})")
    try:
        outcome = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError) as exc:
        raise ValueError("sync.py returned no JSON outcome") from exc
    if not isinstance(outcome, dict):
        raise ValueError("Unexpected sync.py outcome")
    return outcome


def existing_dispatch(token: str, branch: str, commit: str) -> bool:
    return bool(candidate_runs(token, branch, commit))


def dispatch(token: str, branch: str) -> None:
    body = json.dumps({"ref": branch, "inputs": {"confirmation": "build"}}).encode("utf-8")
    request = urllib.request.Request(
        f"{API}/{WORKFLOW}/dispatches",
        data=body, method="POST",
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {token}",
                 "Content-Type": "application/json",
                 "User-Agent": "FreeHorizon-green-watcher"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status != 204:
            raise RuntimeError(f"Unexpected workflow dispatch status {response.status}")


def candidate_runs(token: str, branch: str, commit: str) -> list:
    query = urllib.parse.urlencode({"branch": branch, "event": "workflow_dispatch", "per_page": 30})
    data = github_json(f"{WORKFLOW}/runs?{query}", token)
    runs = data.get("workflow_runs")
    if not isinstance(runs, list):
        raise ValueError("Invalid candidate workflow runs")
    return [run for run in runs if isinstance(run, dict) and run.get("head_sha") == commit]


def cycle(token: str) -> str:
    if os.environ.get("SYNC_PUBLISH") != "1":
        print("Automatic publication disabled (SYNC_PUBLISH != 1); no candidate or release created", flush=True)
        return "disabled"
    if ci_gate_enabled():
        green, reason = latest_green_upstream_sha(token)
    else:
        # An upstream that publishes sources only: its main head is the approved revision,
        # and our own candidate build is the gate before anything reaches players.
        try:
            green = upstream_sha(os.environ.get("UPSTREAM_URL", DEFAULT_UPSTREAM))
            reason = "upstream CI gate disabled"
        except (OSError, RuntimeError, ValueError) as exc:
            green, reason = None, f"cannot read upstream main: {exc}"
    if green is None:
        print(f"No fully green official revision yet: {reason}", flush=True)
        return "waiting_upstream_ci"
    current = fork_main(token)
    event = {"upstream": green, "main": current}
    previous = read_state()
    if previous.get("policy_version") == STATE_VERSION and previous.get("event") == event:
        # Never retry automatically, including failed or cancelled candidate builds.
        return "unchanged"

    print(f"Approved official Horizon {green[:12]}; fork main {current[:12]}", flush=True)
    outcome = run_sync(green)
    status = outcome.get("result")
    if status in ("candidate_pushed", "candidate_exists"):
        branch, commit = outcome.get("branch"), outcome.get("commit")
        match = CANDIDATE.fullmatch(branch) if isinstance(branch, str) else None
        if not match or match.group(1) != green or not isinstance(commit, str) or not SHA.fullmatch(commit):
            raise ValueError("sync.py returned an invalid candidate branch or SHA")
        if not existing_dispatch(token, branch, commit):
            dispatch(token, branch)
            print(f"Dispatched fork CI for candidate {commit[:12]}", flush=True)
        else:
            print(f"Existing workflow dispatch found for {commit[:12]}", flush=True)
        # Record only after dispatch was confirmed. A failed fork build stays
        # blocked and can be corrected by changing main or selecting newer green.
        write_state({"event": event, "candidate": commit, "branch": branch})
        return status
    if status in ("unchanged", "already_ahead"):
        write_state({"event": event, "status": status})
        return status
    print(f"Not staged: {status}. No automatic retry.", flush=True)
    return str(status or "unknown")


def main() -> None:
    if sys.argv[1:] != ["--once"]:
        print("Automatic watching is disabled. Run the manual FreeHorizon upstream sync workflow "
              "or invoke scheduler.py --once explicitly.", flush=True)
        return
    token = sync_token()
    if not token:
        raise RuntimeError("GitHub token missing")
    cycle(token)


if __name__ == "__main__":
    main()
