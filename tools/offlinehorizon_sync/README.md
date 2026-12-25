# FreeHorizon synchronization and releases

FreeHorizon has no scheduled, push-triggered or pull-request-triggered GitHub
Actions workflows. Inherited repository-maintenance bots are removed. Tests
and builds remain available through explicit manual dispatch; reusable
workflows can only run when called by another workflow.

To update FreeHorizon, open GitHub Actions and run **FreeHorizon upstream sync**
on `main`. It selects the newest fully green official commit, prepares an
immutable candidate branch, and dispatches one combined game/launcher release
build with an explicit confirmation. An existing candidate run is not
dispatched again. Retry a failed build manually in GitHub Actions.

The combined release requires the candidate SHA, a successful build, and the
existing promotion and upstream-verification checks before it updates main
or publishes a release. A manual dispatch of **FreeHorizon game release**
on the candidate branch requires the confirmation value `build`.

The old VPS watcher no longer polls or retries. Running `scheduler.py` without
arguments exits without touching GitHub; `scheduler.py --once` is an explicit
single-cycle alternative (with the existing `SYNC_PUBLISH=1` authorization).
Stop any already-deployed older watcher/service on the VPS and update its
checkout to this revision; changing the repository alone cannot stop a
process running older code.

The source-import policy strips automatic workflow events and removes the
unneeded upstream bots on each update, so upstream sync cannot restore them.

Run the synchronization regression tests:

```sh
python3 -m unittest discover -s tools/offlinehorizon_sync/tests -p 'test_*.py' -q
```

For official Horizon, the importer checks commits in first-parent order on
main, down to the published Nightly. Both verify and the launcher job must
succeed on the same revision as a full parity-hosted.yml verdict. The
reviewed tools/parity_gate.py validates the jobs, attempt, harness list
and verdict artifact. Run from the full checkout with GitHub Actions read
access. A scheduled parity-main run is insufficient.
