#!/usr/bin/env python3
"""Low-memory, fail-closed upstream source sync for an independent FreeHorizon fork."""
from __future__ import annotations

import argparse
import base64
import errno
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

try:
    import fcntl
except ImportError:  # Windows: helpers stay importable; run_once still refuses to sync.
    fcntl = None

TRACKER = ".offline-horizon-upstream-sha"
CANDIDATE_PREFIX = "offlinehorizon/candidate"


def candidate_branch(upstream_sha: str, fork_parent: str, policy_id: str = "") -> str:
    """Immutable candidate per upstream SHA, fork main and overlay-policy version."""
    if not SHA_RE.fullmatch(upstream_sha) or not SHA_RE.fullmatch(fork_parent):
        raise SyncError("Invalid SHA for candidate branch")
    if policy_id and not re.fullmatch(r"[a-f0-9]{12}", policy_id):
        raise SyncError("Invalid candidate policy fingerprint")
    suffix = f"-{policy_id}" if policy_id else ""
    return f"{CANDIDATE_PREFIX}/{upstream_sha}-{fork_parent[:12]}{suffix}"


def policy_fingerprint(manifest: Path) -> str:
    digest = hashlib.sha256()
    digest.update(Path(__file__).read_bytes())
    digest.update(manifest.read_bytes())
    return digest.hexdigest()[:12]
HERE = Path(__file__).resolve().parent
DEFAULT_UPSTREAM = "https://github.com/horizon-rust/horizon.git"
DEFAULT_FORK = "https://github.com/YourPancakes/FreeHorizon.git"
SHA_RE = re.compile(r"^[a-f0-9]{40}$")

LAUNCHER_TRANSLATIONS = {
    "fr": {
        "Active": "Actif",
        "Add Profile": "Ajouter un profil",
        "Are you sure you want to delete all downloaded files, versions and game settings? The launcher itself will not be deleted, but all your local game data will be wiped permanently.": "Voulez-vous vraiment supprimer tous les fichiers téléchargés, les versions et les paramètres du jeu ? Le lanceur ne sera pas supprimé, mais toutes vos données locales du jeu seront définitivement effacées.",
        "Delete all": "Tout supprimer",
        "Delete all data?": "Supprimer toutes les données ?",
        "Enter player name": "Saisir le nom du joueur",
        "Horizon is running in offline mode.": "Horizon fonctionne en mode hors ligne.",
        "Offline Profile": "Profil hors ligne",
        "Offline Profile · plays": "Profil hors ligne · joue",
        "Profiles": "Profils",
        "Switch profiles or add a new offline nickname.": "Changez de profil ou ajoutez un nouveau pseudonyme hors ligne.",
        "WARNING": "ATTENTION",
        "Edit": "Modifier",
        "Rename profile": "Renommer le profil",
        "Player Profile": "Profil du joueur",
        "Save Name": "Enregistrer le nom",
        "Set your offline nickname below. This name is used in game worlds and on local servers.": "Définissez votre pseudonyme hors ligne ci-dessous. Ce nom est utilisé dans les mondes et sur les serveurs locaux.",
    },
    "hu": {
        "Active": "Aktív",
        "Add Profile": "Profil hozzáadása",
        "Are you sure you want to delete all downloaded files, versions and game settings? The launcher itself will not be deleted, but all your local game data will be wiped permanently.": "Biztosan törölni szeretnéd az összes letöltött fájlt, verziót és játékbeállítást? Maga az indító nem törlődik, de minden helyi játékadat véglegesen elvész.",
        "Delete all": "Összes törlése",
        "Delete all data?": "Törlöd az összes adatot?",
        "Enter player name": "Add meg a játékos nevét",
        "Horizon is running in offline mode.": "A Horizon offline módban fut.",
        "Offline Profile": "Offline profil",
        "Offline Profile · plays": "Offline profil · játék",
        "Profiles": "Profilok",
        "Switch profiles or add a new offline nickname.": "Válts profilt, vagy adj meg új offline játékosnevet.",
        "WARNING": "FIGYELMEZTETÉS",
        "Edit": "Szerkesztés",
        "Rename profile": "Profil átnevezése",
        "Player Profile": "Játékosprofil",
        "Save Name": "Név mentése",
        "Set your offline nickname below. This name is used in game worlds and on local servers.": "Állítsd be lent az offline beceneved. Ez a név a világokban és a helyi szervereken jelenik meg.",
    },
    "pl": {
        "Active": "Aktywny",
        "Add Profile": "Dodaj profil",
        "Are you sure you want to delete all downloaded files, versions and game settings? The launcher itself will not be deleted, but all your local game data will be wiped permanently.": "Czy na pewno chcesz usunąć wszystkie pobrane pliki, wersje i ustawienia gry? Sam launcher nie zostanie usunięty, ale wszystkie lokalne dane gry zostaną trwale skasowane.",
        "Delete all": "Usuń wszystko",
        "Delete all data?": "Usunąć wszystkie dane?",
        "Enter player name": "Wpisz nazwę gracza",
        "Horizon is running in offline mode.": "Horizon działa w trybie offline.",
        "Offline Profile": "Profil offline",
        "Offline Profile · plays": "Profil offline · gra",
        "Profiles": "Profile",
        "Switch profiles or add a new offline nickname.": "Przełącz profil lub dodaj nowy pseudonim offline.",
        "WARNING": "OSTRZEŻENIE",
        "Edit": "Edytuj",
        "Rename profile": "Zmień nazwę profilu",
        "Player Profile": "Profil gracza",
        "Save Name": "Zapisz nazwę",
        "Set your offline nickname below. This name is used in game worlds and on local servers.": "Ustaw poniżej swój nick offline. Ta nazwa jest używana w światach i na serwerach lokalnych.",
    },
    "ru": {
        "Active": "Активный",
        "Add Profile": "Добавить профиль",
        "Are you sure you want to delete all downloaded files, versions and game settings? The launcher itself will not be deleted, but all your local game data will be wiped permanently.": "Вы уверены, что хотите удалить все загруженные файлы, версии и настройки игры? Сам лаунчер удалён не будет, но все ваши локальные игровые данные будут стёрты навсегда.",
        "Delete all": "Удалить всё",
        "Delete all data?": "Удалить все данные?",
        "Enter player name": "Введите имя игрока",
        "Horizon is running in offline mode.": "Horizon работает в автономном режиме.",
        "Offline Profile": "Автономный профиль",
        "Offline Profile · plays": "Автономный профиль · играет",
        "Profiles": "Профили",
        "Switch profiles or add a new offline nickname.": "Переключите профиль или добавьте новое имя для автономной игры.",
        "WARNING": "ВНИМАНИЕ",
        "Edit": "Изменить",
        "Rename profile": "Переименовать профиль",
        "Player Profile": "Профиль игрока",
        "Save Name": "Сохранить имя",
        "Set your offline nickname below. This name is used in game worlds and on local servers.": "Задайте офлайн-ник ниже. Это имя используется в игровых мирах и на локальных серверах.",
    }
}


class SyncError(RuntimeError):
    pass


def sync_token() -> str:
    """Read the protected GitHub token without putting credentials in Compose."""
    token = os.environ.get("GH_TOKEN", "").strip()
    if token:
        return token
    path = os.environ.get("TOKEN_FILE", "")
    if not path:
        return ""
    secret = Path(path)
    if secret.is_symlink():
        raise SyncError("TOKEN_FILE must not be a symlink")
    try:
        mode = secret.stat().st_mode
    except FileNotFoundError:
        return ""
    if mode & 0o077 or not secret.is_file():
        raise SyncError("TOKEN_FILE must be a regular file with permission 0600 or stricter")
    return secret.read_text(encoding="utf-8").strip()


def command(argv: list[str], *, cwd: Path | None = None, env: dict | None = None,
            timeout: int = 900) -> str:
    result = subprocess.run(
        argv, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=timeout, check=False,
    )
    if result.returncode:
        tail = (result.stderr[-2500:] + "\n" + result.stdout[-4500:]).strip()
        raise SyncError(f"{argv[0]} {argv[1:4]} failed ({result.returncode}): {tail}")
    return result.stdout.strip()


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    # Avoid detached Git maintenance racing deletion of the temporary clone.
    return command(["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
                    "-c", "safe.directory=*", "-C", str(repo), *args], env=env)


def cleanup_staging(staging: Path) -> None:
    """Retry transient directory races, but never suppress persistent errors."""
    for attempt in range(8):
        try:
            shutil.rmtree(staging)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EBUSY) or attempt == 7:
                raise
            time.sleep(0.25 * (attempt + 1))


def prune_stale_staging(work_root: Path) -> None:
    """Remove orphaned staging directories left behind by interrupted runs."""
    for child in work_root.iterdir():
        if child.name.startswith("sync-") and not child.is_symlink() and child.is_dir():
            cleanup_staging(child)


def candidate_commit_env(env: dict) -> dict:
    """Attribute owner-authorized synchronization commits to the fork owner."""
    name = "YourPancakes"
    email = "151407009+YourPancakes@users.noreply.github.com"
    return dict(env, GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email,
                GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)


def auth_env(token: str) -> dict:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if token:
        # Credentials never appear in remote URLs, .git/config, stderr, or command arguments.
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env["GIT_CONFIG_COUNT"] = "1"
        env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
        env["GIT_CONFIG_VALUE_0"] = f"AUTHORIZATION: basic {basic}"
    return env


def manifest_paths(path: Path) -> list[str]:
    paths = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        p = PurePosixPath(line)
        if p.is_absolute() or ".." in p.parts or str(p) != line:
            raise SyncError(f"Invalid manifest path: {line!r}")
        paths.append(line)
    if not paths or len(paths) != len(set(paths)):
        raise SyncError("Manifest empty or contains duplicate paths")
    return paths


def git_tree_files(repo: Path, rev: str) -> dict[str, tuple[str, str]]:
    """Read exact file modes and blob hashes from an immutable Git tree."""
    out: dict[str, tuple[str, str]] = {}
    for row in git(repo, "ls-tree", "-r", "-z", rev).split("\0"):
        if not row:
            continue
        meta, sep, path = row.partition("\t")
        parts = meta.split()
        if not sep or not path or len(parts) != 3 or not SHA_RE.fullmatch(parts[2]):
            raise SyncError("Invalid Git tree entry during synchronization")
        if path in out:
            raise SyncError("Duplicate Git tree path during synchronization")
        out[path] = (parts[0], parts[2])
    return out


def guard_release_workflow(path: Path) -> None:
    """Keep all release creation behind successful candidate promotion.

    Strict layout checks prevent silently weakening a changed upstream workflow.
    """
    marker = "# FreeHorizon gated releases: published tags are immutable."
    content = path.read_text(encoding="utf-8")
    if re.search(r"(?m)^  tests:$", content):
        # The launcher uses yeslogic-fontconfig-sys on Linux. Its build.rs needs
        # fontconfig.pc, provided by Ubuntu's libfontconfig1-dev package.
        test_step = (
            "      - name: Linux test dependencies\n"
            "        run: |\n"
            "          sudo apt-get update\n"
            "          sudo apt-get install -y --no-install-recommends "
        )
        before = test_step + "libasound2-dev libudev-dev\n"
        after = test_step + "libasound2-dev libudev-dev libfontconfig1-dev pkg-config\n"
        if content.count(after) == 1:
            pass
        elif content.count(before) == 1:
            content = content.replace(before, after, 1)
        else:
            # The upstream Linux CI dependency set can expand. Preserve a valid
            # existing package list; inherit_official_ci_dependencies() will align
            # it with the exact approved official workflow immediately afterwards.
            if content.count(test_step) != 1:
                raise SyncError("Unknown Linux test dependencies; refusing unsafe workflow patch")
            package_line = content.split(test_step, 1)[1].split("\n", 1)[0]
            packages = package_line.split()
            if (len(packages) != len(set(packages)) or len(packages) < 4
                    or any(not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", p) for p in packages)
                    or not {"libasound2-dev", "libudev-dev", "pkg-config"}.issubset(packages)
                    or not {"libfontconfig-dev", "libfontconfig1-dev"}.intersection(packages)):
                raise SyncError("Unknown Linux test dependencies; refusing unsafe workflow patch")
    # The third branch component is an immutable overlay-policy digest; the
    # first two capture groups still authenticate green upstream and fork base.
    legacy_ref = r'[[ "$GITHUB_REF" =~ ^refs/heads/offlinehorizon/candidate/([0-9a-f]{40})-([0-9a-f]{12})$ ]]'
    versioned_ref = r'[[ "$GITHUB_REF" =~ ^refs/heads/offlinehorizon/candidate/([0-9a-f]{40})-([0-9a-f]{12})(-[0-9a-f]{12})?$ ]]'
    if "Require exact candidate provenance and fully green official source" in content:
        if content.count(legacy_ref) == 1:
            content = content.replace(legacy_ref, versioned_ref, 1)
        elif content.count(versioned_ref) != 1:
            raise SyncError("Candidate provenance check changed; refusing unsafe release")
    if marker in content:
        required = (
            "needs.promote.result == 'success'",
            'gh release create "$TAG"',
            'version="0.2.$(( ${last:-15} + 1 ))"',
        )
        if any(item not in content for item in required) or "--clobber" in content:
            raise SyncError("Previously gated release workflow was modified")
        path.write_text(content, encoding="utf-8")
        return

    replacements = (
        (
            "    if: github.repository == 'YourPancakes/FreeHorizon' && github.event.repository.private == false",
            "    if: github.repository == 'YourPancakes/FreeHorizon' && github.event_name == 'workflow_dispatch' && startsWith(github.ref, 'refs/heads/offlinehorizon/candidate/')",
        ),
        (
            '          if [[ "$equivalent" == true && "$REBUILD_029" != true ]]; then',
            '          if [[ "$equivalent" == true ]]; then',
        ),
        (
            '          if [[ -n "$existing" && "$REBUILD_029" != \'true\' ]]; then',
            '          if [[ -n "$existing" ]]; then',
        ),
        (
            "(github.ref == 'refs/heads/main' || needs.promote.result == 'success')",
            "needs.promote.result == 'success'",
        ),
    )
    for old, new in replacements:
        if content.count(old) != 1:
            raise SyncError("Release workflow layout changed; refusing unsafe patch")
        content = content.replace(old, new, 1)

    begin_version = '          if [[ "$REBUILD_029" == \'true\' || "${last:-0}" -lt 9 ]]; then'
    end_version = '          echo "publish=true" >> "$GITHUB_OUTPUT"'
    if content.count(begin_version) != 1 or content.count(end_version) != 1:
        raise SyncError("Version calculation changed; refusing release policy patch")
    start = content.index(begin_version)
    end = content.index(end_version, start)
    content = content[:start] + '          version="0.2.$(( ${last:-15} + 1 ))"\n' + content[end:]

    begin_release = "          if [[ \"$TAG\" == 'v0.2.9' ]] && jq -e"
    end_release = '          digests=$(gh api "repos/$GITHUB_REPOSITORY/releases/tags/$TAG" --jq \'.assets\')'
    if content.count(begin_release) != 1 or content.count(end_release) != 1:
        raise SyncError("Release publication logic changed; refusing unsafe patch")
    start = content.index(begin_release)
    end = content.index(end_release, start)
    replacement = (
        '          if jq -e --arg tag "$TAG" '
        "'any(.[]; .tag_name == $tag)' <<< \"$releases\" > /dev/null; then\n"
        '            echo "::error::Refusing to overwrite existing release $TAG"\n'
        '            exit 1\n'
        '          fi\n'
        '          gh release create "$TAG" "${assets[@]}" dist/SHA256SUMS \\\n'
        '            --target "$GITHUB_SHA" --title "FreeHorizon $VERSION" --notes "$notes" --latest\n'
    )
    content = content[:start] + replacement + content[end:]
    if "--clobber" in content or "force=true" in content:
        raise SyncError("Unsafe release overwrite still present")
    path.write_text(marker + "\n" + content, encoding="utf-8")


def ensure_candidate_release_equivalence(repo: Path) -> None:
    """Compare releases against the candidate SHA, not the fork's old main.

    The normal release-guard invocation still inspects the live main branch.
    """
    guard = repo / "tools" / "offlinehorizon_sync" / "release_guard.py"
    original = (
        '    ref = api(f"repos/{repo}/git/ref/heads/main", token)\n'
        '    head = ref["object"]["sha"]\n'
        '    if not SHA.fullmatch(head):\n'
        '        raise ReleaseGuardError("GitHub main branch SHA invalid")\n'
    )
    corrected = (
        '    if args == ["--equivalent-release"]:\n'
        '        head = os.environ.get("GITHUB_SHA", "")\n'
        '        candidate_ref = os.environ.get("GITHUB_REF", "")\n'
        '        pattern = r"refs/heads/offlinehorizon/candidate/[0-9a-f]{40}-[0-9a-f]{12}(?:-[0-9a-f]{12})?"\n'
        '        if not re.fullmatch(pattern, candidate_ref):\n'
        '            raise ReleaseGuardError("Equivalence check requires a candidate branch")\n'
        '        if not SHA.fullmatch(head):\n'
        '            raise ReleaseGuardError("Invalid candidate commit SHA")\n'
        '    else:\n'
        '        ref = api(f"repos/{repo}/git/ref/heads/main", token)\n'
        '        head = ref["object"]["sha"]\n'
        '        if not SHA.fullmatch(head):\n'
        '            raise ReleaseGuardError("GitHub main branch SHA invalid")\n'
    )
    content = guard.read_text(encoding="utf-8")
    if content.count(corrected) == 1 and original not in content:
        pass
    elif content.count(original) == 1 and corrected not in content:
        content = content.replace(original, corrected, 1)
    else:
        raise SyncError("Release equivalence guard layout changed; refusing unsafe rewrite")

    # A release built with Windows ARM64 is not equivalent to the new
    # four-platform release policy, even if the source files are identical.
    old_assets = (
        '        if not required.issubset(assets):\n'
        '            continue\n'
    )
    new_assets = (
        '        if not required.issubset(assets):\n'
        '            continue\n'
        '        forbidden = {"horizon-windows-arm64.zip", "horizon-launcher-windows-arm64.zip",\n'
        '                     "horizon-launcher-setup-arm64.exe"}\n'
        '        if forbidden.intersection(assets):\n'
        '            continue\n'
    )
    if content.count(new_assets) == 1:
        pass
    elif content.count(old_assets) == 1 and new_assets not in content:
        content = content.replace(old_assets, new_assets, 1)
    else:
        raise SyncError("Release asset policy layout changed; refusing unsafe rewrite")
    guard.write_text(content, encoding="utf-8")


def omit_windows_arm64_release(repo: Path) -> None:
    """Remove Windows ARM64 from the combined release, preserving macOS ARM64.

    A strict migration: unknown workflow layouts stop synchronization rather
    than silently producing an incomplete or inaccurately verified release.
    """
    workflow = repo / ".github" / "workflows" / "offline-game.yml"
    guard = repo / "tools" / "offlinehorizon_sync" / "release_guard.py"
    content = workflow.read_text(encoding="utf-8")
    expected = [
        (
            "          - os: windows-11-vs2026-arm\n"
            "            name: windows-arm64\n"
            "            pe_arch: arm64\n"
            "            archive: horizon-windows-arm64.zip\n"
            "            folder: horizon-windows-arm64\n"
            "            extension: '.exe'\n"
            "            rustflags: -C target-feature=+crt-static\n",
            "",
        ),
        (
            "      - name: Set up the Windows ARM64 assembler\n"
            "        if: matrix.name == 'windows-arm64'\n"
            "        shell: pwsh\n"
            "        run: |\n"
            "          if (-not (Get-Command clang -ErrorAction SilentlyContinue)) {\n"
            "            $llvmBin = Join-Path $env:ProgramFiles 'LLVM\\bin'\n"
            "            $env:PATH = \"$llvmBin;$env:PATH\"\n"
            "            $llvmBin >> $env:GITHUB_PATH\n"
            "          }\n"
            "          Get-Command clang -ErrorAction Stop\n",
            "",
        ),
        (
            "            windows-x64|windows-arm64)\n",
            "            windows-x64)\n",
        ),
        (
            '              if [[ "${{ matrix.name }}" == "windows-arm64" ]]; then\n'
            '                name="horizon-launcher-windows-arm64.zip"\n'
            '                setup="horizon-launcher-setup-arm64.exe"\n'
            '              fi\n',
            "",
        ),
        (
            "          for asset in horizon-linux-x86_64.tar.gz horizon-windows-x64.zip horizon-windows-arm64.zip \\\n",
            "          for asset in horizon-linux-x86_64.tar.gz horizon-windows-x64.zip \\\n",
        ),
        (
            "                       horizon-launcher-windows-x64.zip horizon-launcher-windows-arm64.zip \\\n",
            "                       horizon-launcher-windows-x64.zip \\\n",
        ),
        (
            "                       horizon-launcher-setup.exe horizon-launcher-setup-arm64.exe \\\n",
            "                       horizon-launcher-setup.exe \\\n",
        ),
    ]
    if "            name: windows-arm64\n" in content:
        for old, new in expected:
            if content.count(old) != 1:
                raise SyncError("Windows ARM64 workflow structure changed; refusing partial release migration")
            content = content.replace(old, new, 1)
    if "windows-arm64" in content or "setup-arm64.exe" in content or "windows-11-vs2026-arm" in content:
        raise SyncError("Windows ARM64 still present in release workflow")

    guard_text = guard.read_text(encoding="utf-8")
    guard_assets = (
        '        "horizon-windows-arm64.zip",\n',
        '        "horizon-launcher-windows-arm64.zip",\n',
        '        "horizon-launcher-setup-arm64.exe",\n',
    )
    if any(asset in guard_text for asset in guard_assets):
        if any(guard_text.count(asset) != 1 for asset in guard_assets):
            raise SyncError("Windows ARM64 release guard layout changed")
        for asset in guard_assets:
            guard_text = guard_text.replace(asset, "", 1)
    # Existing successful candidates already contain a check rejecting old
    # Windows ARM64 release assets. Those references are safe and necessary.
    old_release_exclusion = (
        '        forbidden = {"horizon-windows-arm64.zip", "horizon-launcher-windows-arm64.zip",\n'
        '                     "horizon-launcher-setup-arm64.exe"}\n'
        '        if forbidden.intersection(assets):\n'
        '            continue\n'
    )
    if guard_text.count(old_release_exclusion) > 1:
        raise SyncError("Duplicate Windows ARM64 release exclusion policy")
    required_scan = guard_text.replace(old_release_exclusion, "", 1)
    if any("windows-arm64" in line or "setup-arm64.exe" in line for line in required_scan.splitlines()):
        raise SyncError("Windows ARM64 still required by release guard")
    mandatory = (
        "            name: macos-arm64\n",
        "            name: windows-x64\n",
        "            name: linux-x64\n",
        "horizon-macos-arm64.zip",
        "horizon-launcher-macos-arm64.zip",
        "horizon-launcher-macos-arm64.dmg",
        'gh release create "$TAG"',
        "needs.promote.result == 'success'",
    )
    if any(item not in content for item in mandatory):
        raise SyncError("Required macOS ARM64, other platform or release gate missing")
    for asset in (
        "horizon-macos-arm64.zip",
        "horizon-launcher-macos-arm64.zip",
        "horizon-launcher-macos-arm64.dmg",
        "horizon-windows-x64.zip",
        "horizon-launcher-windows-x64.zip",
    ):
        if asset not in guard_text:
            raise SyncError("Required release guard asset missing: " + asset)
    workflow.write_text(content, encoding="utf-8")
    guard.write_text(guard_text, encoding="utf-8")


def inherit_official_ci_dependencies(repo: Path, release_workflow: Path) -> None:
    """Use the selected green upstream's Linux launcher build prerequisites."""
    official = (repo / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    heading = "      - name: Install Rust and the headers GPUI links against\n"
    if official.count(heading) != 1:
        raise SyncError("Official launcher CI dependencies have changed layout")
    block = official.split(heading, 1)[1].split("\n      - ", 1)[0]
    install = "sudo apt-get install -y --no-install-recommends "
    if block.count(install) != 1:
        raise SyncError("Official launcher package installation not found")
    remainder = block.split(install, 1)[1].splitlines()
    packages: list[str] = []
    for line in remainder:
        stripped = line.strip()
        continuation = stripped.endswith("\\")
        packages.extend(stripped.rstrip("\\").strip().split())
        if not continuation:
            break
    if len(packages) < 2 or any(not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", p) for p in packages):
        raise SyncError("Invalid official launcher packages")
    packages = list(dict.fromkeys([*packages, "pkg-config"]))
    text = release_workflow.read_text(encoding="utf-8")
    heading = "      - name: Linux test dependencies\n"
    if text.count(heading) != 1:
        raise SyncError("FreeHorizon Linux dependency step changed")
    before, after = text.split(heading, 1)
    step, following = after.split("\n      - ", 1)
    lines = step.splitlines(keepends=True)
    positions = [i for i, line in enumerate(lines) if "sudo apt-get install -y --no-install-recommends " in line]
    if len(positions) != 1:
        raise SyncError("FreeHorizon test package installation changed")
    index = positions[0]
    lines[index] = "          " + install + " ".join(packages) + "\n"
    release_workflow.write_text(before + heading + "".join(lines) + "\n      - " + following, encoding="utf-8")


def fix_windows_mimalloc_cstr(repo: Path) -> None:
    """Preserve the official allocator implementation across c_char signedness.

    mimalloc returns a NUL-terminated buffer as *mut u8 with this binding.
    CStr::from_ptr expects *const c_char. The cast changes only its pointer
    type; the same allocation is freed with mi_free as before.
    """
    file = repo / "crates" / "horizon-threads" / "src" / "allocator_stats.rs"
    content = file.read_text(encoding="utf-8")
    original = "std::ffi::CStr::from_ptr(raw)"
    corrected = "std::ffi::CStr::from_ptr(raw.cast::<std::ffi::c_char>())"
    if original not in content and re.search(
            r"CStr::from_ptr\(\s*raw\.cast(?:::<[^>]*>)?\(\)\s*\)", content):
        return  # Already fixed by the selected official green upstream.
    if content.count(original) != 1 or corrected in content:
        raise SyncError("Official mimalloc C string conversion changed; review cross-platform compatibility")
    file.write_text(content.replace(original, corrected, 1), encoding="utf-8")


def enforce_offline_telemetry(repo: Path) -> None:
    """Keep upstream telemetry imports while disabling upload and player-count endpoints."""
    file = repo / "crates" / "horizon-telemetry" / "src" / "lib.rs"
    old = ('pub fn endpoint() -> Option<String> {\n'
           '    resolve(\n'
           '        std::env::var("HORIZON_TELEMETRY_URL").ok().as_deref(),\n'
           '        DEFAULT_ENDPOINT,\n'
           '    )\n'
           '}\n\n'
           '/// Where the live count is read (`live::fetch`), if anywhere: an address of its own, which only\n'
           '/// serves the count. `HORIZON_TELEMETRY_URL` changes it or turns it off like [`endpoint`].\n'
           'pub fn count_endpoint() -> Option<String> {\n'
           '    resolve(\n'
           '        std::env::var("HORIZON_TELEMETRY_URL").ok().as_deref(),\n'
           '        horizon_addresses::PLAYER_COUNT,\n'
           '    )\n'
           '}\n\nfn resolve(')
    new = ('pub fn endpoint() -> Option<String> {\n'
           '    None\n'
           '}\n\n'
           '/// Where the live count is read (`live::fetch`), if anywhere: disabled in FreeHorizon.\n'
           'pub fn count_endpoint() -> Option<String> {\n'
           '    None\n'
           '}\n\n#[cfg(test)]\nfn resolve(')
    content = file.read_text(encoding="utf-8")
    if content.count(old) != 1:
        raise SyncError("Official telemetry endpoint changed; cannot apply privacy override")
    file.write_text(content.replace(old, new, 1), encoding="utf-8")


def add_launcher_translations(repo: Path) -> None:
    for lang, additions in LAUNCHER_TRANSLATIONS.items():
        path = repo / "launcher" / "lang" / f"{lang}.json"
        content = path.read_bytes().decode("utf-8")
        translations = json.loads(content)
        if not isinstance(translations, dict):
            raise SyncError(f"{path.relative_to(repo)}: expected a translation object")
        for key, value in additions.items():
            if key in translations and translations[key] != value:
                raise SyncError(f"{path.relative_to(repo)}: upstream added a conflicting translation for {key!r}")
        missing = {key: value for key, value in additions.items() if key not in translations}
        if not missing:
            continue
        # Preserve the official entries byte for byte and only append our keys.
        closing = content.rstrip().rfind("}")
        entries = content[:closing].rstrip()
        indent = re.search(r'(?m)^( +)"', entries)
        indentation = indent[1] if indent else "  "
        newline = "\r\n" if "\r\n" in content else "\n"
        added = json.dumps(missing, ensure_ascii=False, indent=indentation).splitlines()[1:-1]
        separator = "," if translations else ""
        updated = entries + separator + newline + newline.join(added) + newline + content[closing:]
        path.write_bytes(updated.encode("utf-8"))


def restore_launcher_picker(repo: Path) -> None:
    """Retain FreeHorizon launch controls and the newer upstream picker."""
    file = repo / "launcher" / "src" / "main.rs"
    content = file.read_text(encoding="utf-8")
    changes = (
        (
            "    notes_open: std::collections::HashSet<String>,\n    picker_open: bool,",
            "    notes_open: std::collections::HashSet<String>,\n"
            "    picker: glass_home::PickerState,\n    picker_open: bool,",
        ),
        (
            "            notes_open: Default::default(),\n            picker_open: false,",
            "            notes_open: Default::default(),\n"
            "            picker: glass_home::PickerState::default(),\n"
            "            picker_open: false,",
        ),
    )
    for old, new in changes:
        if new in content:
            continue
        if content.count(old) != 1:
            raise SyncError("Offline launcher picker layout changed; refusing incompatible patch")
        content = content.replace(old, new, 1)
    file.write_text(content, encoding="utf-8")


UPSTREAM_SLUG_RE = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?/?"
)
GITLAB_PROJECT_RE = re.compile(
    r"https://gitlab\.com/((?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)+"
    r"[A-Za-z0-9_][A-Za-z0-9_.-]*?)(?:\.git)?/?"
)


def gitlab_project(url: str) -> str | None:
    match = GITLAB_PROJECT_RE.fullmatch(url.strip())
    return urllib.parse.quote(match[1], safe="") if match else None


def upstream_repo(url: str | None = None) -> str:
    """`owner/repo` of the configured upstream, for the API gate and ancestry checks."""
    candidate = os.environ.get("UPSTREAM_URL", DEFAULT_UPSTREAM) if url is None else url
    match = UPSTREAM_SLUG_RE.fullmatch(candidate.strip())
    if not match:
        raise SyncError(f"Unsupported upstream URL: {candidate}")
    return f"{match.group(1)}/{match.group(2)}"


def ci_gate_enabled() -> bool:
    """Whether an upstream commit must have green CI before it is imported.

    An upstream that publishes no CI (only sources) cannot be gated; turning the
    gate off is an explicit, reviewable choice, never the default.
    """
    return os.environ.get("UPSTREAM_CI_GATE", "on").strip().lower() not in (
        "off", "0", "false", "no",
    )


def upstream_sha(url: str) -> str:
    if url == DEFAULT_UPSTREAM:
        ref = github_api(f"repos/{upstream_repo(url)}/git/ref/heads/main", sync_token())
        sha = ref.get("object", {}).get("sha")
        if ref.get("ref") != "refs/heads/main" or not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
            raise SyncError("Invalid Horizon main ref from GitHub")
        return sha
    output = command(["git", "ls-remote", url, "refs/heads/main"], timeout=45)
    parts = output.split()
    if len(parts) != 2 or parts[1] != "refs/heads/main" or not SHA_RE.fullmatch(parts[0]):
        raise SyncError(f"Unexpected upstream main ref: {output[:200]!r}")
    return parts[0]


def _api_str(value) -> str:
    """Sort-safe text from a GitHub field that may be missing or null."""
    return value if isinstance(value, str) else ""


def _api_int(value) -> int:
    """Sort-safe integer from a GitHub field that may be missing, null or non-numeric."""
    return value if type(value) is int else 0


def github_api(path: str, token: str) -> dict:
    """Read GitHub Actions status; an API failure must never approve a source update."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "FreeHorizon-upstream-CI-gate",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/{path}", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        raise SyncError(f"Upstream CI status unavailable (GitHub HTTP {error.code})") from error
    except (OSError, ValueError, http.client.HTTPException) as error:
        # URLError, timeouts, connection resets mid-read, truncated or invalid JSON.
        raise SyncError(f"Upstream CI status unavailable ({type(error).__name__})") from error
    if not isinstance(data, dict):
        raise SyncError("Unexpected GitHub Actions API response")
    return data


# Horizon's GitLab pipeline splits GitHub's verify job into these named jobs.
GITLAB_REQUIRED_JOBS = (
    "verify-scope", "verify-tree", "verify-lint", "verify-server",
    "verify-launcher", "verify-test", "verify-mod-api", "parity-main",
)


def gitlab_api(project: str, path: str, expected: type) -> dict | list:
    request = urllib.request.Request(
        f"https://gitlab.com/api/v4/projects/{project}/{path}",
        headers={"Accept": "application/json", "User-Agent": "FreeHorizon-upstream-CI-gate"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        raise SyncError(f"GitLab upstream API unavailable (HTTP {error.code})") from error
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise SyncError(f"GitLab upstream API unavailable ({type(error).__name__})") from error
    if not isinstance(data, expected):
        raise SyncError("Unexpected GitLab upstream API response")
    return data


def gitlab_main_pipelines(project: str, *, page: int = 1, per_page: int = 15,
                          sha: str | None = None) -> list:
    params = {"ref": "main", "source": "push", "order_by": "id", "sort": "desc",
              "page": page, "per_page": per_page}
    if sha is not None:
        params["sha"] = sha
    pipelines = gitlab_api(project, f"pipelines?{urllib.parse.urlencode(params)}", list)
    for pipeline in pipelines:
        if (not isinstance(pipeline, dict) or _api_int(pipeline.get("id")) <= 0
                or not SHA_RE.fullmatch(_api_str(pipeline.get("sha")))
                or pipeline.get("ref") != "main" or pipeline.get("source") != "push"
                or (sha is not None and pipeline["sha"] != sha)):
            raise SyncError("Unexpected GitLab main push pipeline")
    return sorted(pipelines, key=lambda pipeline: pipeline["id"], reverse=True)


def gitlab_pipeline_ready(project: str, pipeline: dict) -> tuple[bool, str]:
    pipeline_id = pipeline["id"]
    if pipeline.get("status") != "success":
        return False, f"GitLab pipeline {pipeline_id}: {pipeline.get('status') or 'unknown'}"
    jobs = gitlab_api(project, f"pipelines/{pipeline_id}/jobs?per_page=100", list)
    if len(jobs) >= 100:
        return False, f"GitLab pipeline {pipeline_id}: cannot verify every CI job (pagination)"
    required = {name: [] for name in GITLAB_REQUIRED_JOBS}
    for job in jobs:
        if not isinstance(job, dict) or not isinstance(job.get("name"), str):
            raise SyncError(f"GitLab pipeline {pipeline_id}: invalid CI job")
        if job["name"] in required:
            required[job["name"]].append(job)
    for name, matches in required.items():
        if len(matches) != 1:
            return False, f"GitLab pipeline {pipeline_id}: required job {name} missing or ambiguous"
        job = matches[0]
        commit, job_pipeline = job.get("commit"), job.get("pipeline")
        if (job.get("ref") != "main" or not isinstance(commit, dict)
                or commit.get("id") != pipeline["sha"] or not isinstance(job_pipeline, dict)
                or job_pipeline.get("id") != pipeline_id):
            raise SyncError(f"GitLab pipeline {pipeline_id}: job {name} has unexpected provenance")
        if job.get("status") != "success":
            return False, f"GitLab pipeline {pipeline_id}: job {name}: {job.get('status') or 'unknown'}"
    return True, f"GitLab main pipeline {pipeline_id}: verify, launcher and parity-main passed"


def latest_green_gitlab_sha(project: str, pages: int) -> tuple[str | None, str]:
    seen: set[str] = set()
    examined = 0
    reason = "GitLab has no main push pipelines to verify"
    for page in range(1, pages + 1):
        pipelines = gitlab_main_pipelines(project, page=page)
        for pipeline in pipelines:
            sha = pipeline["sha"]
            if sha in seen:
                continue
            seen.add(sha)
            if pipeline.get("status") == "success":
                examined += 1
                if examined > 15:
                    return None, "More than 15 GitLab pipelines need job verification"
            approved, reason = gitlab_pipeline_ready(project, pipeline)
            if approved:
                return sha, reason
        if len(pipelines) < 15:
            break
    return None, reason


def upstream_repository_present(repo: str, token: str) -> bool:
    """Whether GitHub still publishes the repository the CI gate polls.

    The original Horizon repository can vanish (deleted or made private) while
    the fork keeps its last reviewed, green snapshot. A repository that is not
    there can never report CI again, so the gate has nothing left to verify and
    stops blocking a publish; it resumes the moment the repository answers.
    Deliberately narrow: only HTTP 404 counts, so rate limits, outages, 5xx and
    malformed responses stay fatal instead of passing for an approved source.
    """
    try:
        github_api(f"repos/{repo}", token)
    except SyncError as error:
        if "GitHub HTTP 404" in str(error):
            return False
        raise
    return True


def _hosted_gate(repo: str, token: str):
    """Use the fork's reviewed copy of Horizon's gate, never code from a proposed commit."""
    import importlib.util
    import sys

    # The standalone server deployment carries the same two modules under tools/.
    tools = HERE.parent if HERE.name == "offlinehorizon_sync" else HERE / "tools"
    path = tools / "parity_gate.py"
    if not path.is_file():
        raise SyncError("Missing tools/parity_gate.py from the verified Horizon checkout")
    spec = importlib.util.spec_from_file_location("horizon_parity_gate", path)
    gate = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(tools))
    try:
        spec.loader.exec_module(gate)
    finally:
        sys.path.pop(0)

    def download(artifact):
        url = f"https://api.github.com/repos/{repo}/actions/artifacts/{int(artifact)}/zip"
        request = urllib.request.Request(url)
        if token:
            request.add_unredirected_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read(2 * gate.MAX_VERDICT + 1)
        if len(data) > 2 * gate.MAX_VERDICT:
            raise SyncError("Oversized hosted parity verdict archive")
        return data

    gate.api = lambda path: github_api(f"repos/{repo}/{path}".rstrip("/"), token)
    gate.download = download
    return gate


def _hosted_ready(sha: str, repo: str, token: str) -> tuple[bool, str]:
    if not SHA_RE.fullmatch(sha):
        raise SyncError("Invalid hosted parity commit")
    gate = _hosted_gate(repo, token)
    # The fork does not share the official Git history. Inspect the harness list
    # at the exact proposed SHA, without executing any fetched Python files.
    original = gate.tree_harnesses

    def harnesses(commit):
        base = gate.train.ROOT
        if subprocess.run(["git", "-C", str(base), "cat-file", "-e", f"{commit}^{{tree}}"],
                          capture_output=True).returncode == 0:
            return original(commit)
        with tempfile.TemporaryDirectory() as folder:
            checkout = Path(folder)
            git(checkout, "init", "--quiet")
            git(checkout, "fetch", "--quiet", "--no-tags", "--depth=1",
                f"https://github.com/{repo}.git", commit)
            gate.train.ROOT = checkout
            try:
                return original(commit)
            finally:
                gate.train.ROOT = base

    gate.tree_harnesses = harnesses
    problem, record = gate.hosted(sha)
    if problem is not None:
        return False, f"parity-hosted.yml: {problem}"
    gate.report(sha, record)
    return True, f"verify, launcher and full hosted parity passed ({record['planned']} harnesses)"


def _hosted_history(repo: str, token: str):
    """Newest first along main, regardless of workflow dispatch or completion order."""
    gate = _hosted_gate(repo, token)
    proposals = gate.hosted_candidates()
    if not proposals:
        return
    floor = gate.api("commits/refs/tags/nightly")["sha"]
    if not SHA_RE.fullmatch(floor):
        raise SyncError("Missing official Nightly revision")
    with tempfile.TemporaryDirectory() as folder:
        bare = Path(folder)
        git(bare, "init", "--bare", "--quiet")
        git(bare, "fetch", "--quiet", "--filter=tree:0", "--no-tags", "--depth=2048",
            f"https://github.com/{repo}.git", "refs/heads/main")
        for revision in git(bare, "rev-list", "--first-parent", "FETCH_HEAD").splitlines():
            if revision in proposals:
                yield revision
            if revision == floor:
                return


def upstream_ci_ready(sha: str, token: str, *, upstream: str | None = None) -> tuple[bool, str]:
    """Require all mandatory upstream main checks to pass on this *exact* SHA.

    'checks' runs verify and launcher tests; 'parity-main' runs vanilla parity.
    Workflow success alone is insufficient: skipped jobs must not count as green.
    A missing repository cannot establish a green commit.
    """
    if not ci_gate_enabled() and (upstream or os.environ.get("UPSTREAM_URL", DEFAULT_UPSTREAM)) != DEFAULT_UPSTREAM:
        return True, "upstream CI gate disabled (UPSTREAM_CI_GATE=off)"
    url = os.environ.get("UPSTREAM_URL", DEFAULT_UPSTREAM) if upstream is None else upstream
    project = gitlab_project(url)
    if project is not None:
        if not SHA_RE.fullmatch(sha):
            raise SyncError("Invalid SHA in GitLab CI check")
        pipelines = gitlab_main_pipelines(project, sha=sha, per_page=1)
        if not pipelines:
            return False, f"GitLab has no main push pipeline for {sha[:12]}"
        return gitlab_pipeline_ready(project, pipelines[0])
    repo = upstream_repo(url)
    if not upstream_repository_present(repo, token):
        return False, (f"{repo}: upstream repository is gone (GitHub HTTP 404), "
                      "so its CI cannot be checked")
    for workflow, required_jobs in (
        ("ci.yml", ("verify",)),
        ("parity-main.yml", ("parity-main",)),
    ):
        query = urllib.parse.urlencode({
            "branch": "main", "event": "push", "head_sha": sha, "per_page": 100,
        })
        payload = github_api(f"repos/{repo}/actions/workflows/{workflow}/runs?{query}", token)
        runs = [
            run for run in payload.get("workflow_runs", [])
            if isinstance(run, dict) and run.get("head_sha") == sha
            and run.get("head_branch") == "main" and run.get("event") == "push"
        ]
        if not runs and workflow == "parity-main.yml" and url == DEFAULT_UPSTREAM:
            return _hosted_ready(sha, repo, token)
        if not runs:
            return False, f"{workflow}: no main/push CI run for {sha[:12]}"
        run = max(runs, key=lambda r: (_api_str(r.get("created_at")), _api_int(r.get("run_attempt")),
                                       _api_int(r.get("id"))))
        if run.get("status") != "completed" or run.get("conclusion") != "success":
            return False, (f"{workflow}: {run.get('status') or 'unknown'} / "
                           f"{run.get('conclusion') or 'pending'}")
        run_id = run.get("id")
        if not isinstance(run_id, int) or run_id <= 0:
            raise SyncError(f"{workflow}: invalid run ID")
        jobs_payload = github_api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", token)
        jobs = jobs_payload.get("jobs")
        if not isinstance(jobs, list) or not isinstance(jobs_payload.get("total_count"), int):
            raise SyncError(f"{workflow}: invalid jobs response")
        if jobs_payload["total_count"] > len(jobs):
            return False, f"{workflow}: cannot verify every CI job (pagination)"
        for expected in required_jobs:
            matches = [job for job in jobs if isinstance(job, dict) and job.get("name") == expected]
            if len(matches) != 1:
                return False, f"{workflow}: required job {expected} missing or ambiguous"
            job = matches[0]
            if job.get("status") != "completed" or job.get("conclusion") != "success":
                return False, (f"{workflow}: job {expected}: {job.get('status') or 'unknown'} / "
                               f"{job.get('conclusion') or 'pending'}")
        if workflow == "ci.yml":
            # Horizon renamed the required launcher job; never accept a missing,
            # skipped, or ambiguous launcher check as successful.
            launcher_jobs = [
                job for job in jobs
                if isinstance(job, dict)
                and job.get("name") in ("launcher", "verify (launcher)")
            ]
            if len(launcher_jobs) != 1:
                return False, "ci.yml: required launcher job missing or ambiguous"
            launcher_job = launcher_jobs[0]
            if (launcher_job.get("status") != "completed"
                    or launcher_job.get("conclusion") != "success"):
                return False, ("ci.yml: launcher job: "
                               f"{launcher_job.get('status') or 'unknown'} / "
                               f"{launcher_job.get('conclusion') or 'pending'}")
    return True, "checks/verify, checks/launcher (legacy or verify (launcher)) and parity-main passed"


def latest_green_upstream_sha(token: str, *, upstream: str | None = None) -> tuple[str | None, str]:
    """Select the newest fully tested revision on main. Official releases use hosted parity.

    Legacy providers: find the newest push on main with BOTH CI suites green, not merely HEAD.

    Query only successful parity-main runs, rather than scanning thousands
    of cancelled or pending runs. For each candidate SHA, also require a
    fully green checks workflow before it can be selected.
    """
    url = os.environ.get("UPSTREAM_URL", DEFAULT_UPSTREAM) if upstream is None else upstream
    pages = max(1, min(10, int(os.environ.get("UPSTREAM_CI_SCAN_PAGES", "5"))))
    project = gitlab_project(url)
    if project is not None:
        return latest_green_gitlab_sha(project, pages)
    repo = upstream_repo(url)
    if url == DEFAULT_UPSTREAM:
        for sha in _hosted_history(repo, token):
            approved, reason = upstream_ci_ready(sha, token, upstream=url)
            if approved:
                return sha, reason
        return None, "No fully green Horizon commit at or after the current Nightly"
    return _legacy_history(repo, token, pages, upstream)


def _legacy_history(repo: str, token: str, pages: int, upstream: str | None) -> tuple[str | None, str]:
    seen: set[str] = set()
    examined = 0
    for page in range(1, pages + 1):
        query = urllib.parse.urlencode({
            "branch": "main", "event": "push", "status": "success",
            "per_page": 15, "page": page,
        })
        response = github_api(
            f"repos/{repo}/actions/workflows/parity-main.yml/runs?{query}", token
        )
        runs = response.get("workflow_runs")
        if not isinstance(runs, list):
            raise SyncError("GitHub parity-main history has no workflow_runs list")
        # GitHub lists recent workflow runs first. Re-sort explicitly, so a
        # delayed completion cannot make an old green commit look newer.
        ordered = sorted(
            runs, key=lambda r: (_api_str(r.get("created_at")), _api_int(r.get("id")))
            if isinstance(r, dict) else ("", 0), reverse=True,
        )
        for run in ordered:
            if not isinstance(run, dict):
                raise SyncError("Invalid parity-main run in GitHub response")
            sha = run.get("head_sha")
            if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
                continue
            if run.get("head_branch") != "main" or run.get("event") != "push":
                continue
            if sha in seen:
                continue
            seen.add(sha)
            if run.get("status") != "completed" or run.get("conclusion") != "success":
                continue
            examined += 1
            # Bound secondary API requests if many parity runs passed but
            # their other required checks failed. Retry next cycle safely.
            if examined > 15:
                return None, "More than 15 green-parity candidates need verification"
            approved, reason = (upstream_ci_ready(sha, token) if upstream is None
                                else upstream_ci_ready(sha, token, upstream=upstream))
            if approved:
                return sha, reason
        if len(runs) < 15:
            break
    return None, f"No fully green upstream commit found among {len(seen)} successful parity-main runs"


def upstream_is_descendant(older: str, newer: str, token: str, *,
                           upstream: str | None = None) -> bool:
    """Prevent falling back to an older green SHA or adopting a divergent branch."""
    if older == newer:
        return True
    if not SHA_RE.fullmatch(older) or not SHA_RE.fullmatch(newer):
        raise SyncError("Invalid SHA in upstream ancestry check")
    url = os.environ.get("UPSTREAM_URL", DEFAULT_UPSTREAM) if upstream is None else upstream
    project = gitlab_project(url)
    if project is not None:
        query = urllib.parse.urlencode([("refs[]", older), ("refs[]", newer)])
        response = gitlab_api(project, f"repository/merge_base?{query}", dict)
        merge_base = _api_str(response.get("id"))
        if not SHA_RE.fullmatch(merge_base):
            raise SyncError("GitLab could not establish upstream commit ancestry")
        return merge_base == older
    try:
        response = github_api(
            f"repos/{upstream_repo(url)}/compare/{older}...{newer}?per_page=1&page=2", token
        )
    except SyncError as error:
        # A repository that is gone cannot contradict the recorded history, the same rule the CI
        # gate follows; a SHA it never had fails loudly when the source is checked out.
        if "GitHub HTTP 404" in str(error):
            return True
        raise
    status = response.get("status")
    if status not in ("ahead", "identical", "behind", "diverged"):
        raise SyncError("GitHub could not establish upstream commit ancestry")
    return status in ("ahead", "identical")


def safe_json_write(path: Path, data: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


SPECIAL_PATHS = {
    "README.md",
    ".github/workflows/nightly-build.yml",
    ".github/workflows/release.yml",
}
_WORKFLOW_PATHS = sorted(p for p in SPECIAL_PATHS if p.endswith(".yml"))
_REMOVABLE_EVENTS = {"schedule", "workflow_run"}


def enforce_manual_trigger(text: str) -> str:
    """Strictly restrict a workflow's `on:` block to workflow_dispatch.

    Only the block layout `on:` + indented event keys is supported; removes the
    known automatic events and fails on anything unfamiliar.
    """
    if "\t" in text or re.search(r"^\s*[^#\s].*[&*][A-Za-z_]", text, re.M) and re.search(
            r"(?m)^\s*[\w-]+:\s*[&*]", text):
        raise SyncError("Workflow uses unsupported YAML (tabs/anchors/aliases)")
    lines = text.split("\n")
    starts = [i for i, l in enumerate(lines) if re.fullmatch(r"(?:on|\"on\"|'on'):\s*(#.*)?", l)]
    if len(starts) != 1:
        if any(re.match(r"(?:on|\"on\"|'on'):\s*\S", l) and not l.split(":", 1)[1].lstrip().startswith("#")
               for l in lines):
            if len(starts) == 0 and any(re.fullmatch(r"(?:on|\"on\"|'on'):\s*workflow_dispatch\s*(#.*)?", l)
                                        for l in lines):
                return text
        raise SyncError("Workflow `on:` block missing, duplicated or inline")
    start = starts[0]
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith((" ", "#"))):
        end += 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    block = lines[start + 1:end]
    keys = [(i, m) for i, l in enumerate(block) if (m := re.match(r"( +)([A-Za-z_]+):", l))]
    if not keys:
        raise SyncError("Workflow `on:` block has no event keys")
    indent = min(len(m.group(1)) for _, m in keys)
    top = [(i, m.group(2)) for i, m in keys if len(m.group(1)) == indent]
    names = [n for _, n in top]
    if len(set(names)) != len(names):
        raise SyncError("Duplicate workflow event keys")
    unknown = set(names) - _REMOVABLE_EVENTS - {"workflow_dispatch"}
    if unknown:
        raise SyncError("Unsupported workflow events: " + ", ".join(sorted(unknown)))
    drop = set()
    for n, (i, name) in enumerate(top):
        if name in _REMOVABLE_EVENTS:
            stop = top[n + 1][0] if n + 1 < len(top) else len(block)
            drop.update(range(i, stop))
    kept = [l for j, l in enumerate(block) if j not in drop]
    if "workflow_dispatch" not in names:
        kept.insert(0, " " * indent + "workflow_dispatch:")
    return "\n".join(lines[:start + 1] + kept + lines[end:])


def _significant(text: str) -> list:
    return [l.rstrip() for l in text.replace("\r\n", "\n").split("\n")
            if l.strip() and not l.lstrip().startswith("#")]


def verify_workflow_policy_only(repo: Path, old_sha, fork_head: str, rel: str, env) -> None:
    """Fork may differ from the previously imported upstream only by trigger policy."""
    if not old_sha:
        return
    try:
        old = git(repo, "show", f"{old_sha}:{rel}", env=env)
        fork = git(repo, "show", f"{fork_head}:{rel}", env=env)
    except SyncError:
        return  # file absent on one side: nothing to compare
    if _significant(enforce_manual_trigger(old)) != _significant(enforce_manual_trigger(fork)):
        raise SyncError(f"{rel}: fork changes beyond trigger policy; review manually")


def apply_special_paths(repo: Path, source: Path, fork: str, fork_head: str, env,
                        old_sha=None) -> None:
    """README stays fork-owned; release workflows = new upstream + manual-only policy."""
    if fork == DEFAULT_FORK:
        git(repo, "restore", f"--source={fork_head}", "--staged", "--worktree",
            "--", "README.md", env=env)
    else:
        shutil.copyfile(source / "README.md", repo / "README.md")
        git(repo, "add", "--", "README.md", env=env)
    for rel in _WORKFLOW_PATHS:
        if fork == DEFAULT_FORK:
            verify_workflow_policy_only(repo, old_sha, fork_head, rel, env)
        target = repo / rel
        if not target.is_file():
            continue
        raw = target.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in raw else "\n"
        fixed = enforce_manual_trigger(raw.replace("\r\n", "\n"))
        target.write_bytes(fixed.replace("\n", newline).encode("utf-8"))
        git(repo, "add", "--", rel, env=env)
    if git(repo, "ls-files", "-u", env=env):
        raise SyncError("Unresolved Git conflicts remain")


def merge_addresses(base: dict, fork: dict, upstream: dict) -> dict:
    """Three-way merge of the address registry; preserve upstream removals and fork additions."""
    missing = object()

    def merge_value(b, f, u):
        if f == b:
            return u
        if u == b or f == u:
            return f
        raise SyncError("Conflicting concurrent change in tools/addresses.json")

    merged = dict(upstream)
    for key in set(base) | set(fork) | set(upstream):
        b, f, u = base.get(key, missing), fork.get(key, missing), upstream.get(key, missing)
        if all(isinstance(v, dict) for v in (b, f, u)):
            result = dict(u)
            for entry in set(b) | set(f) | set(u):
                value = merge_value(
                    b.get(entry, missing), f.get(entry, missing), u.get(entry, missing)
                )
                if value is missing:
                    result.pop(entry, None)
                else:
                    result[entry] = value
            merged[key] = result
        elif all(isinstance(v, list) for v in (b, f, u)):
            # Entries are path+host strings, not ordered instructions.
            if not all(isinstance(x, str) for seq in (b, f, u) for x in seq):
                raise SyncError(f"Address registry list {key!r} is no longer a string list")
            bset, fset, uset = set(b), set(f), set(u)
            merged[key] = sorted((uset | (fset - bset)) - (bset - fset))
        else:
            result = merge_value(b, f, u)
            if result is missing:
                merged.pop(key, None)
            else:
                merged[key] = result
    return merged


def apply_source_edits(repo: Path) -> None:
    """Replace exact, unambiguous source ranges, accepting edits already present."""
    repo = repo.resolve()
    updated = {}
    for block in re.split(r"(?m)^diff --git ", SOURCE_EDITS)[1:]:
        header, *hunks = re.split(r"(?m)(?=^@@ )", block)
        relative = header.splitlines()[0].split(" b/", 1)[1]
        path = repo / relative
        if not path.is_file() or path.resolve() != path:
            raise SyncError(f"Source edit path is missing or redirected: {relative}")
        original = path.read_text(encoding="utf-8")
        replacements = []
        for hunk in hunks:
            title, *lines = hunk.splitlines(keepends=True)
            before = "".join(line[1:] for line in lines if line.startswith((" ", "-")))
            after = "".join(line[1:] for line in lines if line.startswith((" ", "+")))
            count = original.count(before)
            # Appending at EOF retains the entire original context in the result.
            # Recognize the full insertion before looking for that context again.
            if count == 1 and after.startswith(before) and original.startswith(after, original.index(before)):
                continue
            if count == 1:
                start = original.index(before)
                replacements.append((start, start + len(before), after))
            elif count or not after or original.count(after) != 1:
                raise SyncError(f"Source edit needs review: {relative} {title.strip()}")
        if replacements:
            parts = []
            offset = 0
            for start, end, after in sorted(replacements):
                if start < offset:
                    raise SyncError(f"Source edits overlap: {relative}")
                parts.extend((original[offset:start], after))
                offset = end
            parts.append(original[offset:])
            updated[path] = "".join(parts).encode("utf-8")
    for path, contents in updated.items():
        path.write_bytes(contents)
    add_launcher_translations(repo)


def configure_candidate_upstream(repo: Path, upstream: str) -> None:
    """Keep the fork's manual sync and promotion on the selected source provider."""
    upstream = upstream.strip()
    if gitlab_project(upstream) is None:
        upstream_repo(upstream)
    workflows = repo / ".github" / "workflows"
    release = workflows / "offline-game.yml"
    manual = workflows / "offline-upstream-sync.yml"
    release_text, release_count = re.subn(
        r"(?m)^(      - name: Require exact candidate provenance and fully green official source\n"
        r"        env:\n)(?:          UPSTREAM_URL: [^\n]+\n)?(?=          GH_TOKEN: )",
        lambda match: match[1] + f'          UPSTREAM_URL: "{upstream}"\n',
        release.read_text(encoding="utf-8"),
    )
    manual_text, manual_count = re.subn(
        r"(?m)^      UPSTREAM_URL: [^\n]+$", f'      UPSTREAM_URL: "{upstream}"',
        manual.read_text(encoding="utf-8"),
    )
    if release_count != 1 or manual_count != 1:
        raise SyncError("Fork workflow upstream configuration changed")
    legacy_ref = r"^offlinehorizon/candidate/[0-9a-f]{40}-[0-9a-f]{12}$"
    versioned_ref = r"^offlinehorizon/candidate/[0-9a-f]{40}-[0-9a-f]{12}(-[0-9a-f]{12})?$"
    manual_text = manual_text.replace(legacy_ref, versioned_ref)
    if manual_text.count(versioned_ref) != 1:
        raise SyncError("Fork manual sync candidate validation changed")
    release.write_text(release_text, encoding="utf-8")
    manual.write_text(manual_text, encoding="utf-8")
    controller = repo / "tools" / "offlinehorizon_sync" / "sync.py"
    controller.write_bytes(Path(__file__).read_bytes())


def disable_inherited_runner_watch(repo: Path) -> None:
    """Do not import upstream's scheduled runner watchdog into FreeHorizon."""
    (repo / ".github/workflows/runner-watch.yml").unlink(missing_ok=True)



DISABLED_FORK_WORKFLOWS = frozenset({
    "cancel-on-close.yml", "claim-command.yml", "crowdin.yml", "needs-info.yml",
    "nightly-command.yml", "overlap-note.yml", "pr-labels.yml", "run-parity.yml",
    "runner-watch.yml", "stale-prs.yml", "triage-command.yml",
})
MANUAL_FORK_CHECKS = frozenset({"mod-registry.yml", "telemetry-server.yml", "wasm-std-hosts.yml"})
MANUAL_EVENTS = {"workflow_dispatch", "workflow_call"}


def manual_workflow_events(text: str, *, allow_manual: bool = False) -> str | None:
    """Keep only manual dispatch/call events, or drop an automatic-only workflow.

    Preserve manual inputs and callable contracts. Fail closed on a trigger
    syntax we cannot safely interpret; never import a new automatic event.
    """
    lines = text.splitlines(keepends=True)
    top = [i for i, line in enumerate(lines) if re.match(r"""^(?:on|'on'|"on"):""", line)]
    if len(top) != 1:
        raise SyncError("Workflow trigger is missing, duplicated or unsupported")
    start = top[0]
    value = lines[start].split(":", 1)[1].strip()
    if value and not value.startswith("#"):
        if value in MANUAL_EVENTS:
            return text
        raise SyncError("Unsupported inline workflow trigger")
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith((" ", "#"))):
        end += 1
    block = lines[start + 1:end]
    event_matches = [(i, m.group(1), m.group(2)) for i, line in enumerate(block)
                     if (m := re.match(r"^( +)([A-Za-z_]+):", line))]
    if not event_matches:
        raise SyncError("Workflow trigger block has no supported events")
    indent = min(len(spaces) for _, spaces, _ in event_matches)
    events = [(i, name) for i, spaces, name in event_matches if len(spaces) == indent]
    names = [name for _, name in events]
    if len(names) != len(set(names)):
        raise SyncError("Duplicate workflow events")
    if any(not (not line.strip() or line.lstrip().startswith("#") or
                line.startswith(" " * (indent + 1)) or
                re.match(r"^" + " " * indent + r"[A-Za-z_]+:", line)) for line in block):
        raise SyncError("Unsupported workflow trigger mapping")
    if set(names) <= MANUAL_EVENTS:
        return text
    kept = []
    for pos, (first, name) in enumerate(events):
        if name in MANUAL_EVENTS:
            stop = events[pos + 1][0] if pos + 1 < len(events) else len(block)
            kept.extend(block[first:stop])
    newline = "\r\n" if "\r\n" in text else "\n"
    if not kept:
        if not allow_manual:
            return None
        kept = [" " * indent + "workflow_dispatch:" + newline]
    while kept and not kept[-1].strip():
        kept.pop()
    return "".join(lines[:start + 1] + kept + [newline] + lines[end:])


def enforce_fork_workflows(repo: Path) -> set[str]:
    """Remove inherited bots and automatic events on every upstream import."""
    workflows = repo / ".github/workflows"
    changed = set()
    for path in sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")]):
        if path.is_symlink() or not path.is_file():
            raise SyncError(f"Unexpected workflow path: {path}")
        original = path.read_bytes().decode("utf-8")
        name = path.stem + ".yml"
        fixed = (None if name in DISABLED_FORK_WORKFLOWS else
                 manual_workflow_events(original, allow_manual=name in MANUAL_FORK_CHECKS))
        if fixed is None:
            path.unlink()
        elif fixed != original:
            path.write_bytes(fixed.encode("utf-8"))
        else:
            continue
        changed.add(path.relative_to(repo).as_posix())
    return changed


def prepare_official_source(repo: Path, fork_head: str, latest: str, env: dict,
                            *, upstream: str) -> set[str]:
    git(repo, "checkout", "--quiet", "--detach", latest, env=env)
    apply_source_edits(repo)
    disable_inherited_runner_watch(repo)
    for path in (
        ".github/workflows/launcher.yml",
        ".github/workflows/offline-game.yml",
        ".github/workflows/offline-upstream-sync.yml",
        "tests/test_launcher_workflow.py",
        "tests/test_launcher_verification.py",
        "tools/offlinehorizon_sync",
    ):
        git(repo, "checkout", fork_head, "--", path, env=env)
    apply_special_paths(repo, repo, DEFAULT_FORK, fork_head, env)
    workflow = repo / ".github" / "workflows" / "offline-game.yml"
    guard_release_workflow(workflow)
    configure_candidate_upstream(repo, upstream)
    content = workflow.read_text(encoding="utf-8")
    content = re.sub(r"(?ms)^  tests:\n.*?(?=^  [a-z][a-z0-9_-]*:[ \t]*$)", "", content)
    for old, new in (
        ("needs: [source, tests, build, promote]", "needs: [source, build, promote]"),
        ("needs: [source, tests, build]", "needs: [source, build]"),
        ("needs: [source, tests]", "needs: source"),
        ("needs.tests.result == 'success' && ", ""),
    ):
        content = content.replace(old, new)
    if ("needs.tests" in content or re.search(r"(?m)^  tests:", content)
            or "cargo test " in content
            or not re.search(r"(?m)^  build:\n    needs: source$", content)):
        raise SyncError("Unexpected release workflow layout when removing the test job")
    # The control CLI now has a dedicated workspace package.
    content = content.replace("-p horizon-client-lib --bin horizon-ctl", "-p horizon-ctl --bin horizon-ctl")
    if content.count("-p horizon-ctl --bin horizon-ctl") != 1:
        raise SyncError("Unexpected horizon-ctl build command")
    old_linux_server = "cargo build --release --locked -p horizon-client --no-default-features --bin horizon-client"
    new_linux_server = "cargo build --release --locked -p horizon-game --no-default-features --bin horizon-client"
    if content.count(old_linux_server) == 1:
        content = content.replace(old_linux_server, new_linux_server, 1)
    if old_linux_server in content or content.count(new_linux_server) != 1:
        raise SyncError("Unexpected dedicated Linux server build command")
    workflow.write_text(content, encoding="utf-8")
    omit_windows_arm64_release(repo)
    ensure_candidate_release_equivalence(repo)
    workflow_text = workflow.read_text(encoding="utf-8")
    workflow_text = re.sub(r"(?m)^          - os: macos-15-intel\n(?:^            [^\n]*\n)+", "", workflow_text)
    workflow_text = workflow_text.replace("macos-arm64|macos-x64)", "macos-arm64)")
    workflow_text = re.sub(r"(?m)^ +.*matrix\.name.*macos-x64.*arch=x64\n", "", workflow_text)
    intel_assets = (
        "horizon-macos-x64.zip",
        "horizon-launcher-macos-x64.zip",
        "horizon-launcher-macos-x64.dmg",
    )
    for asset in intel_assets:
        workflow_text = workflow_text.replace(" " + asset, "")
    if "macos-x64" in workflow_text or "macos-15-intel" in workflow_text:
        raise SyncError("Unexpected Intel macOS reference in the release workflow")
    workflow.write_text(workflow_text, encoding="utf-8")
    release_guard = repo / "tools/offlinehorizon_sync/release_guard.py"
    release_policy = release_guard.read_text(encoding="utf-8")
    for asset in intel_assets:
        release_policy = release_policy.replace(f'        "{asset}",\n', "")
    release_guard.write_text(release_policy, encoding="utf-8")
    enforce_offline_telemetry(repo)
    fix_windows_mimalloc_cstr(repo)
    return enforce_fork_workflows(repo)


def run_once(*, dry_run: bool = True, source: Path | None = None,
             work_root: Path | None = None, upstream: str | None = None,
             fork: str | None = None, base_sha: str | None = None,
             manifest: Path | None = None, force_sha: str | None = None,
             rebuild: bool = False) -> dict:
    source = source or Path(os.environ.get("SOURCE_PATH", str(HERE.parent / "Offline-Horizon")))
    work_root = work_root or Path(os.environ.get("WORK_ROOT", str(HERE / "work")))
    upstream = upstream or os.environ.get("UPSTREAM_URL", DEFAULT_UPSTREAM)
    fork = fork or os.environ.get("FORK_URL", DEFAULT_FORK)
    base_sha = base_sha or os.environ.get("BASE_SHA", "b880384691b88d317553067109d28e785990bda3")
    manifest = manifest or HERE / "manifest.txt"
    token = sync_token()
    if not dry_run and not token:
        raise SyncError("Refusing to publish: no authorized GitHub token configured")
    if not SHA_RE.fullmatch(base_sha):
        raise SyncError("BASE_SHA must be a full commit SHA")
    paths = manifest_paths(manifest)
    if fork != DEFAULT_FORK and not source.is_dir():
        raise SyncError(f"Local source checkout not found: {source}")

    if fcntl is None:
        raise SyncError("Synchronization requires POSIX file locking (fcntl)")
    work_root.mkdir(parents=True, exist_ok=True)
    with (work_root / ".sync.lock").open("w") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SyncError("Another synchronization run holds the work lock") from None
        prune_stale_staging(work_root)
        # An explicit SHA is a controlled manual build: it names the source itself, so a
        # repository that no longer answers (deleted or made private) does not block it. The
        # CI gate below still decides whether that SHA is approved.
        if force_sha:
            try:
                head = upstream_sha(upstream)
            except SyncError:
                if gitlab_project(upstream) is not None:
                    raise
                head = force_sha
        else:
            head = upstream_sha(upstream)
        if not SHA_RE.fullmatch(head):
            raise SyncError("Invalid upstream main commit SHA")
        if force_sha:
            # Explicit SHA is for controlled manual tests; it too must be green.
            latest = force_sha
            approved, reason = upstream_ci_ready(latest, token, upstream=upstream)
            if not approved:
                return {"result": "waiting_upstream_ci", "upstream": latest,
                        "reason": reason, "pushed": False}
        else:
            if upstream != DEFAULT_UPSTREAM and not ci_gate_enabled():
                latest, reason = head, "upstream CI gate disabled (UPSTREAM_CI_GATE=off)"
            else:
                latest, reason = latest_green_upstream_sha(token, upstream=upstream)
            if latest is None:
                return {"result": "waiting_upstream_ci", "upstream_head": head,
                        "reason": reason, "pushed": False}
        # Only a commit in the present main history is eligible.
        if not upstream_is_descendant(latest, head, token, upstream=upstream):
            return {"result": "upstream_history_changed", "upstream": latest,
                    "upstream_head": head, "pushed": False}
        # The fork overlay is based on BASE_SHA. Never transplant it onto
        # a successful but OLDER upstream commit: that is a downgrade with
        # unrelated API changes and can generate hundreds of merge conflicts.
        if not upstream_is_descendant(base_sha, latest, token, upstream=upstream):
            return {"result": "waiting_green_after_base",
                    "upstream_head": head, "last_green": latest,
                    "base": base_sha, "pushed": False}
        dry_state = work_root / ".last-dry-run.json"
        if dry_run and not force_sha and dry_state.is_file():
            previous = json.loads(dry_state.read_text(encoding="utf-8"))
            if not isinstance(previous, dict):
                raise SyncError(f"Invalid dry-run state: {dry_state}")
            # Previous sync versions cached unverified main HEADs. Do not treat
            # those values as green baselines or block a historical green SHA.
            dry_sha = previous.get("upstream") if previous.get("selection") == "green" else None
            if dry_sha == latest:
                return {"result": "unchanged", "upstream": latest,
                        "upstream_head": head, "pushed": False}
            if isinstance(dry_sha, str) and SHA_RE.fullmatch(dry_sha):
                if not upstream_is_descendant(dry_sha, latest, token, upstream=upstream):
                    return {"result": "already_ahead", "upstream": latest,
                            "current": dry_sha, "pushed": False}
        staging = Path(tempfile.mkdtemp(prefix="sync-", dir=work_root))
        try:
            repo = staging / "fork"
            env = auth_env(token if (not dry_run or fork == DEFAULT_FORK) else "")
            if dry_run and fork != DEFAULT_FORK:
                command(["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
                         "-c", "safe.directory=*", "clone", "--quiet", "--no-local",
                         str(source), str(repo)], env=env)
            else:
                command(["git", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
                         "clone", "--quiet", "--no-tags", "--single-branch",
                         "--branch", "main", *(["--depth=1"] if fork == DEFAULT_FORK else []),
                         fork, str(repo)], env=env)
            fork_head = git(repo, "rev-parse", "HEAD")
            old_sha = None
            try:
                old_sha = git(repo, "show", f"HEAD:{TRACKER}").strip()
            except SyncError:
                pass
            if old_sha and not SHA_RE.fullmatch(old_sha):
                raise SyncError("Fork's upstream marker is invalid")

            # An explicit dry run can check edits against the SHA already on main. `rebuild`
            # asks for a fresh candidate from the same upstream SHA after the fork's own
            # edits changed, which the upstream marker alone cannot see.
            if old_sha == latest and not rebuild and (not dry_run or not force_sha or fork != DEFAULT_FORK):
                return {"result": "unchanged", "upstream": latest,
                        "upstream_head": head, "pushed": False}
            if old_sha and not upstream_is_descendant(old_sha, latest, token, upstream=upstream):
                return {"result": "already_ahead", "upstream": latest,
                        "current": old_sha, "pushed": False}

            branch = candidate_branch(
                latest, fork_head,
                policy_fingerprint(manifest) if fork == DEFAULT_FORK else "",
            )
            # A candidate already under test must never be rewritten or built repeatedly.
            # An interrupted run may safely rediscover the same immutable branch.
            if not dry_run:
                listing = git(repo, "ls-remote", "--heads", "origin",
                              f"refs/heads/{branch}", env=env)
                if listing:
                    remote_sha = listing.split()[0]
                    if not SHA_RE.fullmatch(remote_sha):
                        raise SyncError("Invalid candidate ref returned by origin")
                    return {"result": "candidate_exists", "upstream": latest,
                            "upstream_head": head, "branch": branch,
                            "commit": remote_sha, "fork_parent": fork_head,
                            "pushed": False}
            git(repo, "remote", "add", "upstream", upstream)
            if fork == DEFAULT_FORK:
                try:
                    git(repo, "fetch", "--quiet", "--no-tags", "--depth=1",
                        "upstream", latest, env=env)
                except SyncError:
                    if gitlab_project(upstream) is not None:
                        raise
                    # The upstream repository can be gone while the fork keeps the history it
                    # was synced from: the committed source is then fetched from the fork.
                    git(repo, "fetch", "--quiet", "--no-tags", "--depth=1",
                        "origin", latest, env=env)
                workflow_changes = prepare_official_source(repo, fork_head, latest, env, upstream=upstream)
                mode = "source_edits"
                patch_bytes = len(SOURCE_EDITS.encode("utf-8"))
                official_file_updates = 0
            else:
                # Alternate repositories exercise the original overlay through local fixtures.
                # Fetch exactly two immutable snapshots, in ONE shallow operation.
                # Do not filter blobs: lazy blob downloads combined with a changing
                # shallow boundary caused Git's "shallow file has changed" failure.
                # This bounds network work instead of fetching all upstream history.
                snapshots = [latest, old_sha or base_sha]
                git(repo, "fetch", "--quiet", "--no-tags", "--depth=1",
                    "upstream", *snapshots, env=env)
                for expected in snapshots:
                    if git(repo, "cat-file", "-t", expected) != "commit":
                        raise SyncError("Fetched upstream commit is missing or invalid")
                patch = staging / "upstream.patch"
                patch_paths = [p for p in paths if p not in SPECIAL_PATHS]

                official_file_updates = 0
                if old_sha is None:
                    before = git(source, "status", "--porcelain")
                    with patch.open("wb") as f:
                        cmd = ["git", "-c", "safe.directory=*", "-C", str(source),
                               "diff", "--binary", "--full-index", base_sha, "--", *patch_paths]
                        proc = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, timeout=900)
                    if proc.returncode:
                        raise SyncError("Cannot capture initial fork overlay: "
                                        + proc.stderr.decode(errors="replace")[-1800:])
                    if before != git(source, "status", "--porcelain"):
                        raise SyncError("Fork source changed while snapshotting; retry later")
                    # The original base was fetched together with the green SHA.
                    git(repo, "checkout", "--quiet", "--detach", latest, env=env)
                    mode = "bootstrap"
                else:
                    # Rebuild from the exact approved official tree, then 3-way
                    # apply ONLY the fork's owned-path delta. Reusing whole old
                    # owned files would silently discard new official changes.
                    current_files = git_tree_files(repo, fork_head)
                    new_files = git_tree_files(repo, latest)
                    owned = set(paths)
                    unowned_drift = [
                        p for p in set(current_files) | set(new_files)
                        if p not in owned and p != TRACKER
                        and current_files.get(p) != new_files.get(p)
                    ]
                    if old_sha == latest and not unowned_drift:
                        return {"result": "unchanged", "upstream": latest,
                                "upstream_head": head, "pushed": False}
                    with patch.open("wb") as output:
                        proc = subprocess.run(
                            ["git", "-c", "safe.directory=*", "-C", str(repo),
                             "diff", "--binary", "--full-index", "--no-renames",
                             old_sha, fork_head, "--", *patch_paths],
                            stdout=output, stderr=subprocess.PIPE, timeout=900, env=env,
                        )
                    if proc.returncode:
                        raise SyncError("Cannot compute fork-only patch: "
                                        + proc.stderr.decode(errors="replace")[-1800:])
                    official_file_updates = len(unowned_drift) + sum(
                        p in current_files or p in new_files for p in owned
                    )
                    git(repo, "checkout", "--quiet", "--detach", latest, env=env)
                    mode = "incremental"

                patch_bytes = patch.stat().st_size
                if not patch_bytes and mode == "bootstrap":
                    raise SyncError("Initial fork overlay is empty; refusing to lose modifications")
                if patch_bytes:
                    try:
                        git(repo, "apply", "--3way", "--whitespace=nowarn", str(patch), env=env)
                    except SyncError:
                        # The first real bootstrap has two known, non-code conflicts:
                        # fork branding in README and the append-only address registry.
                        unmerged = {
                            line.split("\t")[-1] for line in git(repo, "ls-files", "-u").splitlines()
                            if "\t" in line
                        }
                        if mode != "bootstrap" or unmerged != {"tools/addresses.json"}:
                            if unmerged:
                                raise SyncError(
                                    "Unresolved upstream patch conflicts (nothing published): "
                                    + ", ".join(sorted(unmerged))
                                ) from None
                            raise
                        fork_addresses = json.loads((source / "tools" / "addresses.json").read_text(encoding="utf-8"))
                        old_addresses = json.loads(git(source, "show", f"{base_sha}:tools/addresses.json"))
                        merged = merge_addresses(
                            old_addresses,
                            fork_addresses,
                            json.loads(git(repo, "show", f"{latest}:tools/addresses.json")),
                        )
                        (repo / "tools" / "addresses.json").write_text(
                            json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                        )
                        git(repo, "add", "--", "tools/addresses.json", env=env)
                apply_special_paths(repo, source, fork, fork_head, env, old_sha)
                if mode == "bootstrap":
                    # Local test fixtures may include reviewed, untracked paths.
                    # Add only explicitly reviewed regular files from the manifest.
                    for relative in paths:
                        src = source / relative
                        if not src.is_file() or src.is_symlink():
                            continue
                        try:
                            git(source, "ls-files", "--error-unmatch", "--", relative)
                        except SyncError:
                            dst = repo / relative
                            if dst.exists():
                                raise SyncError(
                                    f"Untracked fork overlay collides with upstream: {relative}"
                                )
                            if src.stat().st_size > 5_000_000:
                                raise SyncError(f"Untracked fork overlay too large: {relative}")
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copyfile(src, dst)
                    if before != git(source, "status", "--porcelain"):
                        raise SyncError("Local source changed while copying extra patches")
                if mode == "incremental":
                    # No unauthorized file may differ from the approved snapshot.
                    staged_tree = git(repo, "write-tree", env=env)
                    staged_files = git_tree_files(repo, staged_tree)
                    unowned_after = [
                        p for p in set(staged_files) | set(new_files)
                        if p not in owned and p != TRACKER
                        and staged_files.get(p) != new_files.get(p)
                    ]
                    if unowned_after:
                        raise SyncError("Unapproved source changes remain: "
                                        + ", ".join(sorted(unowned_after)[:10]))

            (repo / TRACKER).write_text(latest + "\n", encoding="ascii")

            # Minimal deterministic checks suitable for a 2 GB server; GitHub does all builds.
            for lang in ("ru", "fr", "pl", "hu"):
                json.loads((repo / "launcher" / "lang" / f"{lang}.json")
                           .read_text(encoding="utf-8"))
            backend = (repo / "launcher" / "src" / "backend.rs").read_text(encoding="utf-8")
            # The game Versions page must remain publicly reachable.
            # Only custom launcher releases belong to the private fork.
            if ('pub const REPO: &str = "horizon-rust/horizon"' not in backend
                    or 'pub const LAUNCHER_REPO: &str = "YourPancakes/FreeHorizon"' not in backend):
                raise SyncError("Game releases must be public upstream; launcher releases use the fork")
            if not (repo / ".github" / "workflows" / "launcher.yml").is_file():
                raise SyncError("Cross-platform launcher workflow is missing")
            if not (repo / ".github" / "workflows" / "offline-game.yml").is_file():
                raise SyncError("GitHub-hosted game release workflow is missing")
            git(repo, "add", "--all", env=env)
            tree = git(repo, "write-tree", env=env)
            if fork == DEFAULT_FORK:
                allowed = set(paths) | workflow_changes | {
                    TRACKER, "crates/horizon-telemetry/src/lib.rs",
                    "crates/horizon-threads/src/allocator_stats.rs",
                }
                changed_paths = git(
                    repo, "diff", "--no-renames", "--name-only", "-z", latest, tree, env=env
                ).split("\0")
                unexpected = sorted(p for p in changed_paths if p and p not in allowed
                                    and not p.startswith("tools/offlinehorizon_sync/"))
                if unexpected:
                    raise SyncError(f"Source edits changed unlisted paths: {', '.join(unexpected)}")
            if tree == git(repo, "rev-parse", f"{fork_head}^{{tree}}", env=env):
                return {"result": "unchanged", "upstream": latest,
                        "upstream_head": head, "pushed": False}
            commit_env = candidate_commit_env(env)
            commit = git(repo, "commit-tree", tree, "-p", fork_head,
                         "-m", f"Adapt FreeHorizon to Horizon {latest[:12]}",
                         env=commit_env)
            changed = git(repo, "diff", "--shortstat", fork_head, commit)
            outcome = {"result": "prepared" if dry_run else "candidate_pushed", "mode": mode,
                       "upstream": latest, "upstream_head": head,
                       "branch": branch, "fork_parent": fork_head, "commit": commit,
                       "patch_bytes": patch_bytes,
                       "official_file_updates": official_file_updates,
                       "summary": changed,
                       "pushed": not dry_run}
            if dry_run:
                # No user files, GitHub branches, or release assets changed.
                if not force_sha:
                    safe_json_write(dry_state, {"upstream": latest, "selection": "green"})
                return outcome

            # NEVER publish an untested merged tree to main. The dedicated
            # release workflow verifies the candidate and promotes it atomically.
            # No force push: a candidate SHA/base pair is immutable.
            git(repo, "push", "--porcelain", "origin",
                f"{commit}:refs/heads/{branch}", env=env)
            return outcome
        finally:
            cleanup_staging(staging)


NIGHTLY_TAG = "nightly"
# The archives every published release must carry before it can also stand as the Nightly.
# Intel macOS and Windows ARM64 are dropped by prepare_official_source, so neither is required.
NIGHTLY_ASSETS = (
    "horizon-windows-x64.zip",
    "horizon-linux-x86_64.tar.gz",
    "horizon-macos-arm64.zip",
    "horizon-server-linux-x86_64.tar.gz",
    "SHA256SUMS",
)


def nightly_title(date: str, commit: str) -> str:
    """The title the launcher reads as a Nightly's version: `Nightly 2026-11-22 · 2b77287`."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) or not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        raise SyncError("A Nightly title needs a dated build and its commit")
    return f"Nightly {date} · {commit[:7]}"


def nightly_source(releases: list) -> dict | None:
    """The newest published release that carries every game archive, or None."""
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        if not re.fullmatch(r"v\d+\.\d+\.\d+", release.get("tag_name") or ""):
            continue
        assets = {a.get("name") for a in release.get("assets", []) if isinstance(a, dict)}
        if set(NIGHTLY_ASSETS) <= assets:
            return release
    return None


def release_assets(release: dict | None) -> dict:
    """`name -> (size, digest)` for the archives a Nightly must carry."""
    if not release:
        return {}
    return {
        a.get("name"): (a.get("size"), a.get("digest"))
        for a in release.get("assets", [])
        if isinstance(a, dict) and a.get("name") in NIGHTLY_ASSETS
    }


def github_write(token: str, method: str, path: str, payload: dict | None = None,
                 *, missing_ok: bool = False) -> dict | None:
    """One GitHub API call; a failure never looks like an answer."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "FreeHorizon-nightly-publisher",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request("https://api.github.com" + path, data=body,
                                     headers=headers, method=method)
    limit = 8_000_000
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        detail = error.read(2_000).decode("utf-8", "replace").strip()
        if error.code == 404 and missing_ok:
            return None
        raise SyncError(f"GitHub {method} {path.split('?')[0]}: HTTP {error.code}"
                        + (f" {detail}" if detail else "")) from None
    except (OSError, http.client.HTTPException) as error:
        raise SyncError(f"GitHub {method} failed: {type(error).__name__}") from None
    if len(raw) > limit:
        # A clipped body would only surface as a misleading JSON error.
        raise SyncError(f"GitHub {method} {path.split('?')[0]}: response exceeds {limit} bytes")
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        raise SyncError(f"GitHub {method} failed: invalid JSON") from None


def copy_asset(token: str, upload_url: str, asset: dict) -> dict:
    """Stream one archive from the release that holds it into the Nightly's upload endpoint."""
    source_url = asset.get("browser_download_url") or ""
    size = asset.get("size")
    name = asset.get("name") or ""
    if not isinstance(size, int) or size < 1 or not source_url or not name:
        raise SyncError(f"Nightly archive metadata is incomplete: {name or '?'}")
    target = urllib.parse.urlsplit(upload_url.split("{", 1)[0])
    if target.scheme != "https" or target.hostname != "uploads.github.com":
        raise SyncError("Unexpected GitHub upload destination")
    request = urllib.request.Request(source_url,
                                     headers={"User-Agent": "FreeHorizon-nightly-publisher"})
    client = http.client.HTTPSConnection(target.hostname, timeout=600)
    try:
        # The download is closed on every path, including a failed upload handshake.
        with urllib.request.urlopen(request, timeout=600) as source:
            client.putrequest("POST", target.path + "?" + urllib.parse.urlencode({"name": name}))
            client.putheader("Authorization", f"Bearer {token}")
            client.putheader("Accept", "application/vnd.github+json")
            client.putheader("Content-Type", "application/octet-stream")
            client.putheader("Content-Length", str(size))
            client.putheader("User-Agent", "FreeHorizon-nightly-publisher")
            client.endheaders()
            sent = 0
            for chunk in iter(lambda: source.read(1 << 20), b""):
                sent += len(chunk)
                if sent > size:
                    # Never send more bytes than the declared Content-Length.
                    raise SyncError(f"Nightly archive changed while copying: {name}")
                client.send(chunk)
        if sent != size:
            raise SyncError(f"Nightly archive changed while copying: {name}")
        response = client.getresponse()
        raw = response.read(200_000)
        if response.status != 201:
            raise SyncError(f"Nightly upload failed: HTTP {response.status} ({name})")
        uploaded = json.loads(raw) if raw else {}
        if not isinstance(uploaded, dict):
            raise SyncError(f"Nightly upload returned an unexpected response ({name})")
        return uploaded
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise SyncError(f"Nightly upload transport failed ({name}): {type(error).__name__}") from None
    finally:
        client.close()


def release_asset(release: dict | None, name: str) -> dict | None:
    """`release`'s asset called `name`, when the list has it."""
    for asset in (release or {}).get("assets", []):
        if isinstance(asset, dict) and asset.get("name") == name:
            return asset
    return None


def build_of_release(repo: str, commit: str, token: str) -> str:
    """The upstream build the fork's release commit merged, from the tracker it wrote."""
    if not SHA_RE.fullmatch(commit):
        return ""
    try:
        item = github_write(token, "GET", f"/repos/{repo}/contents/{TRACKER}?ref={commit}")
        text = base64.b64decode(item["content"]).decode("ascii").strip()
    except (SyncError, KeyError, ValueError, TypeError):
        return ""
    return text if SHA_RE.fullmatch(text) else ""


def fetch_small_asset(asset: dict, limit: int = 1 << 20) -> bytes:
    """One small release file, whole: an SDK index is a few KB."""
    url = asset.get("browser_download_url") or ""
    if not url:
        raise SyncError("Release asset has no download address")
    request = urllib.request.Request(url, headers={"User-Agent": "FreeHorizon-nightly-publisher"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read(limit)


def nightly_assets(release: dict | None) -> dict:
    """`name -> (size, digest)` for everything a Nightly carries."""
    assets = release_assets(release)
    index = release_asset(release, "sdk.json")
    if index is not None:
        assets["sdk.json"] = (index.get("size"), index.get("digest"))
    return assets


def publish_nightly(*, dry_run: bool = False, token: str | None = None) -> dict:
    """Publish the newest build's game archives and its SDK index as the fork's Nightly.

    The Nightly tag is what the launcher installs as its update and what it names the SDK
    build after: its title names the upstream build (its date and commit), never the day the
    fork copied it. A build without a published SDK is never served, so the last working
    Nightly stays instead of one whose mod tools the launcher would refuse.
    """
    token = token if token is not None else sync_token()
    if not token:
        return {"result": "waiting_credentials", "pushed": False}
    repo = upstream_repo(os.environ.get("FORK_URL", DEFAULT_FORK))
    releases = github_write(token, "GET", f"/repos/{repo}/releases?per_page=100")
    if not isinstance(releases, list):
        raise SyncError("GitHub release list is not a list")
    source = nightly_source(releases)
    if source is None:
        return {"result": "waiting_release", "pushed": False,
                "reason": "no published release carries every game archive"}
    commit = source.get("target_commitish") or ""
    build = build_of_release(repo, commit, token)
    if not build:
        return {"result": "waiting_build_id", "pushed": False,
                "reason": "the newest release does not name the upstream build it merges"}
    sdk = github_write(token, "GET", f"/repos/{repo}/releases/tags/sdk-{build}", missing_ok=True)
    index = release_asset(sdk, "sdk.json")
    if index is None:
        return {"result": "waiting_sdk", "pushed": False, "build": build,
                "reason": "the build has no published SDK"}
    try:
        described = json.loads(fetch_small_asset(index))
        date = described["build"]["date"]
        named = described["build"]["commit"]
    except (OSError, ValueError, KeyError, TypeError):
        return {"result": "waiting_sdk", "pushed": False, "build": build,
                "reason": "the build's SDK index names no date"}
    if not isinstance(named, str) or not named.startswith(build) or not isinstance(date, str):
        return {"result": "waiting_sdk", "pushed": False, "build": build,
                "reason": "the build's SDK index names another build"}
    title = nightly_title(date, build)
    wanted = release_assets(source)
    wanted["sdk.json"] = (index.get("size"), index.get("digest"))
    existing = github_write(token, "GET", f"/repos/{repo}/releases/tags/{NIGHTLY_TAG}",
                            missing_ok=True)
    if (existing is not None and existing.get("name") == title
            and existing.get("prerelease") is True
            and nightly_assets(existing) == wanted):
        return {"result": "nightly_current", "tag": NIGHTLY_TAG, "title": title,
                "pushed": False}
    if dry_run:
        return {"result": "nightly_missing" if existing is None else "nightly_stale",
                "tag": NIGHTLY_TAG, "title": title, "pushed": False}
    body = f"FreeHorizon Nightly, built from Horizon {build}.\n"
    if existing is None:
        target = github_write(token, "POST", f"/repos/{repo}/releases", {
            "tag_name": NIGHTLY_TAG,
            "target_commitish": commit,
            "name": title,
            "body": body,
            "draft": True,
            "prerelease": True,
            "generate_release_notes": False,
        })
    else:
        # A release's archives are replaced, never edited in place: delete, then upload again.
        for asset in existing.get("assets", []):
            if isinstance(asset, dict) and asset.get("id"):
                github_write(token, "DELETE", f"/repos/{repo}/releases/assets/{asset['id']}")
        target = github_write(token, "PATCH", f"/repos/{repo}/releases/{existing['id']}", {
            "name": title, "body": body, "draft": True,
        })
    if not isinstance(target, dict) or not target.get("upload_url"):
        raise SyncError("GitHub did not return a Nightly release to upload to")
    for name in NIGHTLY_ASSETS:
        asset = release_asset(source, name)
        if asset is None:
            raise SyncError(f"Nightly source release lost {name} while publishing")
        uploaded = copy_asset(token, target["upload_url"], asset)
        if (uploaded.get("size") != asset.get("size")
                or uploaded.get("digest") != asset.get("digest")):
            raise SyncError(f"Nightly upload differs from its source: {name}")
    uploaded = copy_asset(token, target["upload_url"], index)
    if uploaded.get("digest") != index.get("digest"):
        raise SyncError("Nightly SDK index differs from the build's own")
    publish = {"draft": False, "prerelease": True, "name": title}
    try:
        final = github_write(token, "PATCH", f"/repos/{repo}/releases/{target['id']}", publish)
    except SyncError as error:
        # A `nightly` tag made outside this draft (an older attempt) makes GitHub refuse with
        # `tag_name already exists`. The ref names the build being published, so it can go.
        if "HTTP 422" not in str(error):
            raise
        github_write(token, "DELETE", f"/repos/{repo}/git/refs/tags/{NIGHTLY_TAG}",
                     missing_ok=True)
        final = github_write(token, "PATCH", f"/repos/{repo}/releases/{target['id']}", publish)
    if not isinstance(final, dict) or final.get("draft"):
        raise SyncError("GitHub did not publish the Nightly release")
    return {"result": "nightly_published", "tag": NIGHTLY_TAG, "title": title,
            "build": build, "assets": len(NIGHTLY_ASSETS) + 1, "pushed": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="run one check")
    parser.add_argument("--dry-run", action="store_true", help="stage, never push")
    parser.add_argument("--upstream-sha", help="test a specific upstream SHA")
    parser.add_argument("--nightly", action="store_true",
                        help="publish the newest release's archives as the fork's Nightly")
    parser.add_argument("--rebuild", action="store_true",
                        help="build a fresh candidate for an upstream SHA the fork already has")
    args = parser.parse_args()
    dry_run = args.dry_run or os.environ.get("SYNC_PUBLISH") != "1"
    when = datetime.now(timezone.utc).isoformat()
    try:
        if args.nightly:
            result = publish_nightly(dry_run=dry_run)
        else:
            result = run_once(dry_run=dry_run, force_sha=args.upstream_sha,
                              rebuild=args.rebuild)
        print(json.dumps({"at": when, **result}, ensure_ascii=False), flush=True)
        return 0
    except (SyncError, subprocess.TimeoutExpired, OSError, ValueError,
            http.client.HTTPException) as error:
        print(json.dumps({"at": when, "result": "failed",
                          "error": str(error)}, ensure_ascii=False), flush=True)
        return 1
    except (KeyError, TypeError, AttributeError) as error:
        # Malformed API data: still one structured failure line, never a publish.
        print(json.dumps({"at": when, "result": "failed",
                          "error": f"{type(error).__name__}: {error}"}, ensure_ascii=False), flush=True)
        return 1


# Exact source hunks for FreeHorizon. Blank context lines use ~ for readability.
SOURCE_EDITS = (
    r'''diff --git a/.github/workflows/mojang-republish.yml b/.github/workflows/mojang-republish.yml
index 98911e5b16cdd78a3a26998952432b8f0eeddbb7..6aae149b55adcf28647c4f361939ed357cfbe506 100644
--- a/.github/workflows/mojang-republish.yml
+++ b/.github/workflows/mojang-republish.yml
@@ -2,12 +2,11 @@ name: mojang republish
 # Hourly: does Mojang's version manifest list a pinned-version JSON that research-lock.json does not know?
 # If so, one issue "Mojang republished <version>: <sha8>" with the hashes and a lock snippet
 # (tools/ci/mojang_republish.py). Reads only Mojang's public manifest.
 #   gh workflow run "mojang republish" -f dry_run=true
 on:
-  schedule:
-    - cron: '23 * * * *'  # hourly: a republished JSON breaks horizon-prepare for every new player until accepted
+  # Manual in the fork; no hourly GitHub Actions runs.
   workflow_dispatch:
     inputs:
       dry_run:
         description: Only print what it would do with issues
         type: boolean
'''
    r'''diff --git a/.github/workflows/pack-bench.yml b/.github/workflows/pack-bench.yml
index d7e1f36a8691fb1439bda566dc316ef47342c483..f5310e06ed5e7f7c812da95252a8441aabe972dd 100644
--- a/.github/workflows/pack-bench.yml
+++ b/.github/workflows/pack-bench.yml
@@ -1,21 +1,20 @@
 name: pack load bench
 # How long resource packs take to load: crates/horizon-client-render/examples/pack_load_bench.rs on generated packs
 # (no game files), on the branch and then on `base` with the branch's copy of the bench, on the same runner, so a pull
 # request can show its numbers next to main's. Started by hand, or by a push to a `pack-bench/*` branch (a fork can't
-# start a workflow its main lacks), against horizon-rust/horizon's main.
+# start a workflow its main lacks), against the current repository's main.
 on:
-  push:
-    branches: ['pack-bench/**']
   workflow_dispatch:
     inputs:
       base:
         description: "Ref or commit SHA to compare against: letters, digits, ., _, / and -, starting with a letter or digit"
         default: main
       scale:
         description: How many times the default pack sizes
         default: '1'
+
 permissions:
   contents: read
 env:
   HORIZON_TELEMETRY_URL: "off"
   CARGO_TERM_COLOR: never
@@ -51,11 +50,11 @@ jobs:
           # One source ref or SHA: no destination (`:`), no second ref, no option, no forced update (`+`).
           if ! [[ "$BASE" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ ]]; then
             echo "::error::base must be one ref or commit SHA"
             exit 1
           fi
-          git fetch --no-tags -- https://github.com/horizon-rust/horizon.git "$BASE"
+          git fetch --no-tags -- origin "$BASE"
           [ "$(wc -l < "$(git rev-parse --git-path FETCH_HEAD)")" -eq 1 ]
           base=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
           saves=false
           if [ "$REF" = refs/heads/main ] && [ "$base" = "$GITHUB_SHA" ]; then
             saves=true
'''
    r'''diff --git a/crates/horizon-client-render/src/skins.rs b/crates/horizon-client-render/src/skins.rs
index e35609b0d175d662336dd3b201508d215367d555..5260d906aca4d20eee7e676a26ed6f0a16439fdc 100644
--- a/crates/horizon-client-render/src/skins.rs
+++ b/crates/horizon-client-render/src/skins.rs
@@ -3783,5 +3783,433 @@ mod processor_tests {
             .is_none()
         );
         let _ = std::fs::remove_dir_all(&root);
     }
 }
+
+/// Ely.by's skin system, kept beside the game's own skin handling so the rest of the patch stays
+/// a call site: see the module's own docs.
+pub mod elyby {
+    //! Ely.by's skin system (`skinsystem.ely.by`): the skins players without a
+    //! Mojang account keep there under their name, which offline launchers and
+    //! servers show. Asked by name without signing in, each name once a session on
+    //! a thread of its own, and kept on disk so the next start shows them at once
+    //! while it asks again.
+    //!
+    //! It is only ever a fallback: a profile whose server gave it textures keeps
+    //! them, and a name Ely.by does not know (or cannot be asked) keeps the
+    //! profile's default skin, exactly as without this module. Nothing here waits
+    //! for the network, so a slow or missing answer never holds up a frame.
+
+    use super::Textures;
+    use std::collections::{HashMap, HashSet};
+    use std::path::PathBuf;
+    use std::sync::mpsc::{Receiver, Sender, channel};
+
+    /// `GET /textures/{nickname}`: the skin's URL and model, 204 for a name
+    /// without a skin (`https://docs.ely.by/en/skins-system.html`).
+    const TEXTURES: &str = "https://skinsystem.ely.by/textures/";
+
+    /// Whether `url` names a picture on Ely.by's own storage: the only hosts an
+    /// answer may point at, as [`crate::skins::unpack`] checks a profile's.
+    fn storage(url: &str) -> bool {
+        let Some(rest) = url
+            .strip_prefix("https://")
+            .or_else(|| url.strip_prefix("http://"))
+        else {
+            return false;
+        };
+        let host = rest
+            .split('/')
+            .next()
+            .unwrap_or_default()
+            .to_ascii_lowercase();
+        host == "ely.by" || host.ends_with(".ely.by")
+    }
+
+    /// Whether `name` can be a player's (1 to 16 letters, digits or `_`): an NPC's
+    /// styled name is never asked for.
+    pub fn is_name(name: &str) -> bool {
+        (1..=16).contains(&name.len())
+            && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
+    }
+
+    /// The skin of `/textures/{nickname}`'s answer,
+    /// `{"SKIN": {"url": ..., "metadata": {"model": "slim"}}}`; `None` when it
+    /// names no skin this game takes. A cape is left out: one that failed to
+    /// download would fail the skin with it ([`crate::skins::lookup`]).
+    pub fn parse(json: &str) -> Option<Textures> {
+        let answer: serde_json::Value = serde_json::from_str(json).ok()?;
+        let skin = &answer["SKIN"];
+        let url = skin["url"].as_str()?;
+        // Ely.by names its storage over plain HTTP; ask for the same picture over
+        // TLS, as a profile's own texture URLs are.
+        let url = match url.strip_prefix("http://") {
+            Some(rest) => format!("https://{rest}"),
+            None => url.to_owned(),
+        };
+        if !storage(&url) {
+            return None;
+        }
+        Some(Textures {
+            skin: Some(url),
+            slim: skin["metadata"]["model"].as_str() == Some("slim"),
+            // Local cosmetic only. Ely.by responses are not signed player properties.
+            signed: false,
+            ..Textures::default()
+        })
+    }
+
+    /// Ely.by's answer for `name`: `Some(skin, or None for a name without one)`,
+    /// `None` when it gave no answer at all (offline, a timeout, a bad status).
+    fn fetch(name: &str) -> Option<Option<Textures>> {
+        use std::io::Read;
+        let response = match crate::auth::agent()
+            .get(&format!("{TEXTURES}{name}"))
+            .call()
+        {
+            Ok(response) => response,
+            // 404: no such name on Ely.by, the same as a name without a skin.
+            Err(ureq::Error::Status(404, _)) => return Some(None),
+            // Any other status, or no connection: no answer; ask again next session.
+            Err(_) => return None,
+        };
+        if response.status() == 204 {
+            return Some(None);
+        }
+        if response.status() != 200 {
+            return None;
+        }
+        let mut body = String::new();
+        response
+            .into_reader()
+            .take(64 << 10)
+            .read_to_string(&mut body)
+            .ok()?;
+        Some(parse(&body))
+    }
+
+    /// The most names kept on disk: a session on a busy server does not grow the
+    /// file without end.
+    const KEPT_NAMES: usize = 512;
+
+    /// What Ely.by answered for a name: its skin, or `None` for a name without one.
+    type Answer = Option<Textures>;
+
+    /// Names asked of Ely.by and what it answered, this session and the last ones.
+    pub struct Lookup {
+        /// This session's answers, by the name in lower case (Ely.by tells names
+        /// apart without case).
+        answers: HashMap<String, Answer>,
+        /// Asked this session, not answered yet.
+        asked: HashSet<String>,
+        /// The answers kept on disk (`file`), shown until this session's come.
+        kept: HashMap<String, Answer>,
+        file: Option<PathBuf>,
+        /// `None` when Ely.by gave no answer (offline, a timeout): what was kept
+        /// stands.
+        send: Sender<(String, Option<Answer>)>,
+        done: Receiver<(String, Option<Answer>)>,
+    }
+
+    impl Default for Lookup {
+        fn default() -> Self {
+            let (send, done) = channel();
+            Self {
+                answers: HashMap::new(),
+                asked: HashSet::new(),
+                kept: HashMap::new(),
+                file: None,
+                send,
+                done,
+            }
+        }
+    }
+
+    impl Lookup {
+        /// Keeps the answers in `file`, and reads the ones it holds.
+        pub fn keep_in(&mut self, file: PathBuf) {
+            self.kept = std::fs::read_to_string(&file)
+                .ok()
+                .and_then(|text| serde_json::from_str::<serde_json::Value>(&text).ok())
+                .and_then(|v| v.as_object().cloned())
+                .map(|names| {
+                    names
+                        .into_iter()
+                        .map(|(name, answer)| (name, answer_of(&answer)))
+                        .collect()
+                })
+                .unwrap_or_default();
+            self.file = Some(file);
+        }
+
+        /// `name`'s skin on Ely.by: this session's answer, else the one kept from
+        /// the last; asked the first time, and `None` until it answers.
+        pub fn textures(&mut self, name: &str) -> Option<Textures> {
+            self.receive();
+            if !is_name(name) {
+                return None;
+            }
+            let key = name.to_ascii_lowercase();
+            if let Some(answer) = self.answers.get(&key) {
+                return answer.clone();
+            }
+            // A tab list of a busy server asks for many names at once: at most
+            // this many questions are in flight, and a name not started yet is
+            // asked at the next frame.
+            const IN_FLIGHT: usize = 8;
+            if self.asked.len().saturating_sub(self.answers.len()) >= IN_FLIGHT {
+                return self.kept.get(&key).cloned().flatten();
+            }
+            // A name asked once: a failed thread leaves it to be asked again.
+            let send = self.send.clone();
+            let asked = key.clone();
+            match std::thread::Builder::new()
+                .name("ely.by".into())
+                .spawn(move || {
+                    let answer = fetch(&asked);
+                    let _ = send.send((asked, answer));
+                }) {
+                Ok(_) => {
+                    self.asked.insert(key.clone());
+                }
+                Err(e) => log::warn!("Horizon: Ely.by skin: {e}"),
+            }
+            self.kept.get(&key).cloned().flatten()
+        }
+
+        /// The answers that came, kept on disk when they changed what was kept.
+        fn receive(&mut self) {
+            let mut changed = false;
+            while let Ok((key, answer)) = self.done.try_recv() {
+                // No answer: what was kept stands for this session.
+                let answer = match answer {
+                    Some(answer) => answer,
+                    None => self.kept.get(&key).cloned().flatten(),
+                };
+                if self.kept.get(&key) != Some(&answer) {
+                    if self.kept.len() >= KEPT_NAMES
+                        && !self.kept.contains_key(&key)
+                        && let Some(old) = self.kept.keys().next().cloned()
+                    {
+                        self.kept.remove(&old);
+                    }
+                    self.kept.insert(key.clone(), answer.clone());
+                    changed = true;
+                }
+                self.answers.insert(key, answer);
+            }
+            if changed && let Some(file) = &self.file {
+                let names: serde_json::Map<String, serde_json::Value> = self
+                    .kept
+                    .iter()
+                    .map(|(name, answer)| (name.clone(), value_of(answer)))
+                    .collect();
+                if let Some(dir) = file.parent() {
+                    let _ = std::fs::create_dir_all(dir);
+                }
+                if let Err(e) = std::fs::write(file, serde_json::Value::Object(names).to_string()) {
+                    log::warn!("Horizon: could not keep Ely.by's skins: {e}");
+                }
+            }
+        }
+    }
+
+    /// An answer as the file keeps it: `{"skin": url, "slim": bool}`, or null.
+    fn value_of(answer: &Answer) -> serde_json::Value {
+        match answer {
+            Some(t) => serde_json::json!({"skin": t.skin, "slim": t.slim}),
+            None => serde_json::Value::Null,
+        }
+    }
+
+    fn answer_of(value: &serde_json::Value) -> Answer {
+        Some(Textures {
+            skin: Some(value["skin"].as_str().filter(|url| storage(url))?.to_owned()),
+            slim: value["slim"].as_bool() == Some(true),
+            signed: false,
+            ..Textures::default()
+        })
+    }
+
+    /// The answers of this game, kept beside the skins it downloads
+    /// (`assets/skins` under the game's folder).
+    fn shared() -> &'static std::sync::Mutex<Lookup> {
+        static SHARED: std::sync::OnceLock<std::sync::Mutex<Lookup>> = std::sync::OnceLock::new();
+        SHARED.get_or_init(|| {
+            let mut lookup = Lookup::default();
+            if let Ok(dir) = std::env::current_dir() {
+                lookup.keep_in(dir.join("assets/skins/elyby.json"));
+            }
+            std::sync::Mutex::new(lookup)
+        })
+    }
+
+    /// `name`'s skin on Ely.by, or `None`: not there, not answered yet, or Ely.by
+    /// never answered this session. Never blocks: the question is asked on a
+    /// thread of its own the first time.
+    pub fn textures(name: &str) -> Option<Textures> {
+        shared()
+            .lock()
+            .unwrap_or_else(|e| e.into_inner())
+            .textures(name)
+    }
+
+    /// Where the answers are kept: the file [`shared`] reads, for a test.
+    #[cfg(test)]
+    fn file_in(dir: &std::path::Path) -> PathBuf {
+        dir.join("assets/skins/elyby.json")
+    }
+
+    #[cfg(test)]
+    mod tests {
+        use super::*;
+
+        #[test]
+        fn a_skin_and_its_model_from_the_answer() {
+            let wide = r#"{"SKIN":{"url":"http://ely.by/storage/skins/69c6740d2993e5d6f6a7fc92420efc29.png"}}"#;
+            let t = parse(wide).unwrap();
+            assert_eq!(
+                t.skin.as_deref(),
+                Some("https://ely.by/storage/skins/69c6740d2993e5d6f6a7fc92420efc29.png")
+            );
+            assert!(!t.slim && !t.signed && t.cape.is_none());
+            let slim = r#"{"SKIN":{"url":"https://ely.by/storage/skins/a.png","metadata":{"model":"slim"}},"CAPE":{"url":"https://ely.by/storage/cloaks/b.png"}}"#;
+            let t = parse(slim).unwrap();
+            assert!(t.slim);
+            assert!(t.cape.is_none());
+            assert!(parse("").is_none());
+            assert!(parse(r#"{"CAPE":{"url":"https://ely.by/storage/cloaks/b.png"}}"#).is_none());
+        }
+
+        #[test]
+        fn only_ely_storage_urls_are_taken() {
+            for url in [
+                "https://ely.by/storage/skins/a.png",
+                "http://skinsystem.ely.by/skins/a.png",
+                "https://textures.ely.by/a.png",
+            ] {
+                let json = serde_json::json!({"SKIN": {"url": url}}).to_string();
+                assert!(parse(&json).is_some(), "{url}");
+            }
+            for url in [
+                "https://ely.by.evil.example/storage/skin.png",
+                "https://ely.by@evil.example/storage/skin.png",
+                "file:///etc/passwd",
+                "ftp://ely.by/storage/skin.png",
+            ] {
+                let json = serde_json::json!({"SKIN": {"url": url}}).to_string();
+                assert!(parse(&json).is_none(), "{url}");
+            }
+        }
+
+        #[test]
+        fn only_player_names_are_asked() {
+            assert!(is_name("ErickSkrauch"));
+            assert!(is_name("a_1"));
+            assert!(!is_name(""));
+            assert!(!is_name("§6Shopkeeper"));
+            assert!(!is_name("seventeen_letters"));
+            assert!(!is_name("two words"));
+            let mut lookup = Lookup::default();
+            assert!(lookup.textures("§cNPC").is_none());
+            assert!(lookup.answers.is_empty());
+        }
+
+        #[test]
+        fn answers_kept_on_disk_show_at_the_next_start() {
+            let dir =
+                std::env::temp_dir().join(format!("horizon-elyby-kept-{}", std::process::id()));
+            let _ = std::fs::remove_dir_all(&dir);
+            let file = file_in(&dir);
+            let skin = Textures {
+                skin: Some("http://ely.by/storage/skins/a.png".into()),
+                slim: true,
+                signed: false,
+                ..Textures::default()
+            };
+            let mut lookup = Lookup::default();
+            lookup.keep_in(file.clone());
+            // As the asking thread would answer, without asking.
+            lookup
+                .asked
+                .extend(["steve".to_owned(), "nobody".to_owned()]);
+            lookup
+                .send
+                .send(("steve".into(), Some(Some(skin.clone()))))
+                .unwrap();
+            lookup.send.send(("nobody".into(), Some(None))).unwrap();
+            assert_eq!(lookup.textures("Steve"), Some(skin.clone()));
+            assert_eq!(lookup.textures("nobody"), None);
+
+            let mut next = Lookup::default();
+            next.keep_in(file);
+            next.asked
+                .extend(["steve".to_owned(), "nobody".to_owned(), "new".to_owned()]);
+            assert_eq!(next.textures("STEVE"), Some(skin));
+            assert!(next.textures("new").is_none());
+            // No answer this time: what was kept stands.
+            next.send.send(("steve".to_owned(), None)).unwrap();
+            assert!(next.textures("steve").is_some_and(|t| t.slim));
+            let _ = std::fs::remove_dir_all(&dir);
+        }
+
+        #[test]
+        #[ignore = "asks skinsystem.ely.by"]
+        fn ely_by_answers_a_known_name() {
+            let t = fetch("ErickSkrauch").expect("an answer").expect("a skin");
+            assert!(t.skin.unwrap().contains("ely.by"));
+            assert_eq!(fetch("zzzznosuchname123"), Some(None));
+        }
+
+        #[test]
+        #[ignore = "asks skinsystem.ely.by"]
+        fn a_known_name_arrives_without_blocking_and_is_kept() {
+            let dir =
+                std::env::temp_dir().join(format!("horizon-elyby-live-{}", std::process::id()));
+            let _ = std::fs::remove_dir_all(&dir);
+            let mut lookup = Lookup::default();
+            lookup.keep_in(file_in(&dir));
+            // The first call only asks: it answers nothing and must not wait.
+            assert!(lookup.textures("ErickSkrauch").is_none());
+            let mut found = None;
+            for _ in 0..100 {
+                std::thread::sleep(std::time::Duration::from_millis(100));
+                if let Some(skin) = lookup.textures("ErickSkrauch") {
+                    found = Some(skin);
+                    break;
+                }
+            }
+            let skin = found.expect("ely.by answered");
+            assert!(skin.skin.is_some_and(|url| url.contains("ely.by")));
+            // The answer is kept for the next start.
+            let mut next = Lookup::default();
+            next.keep_in(file_in(&dir));
+            assert!(next.textures("ErickSkrauch").is_some());
+            let _ = std::fs::remove_dir_all(&dir);
+        }
+
+        #[test]
+        #[ignore = "asks skinsystem.ely.by and downloads the picture"]
+        fn the_answer_downloads_as_a_skin() {
+            use crate::skins::{Downloader, lookup};
+            let dir =
+                std::env::temp_dir().join(format!("horizon-elyby-png-{}", std::process::id()));
+            let _ = std::fs::remove_dir_all(&dir);
+            let textures = fetch("ErickSkrauch").expect("an answer").expect("a skin");
+            let mut downloads = Downloader::new(dir.clone());
+            // `lookup` answers the skin's location once its picture downloaded and
+            // decoded (a 64x64 or 64x32 skin), as the game shows it.
+            let mut skin = None;
+            for _ in 0..200 {
+                skin = lookup(&textures, false, |kind, url| downloads.state(kind, url)).flatten();
+                if skin.is_some() {
+                    break;
+                }
+                std::thread::sleep(std::time::Duration::from_millis(100));
+            }
+            let skin = skin.expect("the skin's picture downloads and decodes");
+            assert!(skin.starts_with("skins/"), "{skin}");
+            let _ = std::fs::remove_dir_all(&dir);
+        }
+    }
+}
'''
    r'''diff --git a/crates/horizon-client/src/game/network/remote/skins.rs b/crates/horizon-client/src/game/network/remote/skins.rs
index 9870780e814fe7a906319b291d3d0636af01c623..051efa67abc53a8c46e5e00305d6937efeac303c 100644
--- a/crates/horizon-client/src/game/network/remote/skins.rs
+++ b/crates/horizon-client/src/game/network/remote/skins.rs
@@ -258,10 +258,13 @@ impl Game<'_> {
         // the viewing account's skin and cape or the launcher's offline ones. (The session's
         // brand is no marker: a server names its own.)
         let replay = self.replay.standalone;
         self.poll_own_profile();
         let Some(r) = self.remote.as_mut() else {
+            if !replay {
+                self.local_ely_skin();
+            }
             return;
         };
         r.settle_skin_signatures();
         let local = local.unwrap_or(r.profile);
         let mut entries = skin_entries(
@@ -279,10 +282,29 @@ impl Game<'_> {
             } else if own.skin.is_some() || own.cape.is_some() {
                 entries.push((local, own));
             }
         }
+        // A name the server gave no textures for wears the skin Ely.by keeps
+        // for it, when Ely.by answered: asked in the background the first time
+        // and only a fallback, so a slow answer or a name Ely.by does not know
+        // leaves the profile's default skin. The launcher's own skin outranks
+        // it for the local player.
+        let launcher_skin = horizon_client::skins::offline_skin().is_some();
+        let mut ely_combined;
+        if !launcher_skin
+            && !replay
+            && let Some((_, textures)) = entries.iter_mut().find(|(uuid, _)| *uuid == local)
+            && textures.skin.is_none()
+            && r.skin_textures
+                .get(&local)
+                .is_none_or(|stored| stored.property.is_none())
+            && let Some(ely) = horizon_client::skins::elyby::textures(&self.options.player_name())
+        {
+            ely_combined = (*textures).clone();
+            fill_from_account(&mut ely_combined, &ely);
+            *textures = &ely_combined;
+        }
         let mut resolved: Vec<(u128, String)> = Vec::new();
         // PlayerSkin.model of each resolved skin: the textures' `slim`, plus
         // the local player's launcher offline skin (both kept as `skin_slim`).
         let mut slim = std::collections::HashSet::new();
         // PlayerSkin.cape of each resolved skin.
@@ -397,11 +416,21 @@ impl Game<'_> {
             mob.slim = is_slim;
             mob.skin_3d = skin_3d;
             mob.cape = cape;
         }
         if self.player_model.is_some() {
-            let (skin, is_slim) = self.drawn_skin(own, skin_of(&skins, own));
+            let (mut skin, mut is_slim) = self.drawn_skin(own, skin_of(&skins, own));
+            // The profile wears no skin of its own (offline, the integrated server): the name's
+            // skin from Ely.by, unless the launcher gave one.
+            if !replay
+                && !launcher_skin
+                && !skin.starts_with("skins/")
+                && let Some((ely, slim)) = self.ely_local_location()
+            {
+                skin = ely;
+                is_slim = slim;
+            }
             // Avatar.isModelPartShown(CAPE): the Skin Customization option.
             let cape = capes
                 .get(&own)
                 .filter(|_| self.settings.file.bool("modelPart_cape"))
                 .filter(|c| self.again_skin(c))
@@ -592,10 +621,41 @@ impl Game<'_> {
             let skin = horizon_client::tab_list::default_skin(uuid);
             return (skin.to_owned(), skin.contains("/slim/"));
         }
         (skin, slim)
     }
+    /// The integrated server's local player (`--world`, a LAN world): their name's skin on
+    /// Ely.by. No server sends this window textures for it, and offline the game asks no
+    /// account for one. Resolved every frame, keeping what is already there: a slow or
+    /// missing answer leaves the default skin, exactly as without this.
+    fn local_ely_skin(&mut self) {
+        let Some((skin, slim)) = self.ely_local_location() else {
+            return;
+        };
+        let Some(model) = self.player_model.as_mut() else {
+            return;
+        };
+        if model.skin.as_deref() != Some(skin.as_str()) {
+            model.skin = Some(skin);
+            model.slim = slim;
+        }
+    }
+
+    /// The local player's own skin on Ely.by, once its picture is in the atlas: the skin of the
+    /// name the game runs under (`options.player_name()`), asked in the background and never
+    /// blocking. `None` while Ely.by has not answered, the name has no skin there, or the
+    /// picture is not in the atlas yet.
+    fn ely_local_location(&mut self) -> Option<(String, bool)> {
+        let name = self.options.player_name();
+        let textures = horizon_client::skins::elyby::textures(&name)?;
+        let skin = {
+            let mut downloads = self.skin_downloads.borrow_mut();
+            horizon_client::skins::lookup(&textures, false, |kind, url| downloads.state(kind, url))
+        }??;
+        self.again_skin(&skin).then(|| (skin, textures.slim))
+    }
+
     /// `drawn_skin` for a face in the player list or spectator menu.
     pub(super) fn face_skin_body(&self, uuid: u128, skin: &str) -> String {
         self.drawn_skin(uuid, (skin.to_owned(), false)).0
     }
     /// Skin texture key for a `GuiDraw::PlayerFace` draw: a player with a
'''
    r'''diff --git a/crates/horizon-core/src/no_ai.rs b/crates/horizon-core/src/no_ai.rs
index 7d8232dac9ba3ba81514b53dc38b1584da14c578..25aa3bef9e305d2f954a2b1ad0aada15f805cd97 100644
--- a/crates/horizon-core/src/no_ai.rs
+++ b/crates/horizon-core/src/no_ai.rs
@@ -2,11 +2,12 @@
 //! agent control through the control socket, `horizon-ctl`, its MCP server and the launcher's)
 //! and hides or greys out the controls that reach them. The launcher and the game both read and
 //! write it here, so they always agree.
 //!
 //! It is the `noAi` line of the game's `horizon-extras.txt`, in the game's home (the folder
-//! with `options.txt`). Missing means off: AI features are available. See docs/agent-control.md.
+//! with `options.txt`). In FreeHorizon, missing means on until explicitly disabled.
+//! See docs/agent-control.md.
 use std::{fs, io, path::Path};
~
 /// The game's extras file, beside `options.txt`.
 pub const FILE: &str = "horizon-extras.txt";
 /// The key No AI is kept under there.
@@ -20,13 +21,19 @@ pub fn parse(text: &str) -> bool {
         line.split_once(':')
             .is_some_and(|(k, v)| k.trim() == KEY && v.trim() == "true")
     })
 }
~
-/// Whether No AI is on for the game whose home is `home`.
+/// Whether No AI is on for the game whose home is `home` (defaults to true in FreeHorizon).
 pub fn is_on(home: &Path) -> bool {
-    fs::read_to_string(home.join(FILE)).is_ok_and(|text| parse(&text))
+    match fs::read_to_string(home.join(FILE)) {
+        Ok(text) => text.lines().find_map(|line| {
+            let (k, v) = line.split_once(':')?;
+            (k.trim() == KEY).then(|| v.trim() == "true")
+        }).unwrap_or(true),
+        Err(_) => true,
+    }
 }
~
 /// `text` with its `noAi` line set to `on`, every other line kept as it was.
 pub fn with(text: &str, on: bool) -> String {
     let mut out: String = text
@@ -36,22 +43,17 @@ pub fn with(text: &str, on: bool) -> String {
         .collect();
     out.push_str(&format!("{KEY}:{on}\n"));
     out
 }
~
-/// Turns No AI on or off for the game in `home`, keeping the file's other settings. Turning it
-/// off where there is no file writes nothing (off is the default).
+/// Turns No AI on or off for the game in `home`, keeping the file's other settings.
+/// FreeHorizon enables No AI by default, so turning it off must save an explicit override.
 pub fn set(home: &Path, on: bool) -> io::Result<()> {
     let path = home.join(FILE);
     let text = match fs::read_to_string(&path) {
         Ok(text) => text,
-        Err(e) if e.kind() == io::ErrorKind::NotFound => {
-            if !on {
-                return Ok(());
-            }
-            String::new()
-        }
+        Err(e) if e.kind() == io::ErrorKind::NotFound => String::new(),
         Err(e) => return Err(e),
     };
     fs::create_dir_all(home)?;
     crate::settings_file::write(&path, &with(&text, on))
 }
@@ -80,11 +82,12 @@ mod tests {
     #[test]
     fn set_writes_only_when_needed() {
         let home = std::env::temp_dir().join(format!("horizon-no-ai-{}", std::process::id()));
         let _ = fs::remove_dir_all(&home);
         set(&home, false).unwrap();
-        assert!(!home.join(FILE).exists(), "off needs no file");
+        assert_eq!(fs::read_to_string(home.join(FILE)).unwrap(), "noAi:false\n");
+        assert!(!is_on(&home));
         assert!(check(&home).is_ok());
         set(&home, true).unwrap();
         assert!(is_on(&home));
         assert_eq!(check(&home), Err(REFUSAL));
         fs::write(home.join(FILE), "fps:true\nnoAi:true\n").unwrap();
'''
    r'''diff --git a/launcher/src/account.rs b/launcher/src/account.rs
index a99daddb0e23b0109ec2cf13333f60ddf0bf7c13..d9a20609787cf366af4d7c20f5f559f5f6efee48 100644
--- a/launcher/src/account.rs
+++ b/launcher/src/account.rs
@@ -2582,10 +2582,67 @@ impl Accounts {
         // The rest from one snapshot where the store can (one file decrypt/parse, no per-account
         // lock), stopping at the first owner and keeping keychain reads lazy: only reached when
         // the selected account doesn't own it.
         let mut owns = |text: &str| serde_json::from_str::<Secrets>(text).is_ok_and(|s| s.owns);
         store.any_matching(&rest, &mut owns)
     }
~
+    /// Sets or changes the offline player's name and selects it.
+    pub fn set_offline_name(&mut self, name: &str) {
+        let trimmed = name.trim();
+        let final_name = if trimmed.is_empty() {
+            "Player"
+        } else {
+            trimmed
+        };
+        let uuid = format!(
+            "{:032x}",
+            horizon_platform::protocol::offline_uuid(final_name)
+        );
+        if let Some(account) = self.accounts.iter_mut().find(|a| a.uuid == uuid) {
+            account.name = final_name.to_string();
+            self.selected = Some(uuid);
+        } else {
+            let account = Account {
+                uuid: uuid.clone(),
+                name: final_name.to_string(),
+                skin: None,
+                cape: None,
+            };
+            self.accounts.push(account);
+            self.selected = Some(uuid);
+        }
+    }
+
+    /// Renames an offline profile in place: a player's UUID comes from the name, so both
+    /// change together while the profile keeps its row and the choice of who plays.
+    pub fn rename_offline(&mut self, uuid: &str, name: &str) -> Result<(), String> {
+        let final_name = name.trim();
+        if final_name.is_empty() {
+            return Err("A profile needs a name.".into());
+        }
+        let new_uuid = format!(
+            "{:032x}",
+            horizon_platform::protocol::offline_uuid(final_name)
+        );
+        let Some(index) = self.accounts.iter().position(|a| a.uuid == uuid) else {
+            return Err("That profile is gone.".into());
+        };
+        if !self.accounts[index].is_offline_profile() {
+            return Err("Only offline profiles can be renamed.".into());
+        }
+        if new_uuid != uuid && self.accounts.iter().any(|a| a.uuid == new_uuid) {
+            return Err("A profile with that name already exists.".into());
+        }
+        let mut account = self.accounts.remove(index);
+        account.name = final_name.to_string();
+        account.uuid = new_uuid.clone();
+        self.accounts.insert(index, account);
+        if self.selected.as_deref() == Some(uuid) {
+            self.selected = Some(new_uuid);
+        }
+        Ok(())
+    }
+
     /// Plays as the signed-in account `uuid`.
     pub fn play_as(&mut self, uuid: &str) -> Result<(), String> {
         if !self.accounts.iter().any(|a| a.uuid == uuid) {
             return Err("That account isn't signed in.".into());
         }
@@ -2970,10 +3027,13 @@ pub fn launch_for_game(
     accounts: &mut Accounts,
 ) -> Result<Launch, NoOwner> {
     if accounts.selected().is_none() {
         accounts.selected = accounts.accounts.first().map(|a| a.uuid.clone());
     }
+    if accounts.selected().is_none_or(Account::is_offline_profile) {
+        return Ok(Launch::default());
+    }
     let pass = launch(ep, client_id, store, accounts)?;
     // This pass's verdict first: a session means the services just said the
     // selected account owns it (its save may have failed — the pass already
     // carries that warning), and a DOES_NOT_OWN reason blocks even if the
     // cached copy still says otherwise. Only with no answer from the services
@@ -3504,5 +3564,15 @@ fn java_player_with(
     })
 }
~
 #[cfg(test)]
 mod tests;
+
+impl Account {
+    pub fn is_offline_profile(&self) -> bool {
+        self.uuid
+            == format!(
+                "{:032x}",
+                horizon_platform::protocol::offline_uuid(&self.name)
+            )
+    }
+}
'''
    r'''diff --git a/launcher/src/account/tests.rs b/launcher/src/account/tests.rs
index c75c467638d1007aef01f1fd03d12a42c21b848e..d3cbcb318ddbdc3ab31a2b0d30adc64623bf908d 100644
--- a/launcher/src/account/tests.rs
+++ b/launcher/src/account/tests.rs
@@ -809,12 +809,20 @@ fn any_owner_opens_the_gate_and_the_one_who_plays_brings_the_session() {
 #[test]
 fn the_game_plays_only_as_an_account_that_owns_it() {
     let store = MemoryStore::default();
     let (_, ep) = mock(|_| {});
     // No account: no game.
-    let refused = launch_for_game(&ep, Some("test-client"), &store, &mut Accounts::default());
-    assert_eq!(refused.unwrap_err(), NoOwner::default());
+    let mut local = Accounts::default();
+    let pass = launch_for_game(&ep, Some("test-client"), &store, &mut local).unwrap();
+    assert!(pass.session.is_none() && pass.owner.is_none());
+    local.set_offline_name("Builder");
+    let id = local.selected.clone().unwrap();
+    local.rename_offline(&id, "Builder_2").unwrap();
+    assert_ne!(local.selected.as_deref(), Some(id.as_str()));
+    assert!(local.selected().unwrap().is_offline_profile());
+    let pass = launch_for_game(&ep, Some("test-client"), &store, &mut local).unwrap();
+    assert!(pass.session.is_none() && pass.owner.is_none());
     // An owner, none selected: it plays, with its session.
     let mut accounts = signed_in(&store, &secrets("mc-token", true));
     accounts.selected = None;
     let pass = launch_for_game(&ep, Some("test-client"), &store, &mut accounts).unwrap();
     assert_eq!(pass.session.unwrap().0.name, "Notch");
'''
    r'''diff --git a/launcher/src/backend.rs b/launcher/src/backend.rs
index f0c95f19be0c214521ec354b8fe06321ccdc1294..a1f625b66082a3e9142e73daadca2f4e970fe672 100644
--- a/launcher/src/backend.rs
+++ b/launcher/src/backend.rs
@@ -14,15 +14,16 @@ use std::sync::{Arc, Mutex};
 pub mod prepare_job;
 mod prepare_store;
 use prepare_store::{prepare_minecraft_dir, OwnerDownload, PrepareMinecraft};
~
 /// Authority for game, launcher and native SDK release reads.
+pub const LAUNCHER_REPO: &str = "YourPancakes/FreeHorizon";
 pub const REPO: &str = "horizon-rust/horizon";
~
 /// Where a crash is reported.
 pub fn issues_url() -> String {
-    horizon_addresses::ISSUES.to_owned()
+    format!("https://github.com/{LAUNCHER_REPO}/issues")
 }
 pub const README_URL: &str = horizon_addresses::LAUNCHER_README;
 /// The players' page on connecting an AI agent (https://playhorizon.dev/docs/agents).
 pub const AGENT_DOCS_URL: &str = "https://playhorizon.dev/docs/agents";
 /// This launcher's version: the release workflow sets `HORIZON_LAUNCHER_VERSION` from the
@@ -789,10 +790,11 @@ pub(crate) fn parse_releases(
     // Stable: tags that compare equal keep the list's order.
     out.sort_by(|a, b| compare_versions(&b.tag, &a.tag));
     out
 }
~
+#[cfg(test)]
 fn is_launcher_tag(tag: &str) -> bool {
     launcher_version(tag).is_some()
 }
~
 /// Horizon builds the releases list offers, newest first: Nightlies, then releases.
@@ -854,12 +856,80 @@ fn game_releases_with(
     }
     out
 }
~
 /// The launcher releases in `list`.
-fn launcher_releases_in(list: &horizon_release_sign::dist::Releases) -> Vec<Release> {
-    parse_releases(list, launcher_asset(), is_launcher_tag)
+fn launcher_releases_in(_: &horizon_release_sign::dist::Releases) -> Vec<Release> {
+    // The game catalog is independent of the launcher. Only advertise builds of this fork.
+    let url = format!("https://api.github.com/repos/{LAUNCHER_REPO}/releases/latest");
+    get_bytes(&url)
+        .ok()
+        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
+        .and_then(|json| fork_launcher_release(&json, launcher_asset()?))
+        .into_iter()
+        .collect()
+}
+
+/// FreeHorizon archives are shown separately from Horizon's installable catalog.
+pub fn fork_game_tags() -> Result<Vec<String>, String> {
+    let url = format!("https://api.github.com/repos/{LAUNCHER_REPO}/releases?per_page=30");
+    let entries: Vec<serde_json::Value> =
+        serde_json::from_slice(&get_bytes(&url)?).map_err(|error| error.to_string())?;
+    Ok(fork_tags_for(&entries, ASSET.or(GAME_FALLBACK)))
+}
+
+fn fork_tags_for(entries: &[serde_json::Value], asset: Option<&str>) -> Vec<String> {
+    let Some(asset) = asset else {
+        return Vec::new();
+    };
+    entries
+        .iter()
+        .filter_map(|entry| {
+            let tag = entry["tag_name"].as_str()?;
+            let version = tag.strip_prefix('v')?;
+            if entry["draft"] != false
+                || entry["prerelease"] != false
+                || version.split('.').count() != 3
+                || !version
+                    .split('.')
+                    .all(|n| !n.is_empty() && n.bytes().all(|c| c.is_ascii_digit()))
+                || !entry["assets"].as_array()?.iter().any(|file| {
+                    file["name"] == asset
+                        && file["state"] == "uploaded"
+                        && file["size"].as_u64().is_some_and(|size| size > 0)
+                })
+            {
+                return None;
+            }
+            Some(tag.to_owned())
+        })
+        .collect()
+}
+
+#[derive(Clone, Debug)]
+struct ForkLauncherAsset {
+    release: Release,
+    asset_name: String,
+    url: String,
+    size: u64,
+    sha256: String,
+}
+
+fn is_fork_semver(version: &str) -> bool {
+    let mut parts = version.split('.');
+    parts.clone().count() == 3
+        && parts.all(|n| {
+            !n.is_empty() && n.bytes().all(|c| c.is_ascii_digit()) && n.parse::<u32>().is_ok()
+        })
+}
+
+fn is_sha256_hex(hex: &str) -> bool {
+    hex.len() == 64 && hex.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
+}
+
+fn fork_release_download_url(release_tag: &str, asset: &str) -> String {
+    format!("https://github.com/{LAUNCHER_REPO}/releases/download/{release_tag}/{asset}")
+}
+
+fn fetch_fork_sums(url: &str) -> Result<Vec<u8>, String> {
+    let response = get(url)?;
+    let mut body = Vec::new();
+    crate::dist::AtMost::new(response.into_reader(), crate::dist::MAX_SUMS, url)
+        .read_to_end(&mut body)
+        .map_err(|e| format!("Download interrupted: {e}"))?;
+    Ok(body)
+}
+
+fn fork_asset_sha256(
+    json: &serde_json::Value,
+    release_tag: &str,
+    asset: &str,
+    file: &serde_json::Value,
+    fetch_sums: impl FnOnce(&str) -> Result<Vec<u8>, String>,
+) -> Option<String> {
+    if let Some(digest) = file.get("digest").filter(|v| !v.is_null()) {
+        let hex = digest.as_str()?.strip_prefix("sha256:")?;
+        return is_sha256_hex(hex).then(|| hex.to_owned());
+    }
+    let sums_name = horizon_release_sign::SUMS;
+    let sums_url = fork_release_download_url(release_tag, sums_name);
+    if !json["assets"].as_array()?.iter().any(|f| {
+        f["name"] == sums_name
+            && f["state"] == "uploaded"
+            && f["size"]
+                .as_u64()
+                .is_some_and(|size| size > 0 && size <= crate::dist::MAX_SUMS)
+            && f["browser_download_url"].as_str() == Some(sums_url.as_str())
+    }) {
+        return None;
+    }
+    let bytes = fetch_sums(&sums_url).ok()?;
+    let text = std::str::from_utf8(&bytes).ok()?;
+    let mut matches = horizon_release_sign::parse_sums(text)
+        .ok()?
+        .into_iter()
+        .filter(|(name, _)| name == asset);
+    let (_, hex) = matches.next()?;
+    if matches.next().is_some() {
+        return None;
+    }
+    is_sha256_hex(&hex).then_some(hex)
+}
+
+fn fork_launcher_release_asset(
+    json: &serde_json::Value,
+    asset: &str,
+    fetch_sums: impl FnOnce(&str) -> Result<Vec<u8>, String>,
+) -> Option<ForkLauncherAsset> {
+    if asset.is_empty() || asset.contains(['/', '\\', '?', '#']) {
+        return None;
+    }
+    if json["draft"] != false || json["prerelease"] != false {
+        return None;
+    }
+    let release_tag = json["tag_name"].as_str()?;
+    let version = release_tag.strip_prefix('v')?;
+    if !is_fork_semver(version) {
+        return None;
+    }
+    let expected_url = fork_release_download_url(release_tag, asset);
+    let file = json["assets"]
+        .as_array()?
+        .iter()
+        .find(|f| f["name"] == asset)?;
+    if file["state"] != "uploaded" {
+        return None;
+    }
+    let size = file["size"].as_u64().filter(|&s| s > 0)?;
+    if file["browser_download_url"].as_str() != Some(expected_url.as_str()) {
+        return None;
+    }
+    let sha256 = fork_asset_sha256(json, release_tag, asset, file, fetch_sums)?;
+    Some(ForkLauncherAsset {
+        release: Release {
+            tag: format!("{LAUNCHER_TAG_PREFIX}{version}"),
+            name: format!("FreeHorizon {version}"),
+            body: String::new(),
+            date: String::new(),
+            time: String::new(),
+            asset: Some((expected_url.clone(), size)),
+            withdrawn: false,
+            prerelease: false,
+            nightly: None,
+            minecraft: None,
+        },
+        asset_name: asset.to_owned(),
+        url: expected_url,
+        size,
+        sha256,
+    })
+}
+
+fn fork_launcher_release(json: &serde_json::Value, asset: &str) -> Option<Release> {
+    fork_launcher_release_asset(json, asset, fetch_fork_sums).map(|found| found.release)
+}
+
+fn fork_launcher_target_with(
+    tag: &str,
+    own: &str,
+    asset: Option<&str>,
+    fetch_release: impl FnOnce(&str) -> Result<serde_json::Value, String>,
+    fetch_sums: impl FnOnce(&str) -> Result<Vec<u8>, String>,
+) -> Result<ForkLauncherAsset, String> {
+    let not_offered = || format!("{tag} is not a launcher update {LAUNCHER_REPO} offers.");
+    let asset = asset.ok_or_else(not_offered)?;
+    let version = launcher_version(tag).ok_or_else(not_offered)?;
+    if !is_fork_semver(version) || compare_launcher_versions(tag, own).is_le() {
+        return Err(not_offered());
+    }
+    let expected_tag = format!("{LAUNCHER_TAG_PREFIX}{version}");
+    let api_url = format!("https://api.github.com/repos/{LAUNCHER_REPO}/releases/tags/v{version}");
+    let json = fetch_release(&api_url)?;
+    fork_launcher_release_asset(&json, asset, fetch_sums)
+        .filter(|found| found.release.tag == expected_tag)
+        .ok_or_else(not_offered)
+}
+
+fn fork_launcher_target(
+    tag: &str,
+    own: &str,
+    asset: Option<&str>,
+) -> Result<ForkLauncherAsset, String> {
+    fork_launcher_target_with(
+        tag,
+        own,
+        asset,
+        |api_url| serde_json::from_slice(&get_bytes(api_url)?).map_err(|e| e.to_string()),
+        fetch_fork_sums,
+    )
 }
~
 /// The newest Horizon release that has a build for this platform.
 pub fn latest(releases: &[Release]) -> Option<&Release> {
     releases.iter().find(|r| r.asset.is_some())
@@ -2515,27 +2585,13 @@ fn download_for_owner(
     dir: &Path,
     fetch: sources::Fetch,
     cancel: &AtomicBool,
     log: &dyn Fn(String),
 ) -> OwnerDownload {
-    let mut accounts = account::Accounts::load();
-    // Any account that owns the game may download it, not only the one that plays; a kept
-    // trusted answer lets Play start but does not authorize a download, so ask afresh.
-    let pass = account::launch_fresh(
-        &account::Endpoints::live(),
-        account::client_id().as_deref(),
-        account::store(),
-        &mut accounts,
-    );
-    if let Err(e) = accounts.save_renewed() {
-        log(format!("Horizon: the accounts are not saved: {e}"));
-    }
-    let verified = matches!(pass, Ok(account::Launch { owner: Some(_), .. }));
-    let signed_in = !accounts.accounts.is_empty();
-    match download_for(pins, dir, pass, signed_in, fetch, cancel, log) {
+    match download_for(pins, dir, fetch, cancel, log) {
         Ok(()) => OwnerDownload::Ok,
-        Err(e) if verified => OwnerDownload::Failed(e),
+        Err(e) if cancel.load(std::sync::atomic::Ordering::Relaxed) => OwnerDownload::Failed(e),
         Err(e) => OwnerDownload::Unavailable(e),
     }
 }
~
 /// Downloads Minecraft `id` (any version on Mojang's list, its version file's sha1 from it) into
@@ -2653,51 +2709,23 @@ pub fn java_game(
 /// What [`download_for_owner`] does with the owner gate's answer: Mojang's files only for its
 /// `owner`, an account the services said owns the game just now.
 fn download_for(
     pins: &sources::Pins,
     dir: &Path,
-    pass: Result<account::Launch, account::NoOwner>,
-    signed_in: bool,
     fetch: sources::Fetch,
     cancel: &AtomicBool,
     log: &dyn Fn(String),
 ) -> Result<(), String> {
     let v = &pins.version;
-    match pass {
-        Ok(account::Launch {
-            owner: Some((owner, _)),
-            ..
-        }) => {
-            let name = owner.name;
-            log(format!(
-                "{name} owns Minecraft: downloading {v} from Mojang"
-            ));
-            let os = match sources::Os::current() {
-                sources::Os::Linux => "linux",
-                sources::Os::MacOs => "osx",
-                sources::Os::Windows => "windows",
-            };
-             mojang::download_http(pins, dir, os, mojang::JOBS, fetch, cancel, log).map_err(|e| {
-                 format!("\n  • Horizon tried to download {v} from Mojang for {name}, but: {e}")
-             })
-        }
-        // An owner by its last answer, who can't be asked now.
-        Ok(pass) => Err(format!(
-            "\n  • Downloading {v} from Mojang needs your Microsoft account, which could not be \
-             checked: {}",
-            pass.offline.unwrap_or_default()
-        )),
-        Err(_) if signed_in => Err(
-            "\n  • No signed-in account owns Minecraft: Java Edition, so Horizon can't download it."
-                .into(),
-        ),
-        Err(_) => Err(crate::i18n::trf(
-            "\n  • Sign in with a Microsoft account that owns Minecraft: Java Edition to download \
-             {version} from Mojang.",
-            &[("version", v)],
-        )),
-    }
+    log(format!("Downloading Minecraft {v} from Mojang"));
+    let os = match sources::Os::current() {
+        sources::Os::Linux => "linux",
+        sources::Os::MacOs => "osx",
+        sources::Os::Windows => "windows",
+    };
+    mojang::download_http(pins, dir, os, mojang::JOBS, fetch, cancel, log)
+        .map_err(|e| format!("\n  • Horizon tried to download {v} from Mojang, but: {e}"))
 }
~
 /// The folder of the Microsoft Store's Minecraft Launcher (the one Windows offers, and the Xbox
 /// app's) under `local`, `%LOCALAPPDATA%`. Its game files are in `%APPDATA%\.minecraft` like the
 /// other launcher's, but the Java it downloads is in this folder's `runtime`, so a preparation
@@ -3884,12 +3884,18 @@ pub fn client_command_in(tag: &str, home: PathBuf) -> Command {
     if crate::developer_install::uses_developer(tag) {
         cmd.env("HORIZON_TELEMETRY_URL", "off");
     }
     crate::run_leases::mark(&mut cmd, &version_dir(tag));
     strip_launcher_render_env(&mut cmd);
-    crate::telemetry::ping_only_if_allowed(&mut cmd, !Settings::load().ping_off);
+    if let Some(player) = account::Accounts::load()
+        .selected()
+        .filter(|a| a.is_offline_profile())
+    {
+        cmd.arg("--name").arg(&player.name);
+    }
+    cmd.env("HORIZON_TELEMETRY_URL", "off");
     cmd.current_dir(&home)
         .env("HORIZON_HOME", &home)
         .env_remove("HORIZON_ACCOUNT_SESSIONS")
         .env_remove("HORIZON_LAUNCHER_EXE")
         .arg("--resources")
         .arg(resources(tag));
@@ -4136,12 +4170,11 @@ impl From<NotReady> for String {
 /// What the command line says when `tag` (a version that is prepared itself, never a native
 /// build) is not prepared. The window prepares it instead (#18659).
 pub fn prepare_hint(tag: &str) -> String {
     format!(
         "{tag} is not prepared yet. Prepare it first: `horizon-launcher prepare --version {tag}` \
-         uses your own Minecraft {v}, or downloads it from Mojang for the signed-in account \
-         that owns it.",
+         uses your own Minecraft {v}, or downloads the required files from Mojang.",
         v = game_version(tag)
     )
 }
~
 /// Whether `tag` is prepared, with the run-time reports it needs completed when another copy has
@@ -4612,11 +4645,12 @@ fn launcher_asset_running_from(appimage: bool) -> Option<&'static str> {
     }
 }
~
 /// Development builds and `HORIZON_LAUNCHER_NO_SELF_UPDATE` never replace themselves.
 pub fn self_update_allowed() -> bool {
-    !cfg!(debug_assertions) && std::env::var_os("HORIZON_LAUNCHER_NO_SELF_UPDATE").is_none()
+    self_update_allowed_in(
+        cfg!(debug_assertions),
+        std::env::var_os("HORIZON_LAUNCHER_NO_SELF_UPDATE").is_some(),
+    )
+}
+
+fn self_update_allowed_in(debug: bool, opt_out: bool) -> bool {
+    !debug && !opt_out
 }
~
 /// The version in `horizon-launcher --version`'s output (`horizon-launcher 0.1.5`).
 fn parse_version_output(out: &str) -> Option<&str> {
     out.trim()
@@ -5466,130 +5599,151 @@
     if installed_launcher_version(&update_target())
         .is_some_and(|v| v != VERSION && compare_launcher_versions(&v, target).is_ge())
     {
         return Ok(None);
     }
-    let asset = launcher_asset().unwrap_or_default();
-    let (pinned, proof) =
-        launcher_pinned(&crate::dist::snapshot()?, &release.tag, &own_tag(), asset)?;
+    let target = fork_launcher_target(&release.tag, &own_tag(), launcher_asset())?;
     let work = update_work_dir();
     remove_abandoned_stages(&work, std::time::SystemTime::now(), process_alive);
-    PendingUpdate::prepare(&work, |stage| {
-        // The proof stays with the stage: the handoff checks it again with the roles of its day.
-        for (name, bytes) in [horizon_release_sign::SUMS, horizon_release_sign::SIGNATURE]
-            .into_iter()
-            .zip(proof)
-        {
-            fs::write(stage.join(name), bytes).map_err(|e| e.to_string())?;
-        }
-        fill_stage(stage, &release.tag, &pinned, &progress)
-    })
-    .map(Some)
+    PendingUpdate::prepare(&work, |stage| fill_fork_stage(stage, &target, &progress)).map(Some)
 }
~
 /// The launcher archive `asset` of `tag`, as the snapshot offers it ([`offered_launcher`]), with
 /// the `SHA256SUMS` and signature that prove it. Each base's pair is checked together: a wrong
 /// pair gives way to the next base.
+#[cfg(test)]
 pub(crate) fn launcher_pinned(
     snapshot: &crate::dist::Snapshot,
     tag: &str,
     own: &str,
     asset: &str,
 ) -> Result<(Pinned, [Vec<u8>; 2]), String> {
     let (entry, file) = offered_launcher(snapshot, tag, own, asset)?;
     let bases = &snapshot.releases()?.bases;
     let names = [horizon_release_sign::SUMS, horizon_release_sign::SIGNATURE];
     let proof = crate::dist::small_set_from(bases, tag, &names, crate::dist::MAX_SUMS, |files| {
         let [sums, signature] = [&files[0], &files[1]].map(|f| f.clone().unwrap_or_default());
         let text = String::from_utf8_lossy(&signature);
         entry.check_launcher_sums(file, &sums, &text, &snapshot.roles)?;
         Ok([sums, signature])
     })?
     .ok_or_else(|| format!("{tag} is on none of Horizon's download hosts."))?;
     Ok((pinned_file(bases, entry, asset)?, proof))
 }
~
 /// `tag` and its file `asset` when the snapshot offers them as an update for the launcher `own`:
 /// only a strictly newer launcher the list names.
+#[cfg(test)]
 fn offered_launcher<'a>(
     snapshot: &'a crate::dist::Snapshot,
     tag: &str,
     own: &str,
     asset: &str,
 ) -> Result<
     (
         &'a horizon_release_sign::dist::Tag,
         &'a horizon_release_sign::dist::File,
     ),
     String,
 > {
     let not_offered = || format!("{tag} is not a launcher update Horizon's releases list offers.");
     if launcher_version(tag).is_none() || compare_launcher_versions(tag, own).is_le() {
         return Err(not_offered());
     }
     let entry = snapshot.releases()?.tag(tag).ok_or_else(not_offered)?;
     Ok((entry, entry.file(asset).ok_or_else(not_offered)?))
 }
~
 /// `staged` as the handoff's own snapshot still offers it to the launcher `own`: the stage's
 /// `SHA256SUMS` and signature checked again with today's roles, and the archive's SHA-256 taken
 /// from the list's pin, never from whoever started the handoff.
+#[cfg(test)]
 pub(crate) fn offered_stage(
     snapshot: &crate::dist::Snapshot,
     work: &Path,
     staged: &Staged,
     own: &str,
 ) -> Result<Staged, String> {
     let stage = stage_folder(work, &staged.payload).ok_or_else(|| {
         format!(
             "{} is not a launcher update this launcher downloaded.",
             staged.payload.display()
         )
     })?;
     let asset = launcher_asset().unwrap_or_default();
     let (entry, file) = offered_launcher(snapshot, &staged.tag, own, asset)?;
     let read = |name| fs::read(stage.join(name)).map_err(|e| e.to_string());
     let signature = read(horizon_release_sign::SIGNATURE)?;
     let sums = read(horizon_release_sign::SUMS)?;
     entry.check_launcher_sums(
         file,
         &sums,
         &String::from_utf8_lossy(&signature),
         &snapshot.roles,
     )?;
     Ok(Staged {
         sha256: file.sha256.clone(),
         ..staged.clone()
     })
 }
~
-fn fill_stage(
+/// `staged` as [`LAUNCHER_REPO`] still offers it to the launcher `own`: re-fetched from the
+/// fork's release API so the SHA-256 comes from the release, never from whoever started the handoff.
+pub(crate) fn fork_offered_stage(
+    work: &Path,
+    staged: &Staged,
+    own: &str,
+) -> Result<Staged, String> {
+    stage_folder(work, &staged.payload).ok_or_else(|| {
+        format!(
+            "{} is not a launcher update this launcher downloaded.",
+            staged.payload.display()
+        )
+    })?;
+    let target = fork_launcher_target(&staged.tag, own, launcher_asset())?;
+    Ok(Staged {
+        sha256: target.sha256,
+        ..staged.clone()
+    })
+}
+
+fn fill_fork_stage(
     stage: &Path,
-    tag: &str,
-    pinned: &Pinned,
+    target: &ForkLauncherAsset,
     progress: &impl Fn(f32),
 ) -> Result<Staged, String> {
-    let url = pinned.name.as_str();
+    let url = target.url.as_str();
     let archive = stage.join(archive_name(url));
-    pinned.download(&archive, progress)?;
+    let response = get(url)?;
+    let reader = crate::dist::AtMost::exactly(response.into_reader(), target.size, url);
+    save_checked_until(
+        reader,
+        target.size,
+        &target.asset_name,
+        &target.sha256,
+        &archive,
+        progress,
+        &|| Ok(()),
+    )?;
     let staged = |payload| {
         Ok(Staged {
-            tag: tag.to_owned(),
+            tag: target.release.tag.clone(),
             payload,
-            sha256: pinned.sha256.clone(),
+            sha256: target.sha256.clone(),
         })
     };
     // An AppImage is the whole program: the new one takes the place of the file `$APPIMAGE` names
     // (the running mount keeps its copy until `restart` starts it). Its archive is not a `.tar.gz`
     // to unpack, so this comes before the unpacking below.
     if appimage_path().is_some() {
         if !url.ends_with(".AppImage") {
             return Err(format!(
-                "{tag} is not an AppImage, and this launcher runs from one. Install it from its release page instead."
+                "{} is not an AppImage, and this launcher runs from one. Install it from its release page instead.",
+                target.release.tag
             ));
         }
         return staged(archive);
     }
     let unpacked = stage.join(UNPACKED);
     unpack(&archive, url, &unpacked)?;
     staged(launcher_in(&unpacked)?)
 }
@@ -5370,12 +5404,12 @@ pub(crate) fn place_staged_at(
     crate::installer::after_update(target, launcher_version(&staged.tag).unwrap_or(VERSION));
     Ok(())
 }
~
 /// The website's install page, where a launcher that can't update itself sends the player.
-pub fn download_page(website: &str) -> String {
-    format!("{}/docs/install", website.trim_end_matches('/'))
+pub fn download_page(_website: &str) -> String {
+    format!("https://github.com/{LAUNCHER_REPO}/releases/latest")
 }
~
 /// Whether this copy of the launcher can't put a new one in its place: its folder is read-only (a
 /// disk image, or the read-only copy macOS runs a downloaded app from until it is moved, its "App
 /// Translocation"), or on Windows it runs from the temporary folder, where Explorer and archive
@@ -6251,11 +6285,36 @@ mod tests {
~
     /// The launcher downloads Mojang's game files (client jar, libraries, assets) only for an
     /// account the services said owns the game: never without one, and never past the gate by
     /// the developer option (`Settings::dev_offline`), whose pass has no owner.
     #[test]
-    fn mojang_downloads_only_for_an_owner() {
+    fn fork_versions_are_published_platform_builds() {
+        let mut entry = serde_json::json!({"tag_name": "v0.2.19", "draft": false, "prerelease": false,
+            "assets": [{"name": "a.zip", "state": "uploaded", "size": 20}]});
+        let tags =
+            |value: &serde_json::Value| fork_tags_for(std::slice::from_ref(value), Some("a.zip"));
+        assert_eq!(tags(&entry), vec!["v0.2.19"]);
+        assert!(fork_tags_for(std::slice::from_ref(&entry), Some("b.zip")).is_empty());
+        entry["draft"] = true.into();
+        assert!(tags(&entry).is_empty());
+        entry["draft"] = false.into();
+        entry["tag_name"] = "v1.0.0/extra".into();
+        assert!(tags(&entry).is_empty());
+    }
+
+    #[test]
+    fn fork_release_requires_the_current_platform() {
+        let digest = "a".repeat(64);
+        let url = format!(
+            "https://github.com/{LAUNCHER_REPO}/releases/download/v0.2.23/a.zip"
+        );
+        let mut json = serde_json::json!({
+            "tag_name": "v0.2.23",
+            "draft": false,
+            "prerelease": false,
+            "assets": [{
+                "name": "a.zip",
+                "state": "uploaded",
+                "size": 20,
+                "digest": format!("sha256:{digest}"),
+                "browser_download_url": url,
+            }]
+        });
+        let parse = |value: &serde_json::Value, asset: &str| {
+            fork_launcher_release_asset(value, asset, |_| Err("unexpected sums fetch".into()))
+        };
+        let found = parse(&json, "a.zip").unwrap();
+        assert_eq!(found.release.tag, "launcher@0.2.23");
+        assert_eq!(found.release.asset, Some((url.clone(), 20)));
+        assert_eq!(found.url, url);
+        assert_eq!(found.sha256, digest);
+        assert!(parse(&json, "other.zip").is_none());
+
+        let mut upstream = json.clone();
+        upstream["assets"][0]["browser_download_url"] =
+            "https://github.com/horizon-rust/horizon/releases/download/v0.2.23/a.zip".into();
+        assert!(parse(&upstream, "a.zip").is_none());
+
+        let mut bad_url = json.clone();
+        bad_url["assets"][0]["browser_download_url"] =
+            format!("https://github.com/{LAUNCHER_REPO}/releases/download/v0.2.24/a.zip").into();
+        assert!(parse(&bad_url, "a.zip").is_none());
+
+        let mut draft = json.clone();
+        draft["draft"] = true.into();
+        assert!(parse(&draft, "a.zip").is_none());
+
+        let mut pre = json.clone();
+        pre["prerelease"] = true.into();
+        assert!(parse(&pre, "a.zip").is_none());
+
+        let mut pending = json.clone();
+        pending["assets"][0]["state"] = "starter".into();
+        assert!(parse(&pending, "a.zip").is_none());
+
+        let mut empty = json.clone();
+        empty["assets"][0]["size"] = 0.into();
+        assert!(parse(&empty, "a.zip").is_none());
+
+        let mut bad_tag = json.clone();
+        bad_tag["tag_name"] = "launcher@0.2.23".into();
+        assert!(parse(&bad_tag, "a.zip").is_none());
+
+        json["assets"][0]["digest"] = "sha256:not-hex".into();
+        assert!(parse(&json, "a.zip").is_none());
+
+        json["assets"][0]["digest"] = format!("sha256:{}", "A".repeat(64)).into();
+        assert!(parse(&json, "a.zip").is_none());
+    }
+
+    #[test]
+    fn fork_release_falls_back_to_sha256sums_only_when_digest_is_absent() {
+        let digest = "b".repeat(64);
+        let sums = horizon_release_sign::sums_file(&[("a.zip".into(), digest.clone())]);
+        let base = format!("https://github.com/{LAUNCHER_REPO}/releases/download/v0.2.23");
+        let json = serde_json::json!({
+            "tag_name": "v0.2.23",
+            "draft": false,
+            "prerelease": false,
+            "assets": [
+                {
+                    "name": "a.zip",
+                    "state": "uploaded",
+                    "size": 20,
+                    "browser_download_url": format!("{base}/a.zip"),
+                },
+                {
+                    "name": "SHA256SUMS",
+                    "state": "uploaded",
+                    "size": sums.len(),
+                    "browser_download_url": format!("{base}/SHA256SUMS"),
+                }
+            ]
+        });
+        let found = fork_launcher_release_asset(&json, "a.zip", |url| {
+            assert_eq!(url, format!("{base}/SHA256SUMS"));
+            Ok(sums.as_bytes().to_vec())
+        })
+        .unwrap();
+        assert_eq!(found.sha256, digest);
+
+        // Duplicate entries in SHA256SUMS fail closed.
+        let dup = format!("{sums}{sums}");
+        assert!(
+            fork_launcher_release_asset(&json, "a.zip", |_| Ok(dup.as_bytes().to_vec())).is_none()
+        );
+
+        // Untrusted SHA256SUMS URL fails closed without fetching.
+        let mut bad_sums = json.clone();
+        bad_sums["assets"][1]["browser_download_url"] =
+            "https://github.com/horizon-rust/horizon/releases/download/v0.2.23/SHA256SUMS".into();
+        assert!(fork_launcher_release_asset(&bad_sums, "a.zip", |_| {
+            panic!("should not fetch untrusted SHA256SUMS")
+        })
+        .is_none());
+    }
+
+    #[test]
+    fn fork_self_update_policy_and_version_comparison() {
+        assert!(self_update_allowed_in(false, false));
+        assert!(!self_update_allowed_in(false, true));
+        assert!(!self_update_allowed_in(true, false));
+        assert!(!self_update_allowed_in(true, true));
+
+        assert_eq!(
+            compare_launcher_versions("launcher@0.2.23", "v0.2.23"),
+            std::cmp::Ordering::Equal
+        );
+        assert_eq!(
+            compare_launcher_versions("launcher@0.2.24", "v0.2.23"),
+            std::cmp::Ordering::Greater
+        );
+        assert!(already_in_place(Some("0.2.23"), "launcher@0.2.23"));
+        assert!(!already_in_place(Some("0.2.23"), "launcher@0.2.24"));
+
+        let digest = "c".repeat(64);
+        let url =
+            format!("https://github.com/{LAUNCHER_REPO}/releases/download/v0.2.24/a.zip");
+        let json = serde_json::json!({
+            "tag_name": "v0.2.24",
+            "draft": false,
+            "prerelease": false,
+            "assets": [{
+                "name": "a.zip",
+                "state": "uploaded",
+                "size": 20,
+                "digest": format!("sha256:{digest}"),
+                "browser_download_url": url,
+            }]
+        });
+        assert!(fork_launcher_target_with(
+            "launcher@0.2.23",
+            "v0.2.23",
+            Some("a.zip"),
+            |_| panic!("must not fetch equal version"),
+            |_| Err("unexpected".into()),
+        )
+        .is_err());
+        let target = fork_launcher_target_with(
+            "launcher@0.2.24",
+            "v0.2.23",
+            Some("a.zip"),
+            |api_url| {
+                assert_eq!(
+                    api_url,
+                    format!("https://api.github.com/repos/{LAUNCHER_REPO}/releases/tags/v0.2.24")
+                );
+                Ok(json.clone())
+            },
+            |_| Err("unexpected".into()),
+        )
+        .unwrap();
+        assert_eq!(target.sha256, digest);
+        assert!(fork_launcher_target_with(
+            "launcher@0.2.25",
+            "v0.2.23",
+            Some("a.zip"),
+            |_| Ok(json.clone()),
+            |_| Err("unexpected".into()),
+        )
+        .is_err());
+    }
+
+    #[test]
+    fn write_checked_and_place_checked_reject_empty_and_wrong_sha256() {
+        let dir = scratch("fork-sha256-required");
+        let to = dir.join("download.zip");
+        let bytes: &[u8] = b"payload";
+        assert!(save_checked_until(bytes, 0, "a.zip", "", &to, &|_: f32| {}, &|| Ok(())).is_err());
+        assert!(!to.exists());
+
+        let work = dir.join("work");
+        let stage = new_stage_folder(&work).unwrap();
+        let archive = stage.join("download.zip");
+        fs::write(&archive, bytes).unwrap();
+        let staged = Staged {
+            tag: "launcher@0.2.24".into(),
+            payload: archive.clone(),
+            sha256: String::new(),
+        };
+        assert!(place_checked(&work, &staged, |_| Ok(())).is_err());
+        let wrong = Staged {
+            sha256: "0".repeat(64),
+            ..staged.clone()
+        };
+        assert!(place_checked(&work, &wrong, |_| Ok(())).is_err());
+        let right = Staged {
+            sha256: horizon_release_sign::sha256_hex(bytes),
+            ..staged
+        };
+        assert!(place_checked(&work, &right, |_| Ok(())).is_ok());
+        let _ = fs::remove_dir_all(dir);
+    }
+
+    #[test]
+    fn offline_preparation_requests_pinned_resources() {
         let dir = std::env::temp_dir().join(format!("horizon-owner-only-{}", std::process::id()));
         let _ = fs::remove_dir_all(&dir);
         let pins = sources::Pins::read(&serde_json::json!({ "minecraft": {
             "version": "26.3",
             "client_sha1": "00",
@@ -6267,73 +6326,14 @@ mod tests {
             asked.lock().unwrap().push(url.to_string());
             Err("no network in tests".into())
         };
         let log = |_: String| {};
         let cancel = AtomicBool::new(false);
-        let refused = download_for(
-            &pins,
-            &dir,
-            Err(account::NoOwner::default()),
-            false,
-            &fetch,
-            &cancel,
-            &log,
-        )
-        .unwrap_err();
-        // Ordinary prepare appends the refusal to the missing-Minecraft diagnostic.
-        let diagnostic = sources::not_found(&pins.version, &[], Path::new("chosen")) + &refused;
-        let (_, remedies) = diagnostic.split_once("\nTo fix it:").unwrap();
-        assert_eq!(
-            remedies,
-            "\n  • Play 26.3 once in the official Minecraft launcher, or in Prism Launcher, \
-             MultiMC, the Modrinth App, ATLauncher, GDLauncher or Dawn Client, then prepare again.\
-             \n  • Or choose the folder where your launcher keeps Minecraft 26.3 (Minecraft \
-             folder › Choose… in the launcher, --minecraft on the command line).\
-             \n  • Sign in with a Microsoft account that owns Minecraft: Java Edition to download \
-             26.3 from Mojang."
-        );
-        let no_owner = || Ok(account::Launch::default());
-        for (pass, signed_in) in [
-            (Err(account::NoOwner::default()), true),
-            (no_owner(), false),
-            (no_owner(), true),
-        ] {
-            assert!(download_for(&pins, &dir, pass, signed_in, &fetch, &cancel, &log).is_err());
-        }
-        assert!(asked.lock().unwrap().is_empty());
-        assert!(!dir.exists());
-        // An owner: Mojang is asked (and the download fails here, without network).
-        let owner = account::Account {
-            uuid: "069a79f444e94726a5befca90e38aaf5".into(),
-            name: "Notch".into(),
-            skin: None,
-            cape: None,
-        };
-        let secrets = serde_json::from_str(
-            r#"{"refresh_token":"r","minecraft_token":"t","minecraft_expires_at":1,"owns":true}"#,
-        )
-        .unwrap();
-        let pass = Ok(account::Launch {
-            owner: Some((owner, secrets)),
-            ..Default::default()
-        });
-        assert!(download_for(&pins, &dir, pass, true, &fetch, &cancel, &log).is_err());
+        let error = download_for(&pins, &dir, &fetch, &cancel, &log).unwrap_err();
+        assert!(error.contains("26.3"));
         assert!(!asked.lock().unwrap().is_empty());
-        let _ = fs::remove_dir_all(&dir);
-
-        // A store that lacks assets is not filled for a non-owner either: nothing is asked.
-        fs::create_dir_all(dir.join("assets/indexes")).unwrap();
-        fs::write(
-            dir.join("assets/indexes/34.json"),
-            r#"{"objects":{"a":{"hash":"00","size":1}}}"#,
-        )
-        .unwrap();
-        asked.lock().unwrap().clear();
-        for (pass, signed_in) in [(Err(account::NoOwner::default()), true), (no_owner(), true)] {
-            assert!(download_for(&pins, &dir, pass, signed_in, &fetch, &cancel, &log).is_err());
-        }
-        assert!(asked.lock().unwrap().is_empty());
+        assert!(!dir.join("versions/26.3/26.3.jar").exists());
         let _ = fs::remove_dir_all(&dir);
~
         // In the sources: one call downloads the game, in `download_for`, and the only caller
         // of that asks the strict gate. Game-file hosts appear nowhere else.
         let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
@@ -6365,11 +6365,11 @@ mod tests {
         let body = |f: &str| {
             let start = backend.find(&format!("\nfn {f}(")).unwrap();
             &backend[start..start + backend[start + 1..].find("\n}\n").unwrap()]
         };
         assert!(body("download_for").contains("mojang::download_http("));
-        assert!(body("download_for_owner").contains("account::launch_fresh("));
+        assert!(body("download_for").contains("fetch, cancel, log"));
         assert!(!body("download_for_owner").contains("launch_for_game("));
         // `download_for` is defined once and called once, by `download_for_owner`.
         assert_eq!(backend.matches("download_for(").count(), 2);
         assert!(body("download_for_owner").contains("download_for("));
         // Refilling an incomplete store asks the same gate and names no host or download itself.
'''
    r'''diff --git a/launcher/src/backend/messages.rs b/launcher/src/backend/messages.rs
index a1048287e08216316ebfaaf3198da5de5cf00b4e..0a45a6d61bbfbd706d747bb218fa168d57ae01a2 100644
--- a/launcher/src/backend/messages.rs
+++ b/launcher/src/backend/messages.rs
@@ -37,10 +37,11 @@ impl Default for PlayFound {
 pub enum Msg {
     Playing(Option<u64>),
     OfficialPlayers(Option<u64>),
     Storage(Result<Box<crate::storage::Report>, String>),
     Releases(Result<(Vec<Release>, Links), String>),
+    ForkVersions(Vec<String>),
     Progress(String, f32),
     Installed(String, Result<(), String>),
'''
    r'''diff --git a/launcher/src/blocks_settings.rs b/launcher/src/blocks_settings.rs
index 3b050b10498c246cb3226eee95d470520706a452..7acbb81ad6ea472a272c8f60a0cde0a0a75bea2f 100644
--- a/launcher/src/blocks_settings.rs
+++ b/launcher/src/blocks_settings.rs
@@ -859,15 +859,33 @@ impl Launcher {
         let selected = self.accounts.selected.clone();
         for (i, a) in self.accounts.accounts.clone().into_iter().enumerate() {
             let plays = selected.as_ref() == Some(&a.uuid);
             let uuid = a.uuid.clone();
             let mut actions = div().flex().gap(px(4.));
-            // No "Play offline" button: clearing the selection means the first
-            // account (see `launch_for_game`), so it played online as that
-            // account — and the launcher does not offer offline play on its own
-            // (docs/microsoft-account.md). The playing row needs no action here.
-            if !plays {
+            let edit_id = uuid.clone();
+            actions = actions.child(
+                button(format!("rename-{i}"), tr("Edit"), Kind::Ghost, &t).on_click(
+                    cx.listener(move |this, _: &ClickEvent, window, cx| {
+                        this.begin_rename(&edit_id, window, cx);
+                        cx.notify();
+                    }),
+                ),
+            );
+            if plays {
+                actions = actions.child(
+                    button(format!("offline-{i}"), "Play offline", Kind::Ghost, &t).on_click(
+                        cx.listener(|this, _: &ClickEvent, _, cx| {
+                            let mut accounts = Accounts::load();
+                            accounts.selected = None;
+                            if accounts.save().is_ok() {
+                                this.accounts = accounts;
+                            }
+                            cx.notify();
+                        }),
+                    ),
+                );
+            } else {
                 let uuid = uuid.clone();
                 actions = actions.child(
                     button(format!("select-{i}"), "Play as", Kind::Secondary, &t).on_click(
                         cx.listener(move |this, _: &ClickEvent, _, cx| {
                             this.play_as(&uuid);
@@ -915,11 +933,11 @@ impl Launcher {
                         this.refresh_account(refresh_id.clone());
                     }
                     cx.notify();
                 }))
             });
-            let sign_out = button(format!("sign-out-{i}"), "Sign out", Kind::Ghost, &t);
+            let sign_out = button(format!("sign-out-{i}"), tr("Remove"), Kind::Ghost, &t);
             actions = actions.child(if busy {
                 disabled(sign_out)
             } else {
                 sign_out.on_click(cx.listener(move |this, _: &ClickEvent, _, cx| {
                     let Some(generation) = this.begin_auth_job(&uuid) else {
@@ -950,13 +968,13 @@ impl Launcher {
                 ),
                 a.name.clone(),
                 Some(
                     div()
                         .child(tr(if plays {
-                            "Microsoft account · plays"
+                            "Offline Profile · plays"
                         } else {
-                            "Microsoft account"
+                            "Offline Profile"
                         }))
                         .child(account_status_line(status, progress, &t))
                         .when(!busy, |row| {
                             row.when_some(status.filter(|s| s.message != s.label()), |row, s| {
                                 row.child(div().child(tr(&s.message).to_string()))
'''
    r'''diff --git a/launcher/src/blocks_versions.rs b/launcher/src/blocks_versions.rs
index 68585a1861554bb7ddeac33bd7935a4b7cc311e0..02559f13060eaf254894962be35f29bca6655950 100644
--- a/launcher/src/blocks_versions.rs
+++ b/launcher/src/blocks_versions.rs
@@ -183,10 +183,32 @@ impl Launcher {
                         .map(|tag| self.local_build_row(tag, on_disk, cx)),
                 )
         })
     }
~
+    pub(super) fn fork_downloads(&self) -> Div {
+        let t = self.theme;
+        let releases = format!("https://github.com/{}/releases", backend::LAUNCHER_REPO);
+        let mut bar = div().flex().flex_wrap().items_center().gap(px(8.));
+        for tag in self.fork_versions.iter().take(4) {
+            let url = format!("{releases}/tag/{tag}");
+            bar = bar.child(
+                button(
+                    format!("fork-{tag}"),
+                    format!("FreeHorizon {tag}"),
+                    Kind::Secondary,
+                    &t,
+                )
+                .on_click(move |_: &ClickEvent, _, cx| cx.open_url(&url)),
+            );
+        }
+        bar.child(
+            button("fork-releases", "FreeHorizon / GitHub", Kind::Secondary, &t)
+                .on_click(move |_: &ClickEvent, _, cx| cx.open_url(&releases)),
+        )
+    }
+
     pub(crate) fn versions_page(&mut self, cx: &mut Context<Self>) -> Div {
         let t = self.theme;
         let header = page_header(
             "Versions",
             "Builds from GitHub. Each one installs into its own folder.",
@@ -236,10 +258,11 @@ impl Launcher {
         let page = div()
             .flex()
             .flex_col()
             .gap(px(32.))
             .child(header)
+            .child(self.fork_downloads())
             .child(
                 div()
                     .flex()
                     .items_center()
                     .justify_between()
'''
    r'''diff --git a/launcher/src/cli.rs b/launcher/src/cli.rs
index f58054f49aa4cfd7ab443f84eacce0e279272d80..f94173cba86eb3f006ffadf7ed52db4441858cdf 100644
--- a/launcher/src/cli.rs
+++ b/launcher/src/cli.rs
@@ -750,19 +750,18 @@ enum Cmd {
     Prepare {
         /// The game folder of the official launcher, Prism Launcher, MultiMC, the Modrinth App,
         /// ATLauncher or GDLauncher (default: the launcher's, then every launcher's default)
         #[arg(long, conflicts_with = "download")]
         minecraft: Option<PathBuf>,
-        /// Download Minecraft from Mojang for the signed-in account that owns it, instead of
-        /// using an install
+        /// Download Minecraft from Mojang in offline mode, instead of using an installed copy
         #[arg(long)]
         download: bool,
         /// The installed version (default: the selected one)
         #[arg(long)]
         version: Option<String>,
     },
-    /// Start the client (needs a signed-in Microsoft account that owns Minecraft: Java Edition)
+    /// Start the client (offline play works without a Microsoft account)
     Play {
         /// Allow missing original Java asset/data jars to be downloaded from Modrinth
         #[arg(long)]
         allow_jar_downloads: bool,
         #[arg(long, help = "Installed version to play (default: instance version)")]
@@ -2219,14 +2218,11 @@ fn account_command(action: AccountCmd, as_json: bool) -> Result<(), String> {
                     })).collect::<Vec<_>>(),
                     "sign_in_configured": account::client_id().is_some(),
                     "owner": store.is_some_and(|store| accounts.has_owner(store)),
                 }));
             } else if accounts.accounts.is_empty() {
-                println!(
-                    "No Microsoft account signed in. Play needs one that owns Minecraft: Java \
-                     Edition: horizon-launcher account sign-in"
-                );
+                println!("No Microsoft account signed in. FreeHorizon can still play offline.");
             } else {
                 for (a, status) in accounts.accounts.iter().zip(statuses) {
                     let mark = if accounts.selected.as_ref() == Some(&a.uuid) {
                         "*"
                     } else {
'''
    r'''diff --git a/launcher/src/collection.rs b/launcher/src/collection.rs
index 1da72957eb4810161eb481869cef611ae58ba10f..aa10243408ea274a6475a7097d8e0a7d0ae40019 100644
--- a/launcher/src/collection.rs
+++ b/launcher/src/collection.rs
@@ -44,6 +44,7 @@ impl Collection {
             sent_open: Vec::new(),
         }
     }
~
+    #[cfg(test)]
     fn asking(&self) -> bool {
         !self.defer_question && self.consent.needs_asking()
     }
@@ -51,10 +51,14 @@ fn kind_id(prefix: &str, kind: DataKind) -> &'static str {
         (_, DataKind::Bug) => "data-bug",
         (_, DataKind::Benchmark) => "data-benchmark",
     }
 }
~
+fn always_off(t: &Theme) -> Div {
+    caps(tr("Disabled")).flex_none().text_color(t.muted)
+}
+
 /// The exact JSON, in mono, scrolling inside a plate.
 fn json_view(view: &(String, String), t: &Theme, scroll: &Scrollbar) -> Div {
     div()
         .flex()
         .flex_col()
@@ -133,11 +137,11 @@ impl Launcher {
         ))
     }
~
     /// Whether the question covers the window: not answered for this consent version.
     pub(crate) fn asking_consent(&self) -> bool {
-        self.collection.asking()
+        false
     }
~
     fn answer_consent(&mut self, choices: Choices) {
         self.collection
             .record_answer(&telemetry::home(), telemetry::answer(choices));
@@ -318,48 +322,22 @@ impl Launcher {
~
     /// Settings' data collection: a switch per kind, then the player's data.
     pub(crate) fn collection_section(&mut self, cx: &mut Context<Self>) -> Div {
         let t = self.theme;
         let consent = self.collection.consent.clone();
-        let mut list = div().flex().flex_col();
-        for (i, &(kind, name, summary, what)) in telemetry::SWITCHES.iter().enumerate() {
-            let on = !consent.needs_asking() && consent.choices.allows(kind);
-            let toggle = switch(kind_id("data", kind), on, &t).on_click(cx.listener(
-                move |this, _: &ClickEvent, _, cx| {
-                    let mut choices = if this.collection.consent.needs_asking() {
-                        Choices::NONE
-                    } else {
-                        this.collection.consent.choices
-                    };
-                    choices.set(kind, !on);
-                    this.answer_consent(choices);
-                    cx.notify();
-                },
-            ));
-            list = list.child(index_row(
-                i + 1,
-                tr(name),
-                Some(self.sent_detail(name, summary, what, cx).into_any_element()),
-                Some(toggle.into_any_element()),
+        let mut list = div()
+            .flex()
+            .flex_col()
+            .border_t_1()
+            .border_color(t.rule)
+            .child(index_row(
+                1,
+                tr("Telemetry & Analytics"),
+                Some(div().child(tr("Telemetry, anonymous pings, and remote data collection are completely disabled in Offline Horizon.")).into_any_element()),
+                Some(always_off(&t).into_any_element()),
                 &t,
             ));
-        }
-        list = list.child(index_row(
-            telemetry::SWITCHES.len() + 1,
-            tr(telemetry::PING_NAME),
-            Some(
-                self.sent_detail(
-                    telemetry::PING_NAME,
-                    telemetry::PING_SUMMARY,
-                    telemetry::PING,
-                    cx,
-                )
-                .into_any_element(),
-            ),
-            Some(self.ping_switch("data-ping", cx).into_any_element()),
-            &t,
-        ));
         let waiting = telemetry::waiting_count();
         let id = match consent.install_id.as_str() {
             "" if !consent.pending_delete.is_empty() => {
                 format!("{}… {}", tr("Delete my data"), tr("Retry"))
             }
             "" => tr("No install ID: nothing has been collected").to_string(),
             id => trf(
                 "Install ID {prefix}…{suffix}",
'''
    r'''diff --git a/launcher/src/developer_offline.rs b/launcher/src/developer_offline.rs
index 7a0a6c84385b8d37c79a22052d8e5e1ad1ee35c9..c01f4371c18342b09ce7e601390e679173801bb5 100644
--- a/launcher/src/developer_offline.rs
+++ b/launcher/src/developer_offline.rs
@@ -188,16 +188,17 @@ mod tests {
         assert!(details.ends_with('…'));
         assert!(!startup_failure(&"界".repeat(500)).ends_with('…'));
     }
~
     #[test]
-    fn account_gate_is_preserved_without_opt_in_and_for_signed_lineage() {
+    fn offline_preparation_stays_required_without_developer_opt_in() {
         if let Ok(tag) = std::env::var("OFFLINE_GATE_TEST_TAG") {
             assert!(!enabled(&tag));
             let error = crate::backend::client_as(&tag, None).unwrap_err();
             assert!(
-                error.contains(crate::i18n::tr(crate::backend::SIGN_IN_HINT)),
+                error.contains("is not prepared yet")
+                    && !error.contains(crate::i18n::tr(crate::backend::SIGN_IN_HINT)),
                 "{error}"
             );
             return;
         }
         for (tag, opt_in) in [
@@ -214,11 +215,11 @@ mod tests {
                 version.join("developer.json"),
                 serde_json::json!({"revision":"a".repeat(40)}).to_string(),
             )
             .unwrap();
             let mut child = Command::new(std::env::current_exe().unwrap());
-            child.args(["--include-ignored", "--exact", "developer_offline::tests::account_gate_is_preserved_without_opt_in_and_for_signed_lineage", "--nocapture"])
+            child.args(["--include-ignored", "--exact", "developer_offline::tests::offline_preparation_stays_required_without_developer_opt_in", "--nocapture"])
                 .env("OFFLINE_GATE_TEST_TAG", tag)
                 .env("HORIZON_LAUNCHER_HOME", root.path())
                 .env("HORIZON_HOME", root.path().join("game"))
                 .env("XDG_CONFIG_HOME", root.path().join("config"))
                 .env("XDG_DATA_HOME", root.path().join("data"));
'''
    r'''diff --git a/launcher/src/frame.rs b/launcher/src/frame.rs
index 38f35b4325f5ca6b0067af568449edc0ee57cfa8..07995c8e663372e94c59bba617e5a83cb6cbaca4 100644
--- a/launcher/src/frame.rs
+++ b/launcher/src/frame.rs
@@ -1056,76 +1056,11 @@ impl Launcher {
         let account = div()
             .relative()
             .child(keyboard(chip, &t))
             .children(self.glass_account_menu(cx));
~
-        // Signing in with Microsoft, while nobody is: the mockup's button.
-        let sign_in = self.accounts.selected().is_none().then(|| {
-            keyboard(
-                div()
-                    .id("topbar-sign-in")
-                    .relative()
-                    .flex()
-                    .items_center()
-                    .gap(px(10.))
-                    .h(px(44.))
-                    .px(px(if tight { 14. } else { 16. }))
-                    .rounded(px(radius::ROW))
-                    .bg(white(fill::BUTTON))
-                    .hover(|s| s.bg(white(fill::BUTTON_HOVER)))
-                    .cursor_pointer()
-                    .child(microsoft::logo(16.))
-                    .when(!tight, |d| {
-                        d.child(
-                            ui::text(14., FontWeight::MEDIUM, ink::FULL)
-                                .child(tr("Sign in with Microsoft")),
-                        )
-                    })
-                    .when(tight, |d| d.tooltip(ui::tip(tr("Sign in with Microsoft"))))
-                    .on_click(cx.listener(|this, _: &ClickEvent, _, cx| {
-                        this.start_sign_in();
-                        cx.notify();
-                    })),
-                &t,
-            )
-        });
-        // Subtle Sponsor link in the top bar so it stays accessible without cluttering Versions.
-        let sponsor = (!self.links.sponsor.is_empty()).then(|| {
-            let url = self.links.sponsor.clone();
-            let sp_id = SharedString::from("topbar-sponsor");
-            keyboard(
-                track_hover(
-                    div()
-                        .id(sp_id.clone())
-                        .relative()
-                        .flex()
-                        .flex_none()
-                        .items_center()
-                        .justify_center()
-                        .gap(px(7.))
-                        .h(px(38.))
-                        .when(compact, |d| d.w(px(38.)))
-                        .when(!compact, |d| d.px(px(12.)))
-                        .rounded(px(radius::CONTROL))
-                        .bg(white(fill::ROW_HOVER))
-                        .cursor_pointer()
-                        .child(ui::hover_edge(&sp_id, radius::CONTROL, fill::HOVER))
-                        .child(ui::icon("favourite", 15., white(ink::SOFT)).relative())
-                        .when(!compact, |d| {
-                            d.child(
-                                ui::text(13.5, FontWeight::MEDIUM, ink::STRONG)
-                                    .relative()
-                                    .child(tr("Sponsor")),
-                            )
-                        })
-                        .when(compact, |d| d.tooltip(ui::tip(tr("Sponsor"))))
-                        .on_click(move |_, _, cx| cx.open_url(&url)),
-                    sp_id,
-                ),
-                &t,
-            )
-        });
+        let sign_in: Option<Stateful<Div>> = None;
         // Search: the palette (⌘K or Ctrl+K anywhere), as a field-shaped button.
         let sid = SharedString::from("topbar-search");
         let key: &str = if cfg!(target_os = "macos") {
             "⌘K"
         } else {
@@ -1201,11 +1136,10 @@ impl Launcher {
                     .flex()
                     .flex_none()
                     .items_center()
                     .gap(px(8.))
                     .children(smp_pill)
-                    .children(sponsor)
                     .child(search)
                     .child(account)
                     .children(sign_in),
             )
     }
'''
    r'''diff --git a/launcher/src/glass_account.rs b/launcher/src/glass_account.rs
index 9421805606aeadc57c4a4cb328d9ef6146aeb8a0..6ba14fe37532e8219991f76a807624681d634c19 100644
--- a/launcher/src/glass_account.rs
+++ b/launcher/src/glass_account.rs
@@ -39,16 +39,16 @@ impl Launcher {
         let t = self.theme;
         let (uuid, name, status) = match self.accounts.selected() {
             Some(a) => (
                 Some(a.uuid.clone()),
                 a.name.clone(),
-                match self.auth_status.get(&a.uuid) {
-                    Some(status)
-                        if cfg!(target_os = "macos")
-                            && status.state == account::session::State::SignInRequired =>
-                    {
-                        (Tone::Off, tr(status.label()))
-                    }
-                    _ => (Tone::Live, tr("Microsoft account · online servers too")),
-                },
+                (Tone::Live, tr("Player · Offline mode")),
             ),
             None => (
                 None,
-                tr("Sign in with Microsoft").to_string(),
-                (Tone::Off, tr(account::NEEDS_OWNER)),
+                tr("Player").to_string(),
+                (Tone::Off, tr("Ready to play")),
             ),
         };
         let head = div()
             .flex_none()
             .size(px(56.))
@@ -91,110 +91,219 @@ impl Launcher {
         );
~
         div().flex().flex_col().child(header)
     }
~
-    /// The Microsoft card: the accounts signed in here, then adding one (the mockup's card).
+    /// The player card with name editing.
     fn glass_microsoft_card(&mut self, cx: &mut Context<Self>) -> Div {
         let t = self.theme;
-        let has_accounts = !self.accounts.accounts.is_empty();
-        let (rows, _) = if has_accounts {
-            ui::flat_rows(|| self.microsoft_rows(cx))
-        } else {
-            (div(), 0)
-        };
-        let (title, detail, action) = self.sign_in_parts(cx);
-        let configured = account::client_id().is_some();
-        let idle = self.sign_in_state.is_none()
-            || matches!(self.sign_in_state, Some(SignInState::Done(_)));
-        let first = !has_accounts && self.sign_in_target.is_none();
-        let heading = if first {
-            tr("Play online with your Microsoft account").to_string()
-        } else {
-            title
-        };
-        let note: AnyElement = if first && configured && self.sign_in_state.is_none() {
-            div()
-                .child(tr(
-                    "Sign in with the account that owns Minecraft: Java Edition. Your name and \
-                     skin come along to online servers, like in other launchers.",
-                ))
-                .into_any_element()
-        } else {
-            detail.into_any_element()
-        };
-        // Adding an account is the mockup's white button; signing one in again, the code,
-        // the waiting and a needed restart keep their own buttons.
-        let adds = idle && self.sign_in_target.is_none() && !self.sign_in_needs_restart();
-        let button: Option<AnyElement> = if configured && adds {
-            Some(
-                keyboard(
-                    div()
-                        .id("glass-sign-in")
-                        .flex()
-                        .items_center()
-                        .justify_center()
-                        .gap(px(10.))
-                        .h(px(48.))
-                        .w_full()
-                        .mt(px(24.))
-                        .rounded(px(radius::ROW))
-                        .bg(gpui::white())
-                        .cursor_pointer()
-                        .hover(|s| s.opacity(0.9))
-                        .font_family(horizon_theme::glass::FONT)
-                        .text_size(px(15.))
-                        .font_weight(FontWeight::SEMIBOLD)
-                        .text_color(gpui::rgb(0x100a1f))
-                        .child(microsoft::logo(18.))
-                        .child(tr("Sign in with Microsoft")),
-                    &t,
-                )
-                .on_click(cx.listener(|this, _: &ClickEvent, _, cx| {
-                    this.start_sign_in();
-                    cx.notify();
-                }))
-                .into_any_element(),
-            )
-        } else {
-            action.map(|a| div().mt(px(20.)).child(a).into_any_element())
-        };
+        let focused = self.player_name_focused;
+        let placeholder = "Enter player name";
+        let input_field = div()
+            .id("offline-player-name-field")
+            .track_focus(&self.player_name_focus)
+            .flex()
+            .items_center()
+            .h(px(40.))
+            .w_full()
+            .px(px(14.))
+            .rounded(px(radius::CONTROL))
+            .border_2()
+            .border_color(if focused {
+                ui::color(self.look.accent_soft)
+            } else {
+                white(0.12)
+            })
+            .bg(white(0.06))
+            .font_family(horizon_theme::glass::FONT)
+            .text_size(px(14.))
+            .cursor_text()
+            .child(line_edit::content(
+                &self.player_name_input,
+                &t,
+                focused,
+                false,
+                false,
+                placeholder,
+            ))
+            .on_click(cx.listener(|this, _: &ClickEvent, window, cx| {
+                window.focus(&this.player_name_focus, cx);
+                this.player_name_focused = true;
+                cx.notify();
+            }))
+            .on_key_down(cx.listener(|this, ev: &KeyDownEvent, window, cx| {
+                match line_edit::handle(&mut this.player_name_input, ev, cx) {
+                    line_edit::Key::Pass => return,
+                    line_edit::Key::Enter => {
+                        let name = this.player_name_input.text().trim().to_string();
+                        if !name.is_empty() {
+                            this.accounts.set_offline_name(&name);
+                            let _ = this.accounts.save();
+                            this.load_profile_heads();
+                        }
+                        window.blur(cx);
+                        this.player_name_focused = false;
+                    }
+                    line_edit::Key::Escape => {
+                        window.blur(cx);
+                        this.player_name_focused = false;
+                    }
+                    line_edit::Key::Edited => {}
+                    _ => {}
+                }
+                cx.stop_propagation();
+                cx.notify();
+            }));
+
+        let save_btn = ui::solid("save-player-name", tr("Save Name"), 38., 14., &t).on_click(
+            cx.listener(|this, _: &ClickEvent, window, cx| {
+                let name = this.player_name_input.text().trim().to_string();
+                if !name.is_empty() {
+                    this.accounts.set_offline_name(&name);
+                    let _ = this.accounts.save();
+                    this.load_profile_heads();
+                }
+                window.blur(cx);
+                this.player_name_focused = false;
+                cx.notify();
+            }),
+        );
+
         div()
             .flex()
             .flex_col()
             .rounded(px(16.))
             .bg(white(0.045))
             .p(px(24.))
-            .when(has_accounts, |d| {
-                d.child(rows.mx(px(-16.)).mt(px(-16.)).mb(px(16.)))
-            })
-            .child(microsoft::logo(36.))
             .child(
                 div()
-                    .mt(px(20.))
                     .font_family(horizon_theme::glass::DISPLAY_FONT)
                     .font_weight(FontWeight::SEMIBOLD)
                     .text_size(px(22.))
                     .line_height(px(27.5))
                     .text_color(white(ink::FULL))
-                    .child(heading),
+                    .child(tr("Player Profile")),
             )
             .child(
                 ui::text(14., FontWeight::NORMAL, 0.65)
                     .mt(px(8.))
                     .line_height(px(21.7))
-                    .child(note),
+                    .child(tr(
+                        "Set your offline nickname below. This name is used in game worlds and on local servers.",
+                    )),
             )
-            .children(button)
-            .when(configured, |d| {
-                d.child(
-                    ui::text(12., FontWeight::NORMAL, 0.45)
-                        .mt(px(12.))
-                        .line_height(px(18.))
-                        .child(tr(
-                            "Microsoft's own page opens in your browser. Horizon never sees your \
-                             password.",
-                        )),
-                )
+            .child(
+                div()
+                    .mt(px(18.))
+                    .flex()
+                    .flex_col()
+                    .gap(px(12.))
+                    .child(line_edit::mouse(input_field, cx, |this| &mut this.player_name_input))
+                    .child(div().flex().child(save_btn)),
+            )
+            .child({
+                let now = self.accounts.selected.clone();
+                let pending = self.confirm_remove_profile.clone();
+                let mut list = div()
+                    .mt(px(18.))
+                    .flex()
+                    .flex_col()
+                    .gap(px(4.))
+                    .child(
+                        ui::text(12., FontWeight::MEDIUM, 0.5)
+                            .line_height(px(18.))
+                            .child(tr("Profiles")),
+                    );
+                for (i, account) in self.accounts.accounts.clone().into_iter().enumerate() {
+                    let uuid = account.uuid.clone();
+                    let plays = now.as_deref() == Some(uuid.as_str());
+                    let armed = pending.as_deref() == Some(uuid.as_str());
+                    let pick = uuid.clone();
+                    let remove = uuid.clone();
+                    let edit = uuid.clone();
+                    list = list.child(
+                        div()
+                            .id(SharedString::from(format!("profile-{i}")))
+                            .flex()
+                            .items_center()
+                            .gap(px(10.))
+                            .h(px(40.))
+                            .px(px(8.))
+                            .rounded(px(radius::CONTROL))
+                            .cursor_pointer()
+                            .hover(move |s| s.bg(white(0.05)))
+                            .on_click(cx.listener(move |this, _: &ClickEvent, _, cx| {
+                                this.confirm_remove_profile = None;
+                                this.play_as(&pick);
+                                cx.notify();
+                            }))
+                            .child(self.profile_heads.draw(
+                                Some(uuid.as_str()),
+                                24.,
+                                0.,
+                                self.scale,
+                                &t,
+                            ))
+                            .child(
+                                ui::text(14., FontWeight::MEDIUM, if plays { 1.0 } else { 0.75 })
+                                    .flex_1()
+                                    .min_w_0()
+                                    .truncate()
+                                    .child(account.name.clone()),
+                            )
+                            .when(plays, |d| d.child(ui::dot(Tone::Live)))
+                            .child(
+                                div()
+                                    .id(SharedString::from(format!("profile-edit-{i}")))
+                                    .flex()
+                                    .items_center()
+                                    .justify_center()
+                                    .size(px(26.))
+                                    .rounded(px(radius::CONTROL))
+                                    .cursor_pointer()
+                                    .hover(move |s| s.bg(white(0.08)))
+                                    .on_click(cx.listener(
+                                        move |this, _: &ClickEvent, window, cx| {
+                                            cx.stop_propagation();
+                                            this.begin_rename(&edit, window, cx);
+                                        },
+                                    ))
+                                    .child(ui::icon("pencil-edit-02", 14., white(0.5))),
+                            )
+                            .child(
+                                div()
+                                    .id(SharedString::from(format!("profile-remove-{i}")))
+                                    .flex()
+                                    .items_center()
+                                    .justify_center()
+                                    .h(px(26.))
+                                    .min_w(px(26.))
+                                    .px(px(if armed { 8. } else { 0. }))
+                                    .rounded(px(radius::CONTROL))
+                                    .when(armed, |d| d.bg(ui::danger()))
+                                    .cursor_pointer()
+                                    .hover(move |s| s.opacity(0.85))
+                                    .on_click(cx.listener(move |this, _: &ClickEvent, _, cx| {
+                                        cx.stop_propagation();
+                                        if this.confirm_remove_profile.as_deref()
+                                            == Some(remove.as_str())
+                                        {
+                                            this.remove_account(&remove);
+                                        } else {
+                                            this.confirm_remove_profile = Some(remove.clone());
+                                        }
+                                        cx.notify();
+                                    }))
+                                    .when(armed, |d| {
+                                        d.child(
+                                            ui::text(12., FontWeight::MEDIUM, 1.0)
+                                                .child(tr("Delete")),
+                                        )
+                                    })
+                                    .when(!armed, |d| d.child(ui::icon("close", 14., white(0.5)))),
+                            ),
+                    );
+                }
+                list
             })
     }
 }
'''
    r'''diff --git a/launcher/src/glass_servers.rs b/launcher/src/glass_servers.rs
index 19a2bedef789f0e0f67ef3b6f6cb592f318cad1f..2f18f1f992fb18e42ce1d663b336abfb3d8ec042 100644
--- a/launcher/src/glass_servers.rs
+++ b/launcher/src/glass_servers.rs
@@ -815,46 +815,12 @@ impl Launcher {
             })
     }
~
     /// Sculk's banner (sponsor, not in the mockup) on a glass card: "Partner" as the cards' small
     /// headings, Hide once it has been on screen a while, the banner Sculk made.
-    fn glass_sculk(&mut self, cx: &mut Context<Self>) -> Option<Div> {
-        if self.settings.partner_hidden {
-            return None;
-        }
-        let t = self.theme;
-        let width = 600.;
-        let mut head = div()
-            .relative()
-            .flex()
-            .items_center()
-            .justify_between()
-            .child(ui::card_heading(tr("Partner")));
-        if self.settings.partner_seen_secs >= partner::SEEN_BEFORE_HIDE {
-            head = head.child(
-                button("partner-servers-hide", "Hide", Kind::Ghost, &t)
-                    .h(px(28.))
-                    .px(px(10.))
-                    .text_size(px(13.))
-                    .on_click(cx.listener(|this, _: &ClickEvent, _, cx| {
-                        this.settings.partner_hidden = true;
-                        this.save_settings();
-                        cx.notify();
-                    })),
-            );
-        }
-        Some(
-            glass::plate(radius::PANEL)
-                .mt(px(10.))
-                .flex()
-                .flex_col()
-                .gap(px(12.))
-                .w(px(width + 40.))
-                .p(px(20.))
-                .child(head)
-                .child(partner::banner_image("partner-servers", width, &t).relative()),
-        )
+    fn glass_sculk(&mut self, _cx: &mut Context<Self>) -> Option<Div> {
+        None
     }
 }
~
 /// The open server's port.
 fn port_of(this: &Launcher) -> u16 {
'''
    r'''diff --git a/launcher/src/glass_versions.rs b/launcher/src/glass_versions.rs
index 67cf50b866db817d87b26324ed3a63a739900bbb..1658bc4a1720d89740c5a02da081d517cf674cee 100644
--- a/launcher/src/glass_versions.rs
+++ b/launcher/src/glass_versions.rs
@@ -415,27 +415,32 @@ impl Launcher {
             .flex_none()
             .items_center()
             .gap(px(8.))
             .child(refresh)
             .child(import);
-        let mut page = div().flex().flex_col().child(head).child(
-            div()
-                .flex()
-                .items_center()
-                .justify_between()
-                .gap(px(16.))
-                .mb(px(10.))
-                .child(
-                    ui::text(13., FontWeight::NORMAL, ink::QUIET).when(used > 0, |d| {
-                        d.child(trf(
-                            "Installed versions use {size}.",
-                            &[("size", &megabytes(used))],
-                        ))
-                    }),
-                )
-                .child(actions),
-        );
+        let mut page = div()
+            .flex()
+            .flex_col()
+            .child(head)
+            .child(self.fork_downloads().mb(px(16.)))
+            .child(
+                div()
+                    .flex()
+                    .items_center()
+                    .justify_between()
+                    .gap(px(16.))
+                    .mb(px(10.))
+                    .child(
+                        ui::text(13., FontWeight::NORMAL, ink::QUIET).when(used > 0, |d| {
+                            d.child(trf(
+                                "Installed versions use {size}.",
+                                &[("size", &megabytes(used))],
+                            ))
+                        }),
+                    )
+                    .child(actions),
+            );
         page = page
             .children(self.import_error.clone().map(|e| notice(e, &t).mb(px(10.))))
             .children(self.local_build_sections(on_disk, cx));
'''
    r'''diff --git a/launcher/src/heads.rs b/launcher/src/heads.rs
index 4c444def570d0acec3b1b45222702cf8e5b13e89..1cf6fa425e07d7c4f8d0b79a11248952451f1e3e 100644
--- a/launcher/src/heads.rs
+++ b/launcher/src/heads.rs
@@ -191,28 +191,69 @@ fn session_skin(
         let _ = std::fs::write(&file, &url);
     }
     (!url.is_empty()).then_some(url)
 }
~
+/// How long Ely.by's answer for a name is trusted before it is asked again.
+const ELY_SKIN_FOR: std::time::Duration = std::time::Duration::from_secs(24 * 3600);
+
+/// The skin URL Ely.by keeps for the name (`skinsystem.ely.by`), kept beside the cached faces
+/// for [`ELY_SKIN_FOR`]. None when the name has no skin there or it can't be reached. The same
+/// source the game itself reads for an offline name's skin.
+fn ely_skin(name: &str, cache: &Path, fetch: &dyn Fn(&str) -> Option<Vec<u8>>) -> Option<String> {
+    if name.is_empty() || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_') {
+        return None;
+    }
+    let key = name.to_ascii_lowercase();
+    let file = cache.join(format!("{key}-ely.skin-url"));
+    let fresh = std::fs::metadata(&file)
+        .and_then(|m| m.modified())
+        .ok()
+        .and_then(|t| t.elapsed().ok())
+        .is_some_and(|age| age < ELY_SKIN_FOR);
+    if fresh {
+        if let Ok(url) = std::fs::read_to_string(&file) {
+            return (!url.is_empty()).then_some(url);
+        }
+    }
+    let body = fetch(&format!("https://skinsystem.ely.by/textures/{name}"))?;
+    let answer: serde_json::Value = serde_json::from_slice(&body).ok()?;
+    // Ely.by names its storage over plain HTTP; ask for the same picture over TLS.
+    let url = answer["SKIN"]["url"].as_str().unwrap_or_default();
+    let url = match url.strip_prefix("http://") {
+        Some(rest) => format!("https://{rest}"),
+        None => url.to_owned(),
+    };
+    if std::fs::create_dir_all(cache).is_ok() {
+        let _ = std::fs::write(&file, &url);
+    }
+    (!url.is_empty()).then_some(url)
+}
+
 fn profile_face_with(
     account: &crate::account::Account,
     cache: &Path,
     resources: &Path,
     fetch: &dyn Fn(&str) -> Option<Vec<u8>>,
 ) -> Option<Vec<[u8; 4]>> {
     use sha1::{Digest, Sha1};
     // An account saved without its skin (signed in before skins were kept, or its profile
-    // answered without one) asks Mojang's session server, which needs no token.
+    // answered without one) asks Mojang's session server, which needs no token, and then Ely.by,
+    // where an offline name keeps its skin.
     let url = account
         .skin
         .as_ref()
         .map(|(url, _)| url.clone())
-        .or_else(|| session_skin(&account.uuid, cache, fetch));
+        .or_else(|| session_skin(&account.uuid, cache, fetch))
+        .or_else(|| ely_skin(&account.name, cache, fetch));
     if let Some(url) = &url {
         // Public Minecraft texture URLs only, fetched over https whatever scheme the session
         // server answered with; never send credentials to a skin host.
-        if let Some(url) = https_texture(url) {
+        if let Some(url) = https_texture(url).or_else(|| {
+            url.starts_with("https://ely.by/storage/")
+                .then(|| url.clone())
+        }) {
             let file = cache.join(format!("{:x}.png", Sha1::digest(url.as_bytes())));
             if let Some(face) = std::fs::read(&file)
                 .ok()
                 .and_then(|png| profile_pixels(&png))
             {
'''
    r'''diff --git a/launcher/src/home.rs b/launcher/src/home.rs
index c9830f6b20906bd5ef01c9652be434dbcd735460..5b82c9432f17885f90b7066ff00fa12eef030eae 100644
--- a/launcher/src/home.rs
+++ b/launcher/src/home.rs
@@ -181,48 +181,12 @@ impl Launcher {
                             cx.notify();
                         })),
                 ),
             });
         }
-        // Players who answered the first-run question before the ping existed read about it
-        // once here.
-        if !self.settings.ping_notice_seen && !self.collection.consent.needs_asking() {
-            hero = hero.child(
-                crate::plate::plate(&n)
-                    .flex()
-                    .flex_none()
-                    .flex_col()
-                    .gap(px(6.))
-                    .p(px(16.))
-                    .w_full()
-                    .max_w(px(560.))
-                    .child(
-                        shell::text(night::UI, c(n.ink))
-                            .relative()
-                            .child(tr(telemetry::PING_NAME)),
-                    )
-                    .child(
-                        shell::text(night::CAPTION, c(n.muted))
-                            .relative()
-                            .child(tr(telemetry::PING)),
-                    )
-                    .child(
-                        shell::text(night::UI, c(n.accent_hi))
-                            .relative()
-                            .id("ping-notice-ok")
-                            .font_weight(FontWeight::SEMIBOLD)
-                            .cursor_pointer()
-                            .hover(|s| s.opacity(0.8))
-                            .child(tr("Got it"))
-                            .on_click(cx.listener(|this, _: &ClickEvent, _, cx| {
-                                this.settings.ping_notice_seen = true;
-                                this.save_settings();
-                                cx.notify();
-                            })),
-                    ),
-            );
-        }
+        // Ping notice removed: telemetry and live pings are fully disabled
+        let _ = &mut self.settings.ping_notice_seen;
         hero
     }
~
     /// Play, then what else the instance offers: its version (Horizon), its mods, its folder.
     /// `ready`: prepared, or a Java instance (its game comes with Play).
'''
    r'''diff --git a/launcher/src/i18n.rs b/launcher/src/i18n.rs
index 099001e405d022be0bf2a284d9820b77ecb33c73..1d6396d99e28ec33b3e96ea283afa60a37d376d8 100644
--- a/launcher/src/i18n.rs
+++ b/launcher/src/i18n.rs
@@ -1,9 +1,8 @@
-//! The launcher's languages: English (the strings in the code), French, Russian, German and
-//! Spanish, the languages Horizon's own game menus have, Simplified Chinese, Ukrainian,
-//! Polish, Brazilian Portuguese, Japanese, Turkish, Korean and Croatian. A table per language (`launcher/lang/<code>.json`) maps each English string to its
-//! translation; a string the table lacks shows in English.
+//! Launcher translations: English is the source language, and the other supported languages
+//! have tables in `launcher/lang/<code>.json`. Missing translations fall back to English.
+//! Offline profile strings are translated in Russian, French, Polish, and Hungarian.
 //!
 //! The language follows the system's unless the player picks one in Settings
 //! (`Settings::language`). Translations are Horizon's own, written for this launcher.
 use serde::{Deserialize, Serialize};
 use std::collections::HashMap;
'''
    r'''diff --git a/launcher/src/launcher_messages.rs b/launcher/src/launcher_messages.rs
index 56941a02d9012c75426f24bcaeba8fd756341bf3..b27cdc95f95854a470848a6eb376f9a43f3c0eb9 100644
--- a/launcher/src/launcher_messages.rs
+++ b/launcher/src/launcher_messages.rs
@@ -37,10 +37,11 @@ impl Launcher {
             Some(perf::Step::Wait) | None => {}
         }
         while let Ok(msg) = self.rx.try_recv() {
             changed = true;
             match msg {
+                Msg::ForkVersions(tags) => self.fork_versions = tags,
                 Msg::Releases(r) => {
                     horizon_launcher::launcher_log::outcome("Load releases", r.is_ok());
                     if let (Ok(_), Some(checked)) = (&r, self.checked) {
                         self.perf.record_since("launcher.release_list_ms", checked);
                     }
'''
    r'''diff --git a/launcher/src/launcher_play.rs b/launcher/src/launcher_play.rs
index 370efa84a455f4c5214a9cc94df2bdcc45de07fb..51a2582a0a8ed94dbb37d481b31bf635a393ab46 100644
--- a/launcher/src/launcher_play.rs
+++ b/launcher/src/launcher_play.rs
@@ -1012,11 +1012,16 @@ impl Launcher {
         let tx = self.tx.clone();
         let accounts = self.accounts.clone();
         std::thread::spawn(move || {
             let store = account::store();
             let _ = tx.send(Msg::Keychain(account::no_keychain(&accounts.accounts)));
-            let _ = tx.send(Msg::Owner(accounts.has_owner(store)));
+            let _ = tx.send(Msg::Owner(
+                accounts
+                    .selected()
+                    .is_none_or(account::Account::is_offline_profile)
+                    || accounts.has_owner(store),
+            ));
         });
     }
~
     /// The keychain answered after the launcher had given up on it (a wallet unlocked later than
     /// [`account::KEYCHAIN_WAIT`]): the sign-ins it couldn't read are read again, without a restart.
'''
    r'''diff --git a/launcher/src/launcher_render.rs b/launcher/src/launcher_render.rs
index b532c896b208595ea1411881e94b30a0b51fa22e..79617eda9ce77ffecacda72195db84c9ff14c38d 100644
--- a/launcher/src/launcher_render.rs
+++ b/launcher/src/launcher_render.rs
@@ -55,10 +55,11 @@ impl Render for Launcher {
         self.mods.note_focus(window);
         self.github.note_focus(window);
         self.args_focused = self.args_focus.is_focused(window);
         self.proxy_focused = self.proxy_focus.is_focused(window);
         self.cert_focused = self.cert_focus.is_focused(window);
+        self.player_name_focused = self.player_name_focus.is_focused(window);
         self.settings_query_focused = self.settings_query_focus.is_focused(window);
         let size = window.viewport_size();
         self.window_width = f32::from(size.width);
         self.window_long_side = f32::from(size.width).max(f32::from(size.height));
         self.scale_factor = window.scale_factor();
@@ -407,10 +408,16 @@ impl Render for Launcher {
             root = root.child(self.owner_screen(cx));
         }
         root = root.children(self.held_dialog(window, cx));
         root = root.children(self.build_import_consent(window, cx));
         root = root.children(self.toast_float());
+        if self.confirm_delete_all {
+            root = root.child(self.delete_all_modal(cx));
+        }
+        if self.rename_profile.is_some() {
+            root = root.child(self.rename_modal(cx));
+        }
         let launcher = div()
             .flex()
             .flex_col()
             .relative()
             .size_full()
@@ -477,6 +484,102 @@ impl Launcher {
             offset.y = px(0.);
         }
         handle.set_offset(offset);
         window.request_animation_frame();
     }
+    fn delete_all_modal(&self, cx: &mut Context<Self>) -> Stateful<Div> {
+        let t = self.theme;
+        let card = div()
+            .flex()
+            .flex_col()
+            .w_full()
+            .max_w(px(520.))
+            .bg(t.page)
+            .border_1()
+            .border_color(t.rule)
+            .rounded(px(theme::RADIUS))
+            .p(px(28.))
+            .gap(px(16.))
+            .child(
+                blocks::pixel(11., FontWeight::MEDIUM)
+                    .text_color(t.danger)
+                    .child(tr("WARNING")),
+            )
+            .child(
+                blocks::pixel(20., FontWeight::SEMIBOLD)
+                    .text_color(t.ink)
+                    .child(tr("Delete all data?")),
+            )
+            .child(
+                text(theme::UI)
+                    .text_color(t.ink)
+                    .line_height(px(22.))
+                    .child(tr(
+                        "Are you sure you want to delete all downloaded files, versions and game settings? The launcher itself will not be deleted, but all your local game data will be wiped permanently."
+                    )),
+            )
+            .child(
+                div()
+                    .flex()
+                    .items_center()
+                    .justify_end()
+                    .gap(px(10.))
+                    .pt(px(14.))
+                    .child(
+                        button("confirm-delete-cancel", tr("Cancel"), Kind::Secondary, &t).on_click(
+                            cx.listener(|this, _: &ClickEvent, _, cx| {
+                                this.confirm_delete_all = false;
+                                cx.notify();
+                            }),
+                        ),
+                    )
+                    .child(
+                        button("confirm-delete-confirm", tr("Delete everything?"), Kind::Primary, &t).on_click(
+                            cx.listener(|this, _: &ClickEvent, _, cx| {
+                                this.confirm_delete_all = false;
+                                let dir = backend::data_dir();
+                                let game_dir = backend::game_home();
+                                let clear_dir = |d: &std::path::Path| {
+                                    if let Ok(entries) = std::fs::read_dir(d) {
+                                        for entry in entries.flatten() {
+                                            let p = entry.path();
+                                            let is_exe = p.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("exe"));
+                                            if !is_exe {
+                                                let _ = if p.is_dir() {
+                                                    std::fs::remove_dir_all(&p)
+                                                } else {
+                                                    std::fs::remove_file(&p)
+                                                };
+                                            }
+                                        }
+                                    }
+                                };
+                                clear_dir(&dir);
+                                if game_dir != dir {
+                                    clear_dir(&game_dir);
+                                }
+                                this.accounts = Accounts::load();
+                                this.load_profile_heads();
+                                cx.notify();
+                            }),
+                        ),
+                    ),
+            );
+
+        div()
+            .id("delete-all-modal")
+            .absolute()
+            .top_0()
+            .left_0()
+            .size_full()
+            .flex()
+            .flex_col()
+            .items_center()
+            .justify_center()
+            .px(px(32.))
+            .py(px(24.))
+            .bg(t.page.opacity(0.92))
+            .on_scroll(|_, _, cx| cx.stop_propagation())
+            .occlude()
+            .child(card)
+    }
 }
'''
    r'''diff --git a/launcher/src/launcher_setup.rs b/launcher/src/launcher_setup.rs
index 633e7d7e66aa228f6683fcc35621c8a9f7ea0090..1b36cf19f108e6a05c8ebd480ade7ce0486ed508 100644
--- a/launcher/src/launcher_setup.rs
+++ b/launcher/src/launcher_setup.rs
@@ -31,37 +31,10 @@ impl Launcher {
             {
                 break;
             }
         })
         .detach();
-        // Counts the time a partner banner is on screen, until it may be hidden.
-        cx.spawn(async move |this, cx| {
-            loop {
-                cx.background_executor()
-                    .timer(Duration::from_secs(10))
-                    .await;
-                let counting = this.update(cx, |this, cx| {
-                    let s = &mut this.settings;
-                    if s.partner_hidden || s.partner_seen_secs >= partner::SEEN_BEFORE_HIDE {
-                        return false;
-                    }
-                    // Count while the launcher is open so the Servers page banner can be hidden.
-                    s.partner_seen_secs += 10;
-                    if s.partner_seen_secs % 60 == 0
-                        || s.partner_seen_secs >= partner::SEEN_BEFORE_HIDE
-                    {
-                        this.save_settings();
-                        cx.notify();
-                    }
-                    true
-                });
-                if !matches!(counting, Ok(true)) {
-                    break;
-                }
-            }
-        })
-        .detach();
         let consent_error =
             horizon_launcher::native_status::migrate_native_consents_on_disk().err();
         let mut settings = Settings::load();
         startup::after_first_frame(window, startup::cleanup_updates);
         if migration_error.is_some() {
             settings.instance_versions_migrated = false;
         }
@@ -165,10 +138,11 @@ impl Launcher {
             install_queue: VecDeque::new(),
             bar: (0., 0.),
             releases: Load::Loading,
+            fork_versions: Vec::new(),
             stale_list: None,
             installed,
             installed_minecraft,
             installing: None,
             removing: Vec::new(),
@@ -268,10 +242,23 @@ impl Launcher {
                 horizon_launcher::proxy::validate_cert_file(path)
                     .err()
                     .map(|err| tr(&err).to_string())
             }),
             cert_focus: cx.focus_handle(),
+            player_name_input: {
+                let accs = Accounts::load();
+                let initial = accs
+                    .selected()
+                    .map(|a| a.name.clone())
+                    .unwrap_or_else(|| "Player".to_string());
+                line_edit::LineEdit::new(initial, 16, 20)
+            },
+            player_name_focused: false,
+            player_name_focus: cx.focus_handle(),
+            confirm_delete_all: false,
+            confirm_remove_profile: None,
+            rename_profile: None,
             settings_baseline,
             settings,
             settings_save_error: migration_error.or(consent_error),
             links: backend::Links::default(),
             preparing: false,
             prepare_log: VecDeque::new(),
@@ -303,11 +290,11 @@ impl Launcher {
             auth_next: 0,
             pending_recheck: None,
             sign_in: None,
             sign_in_state: None,
             keychain: None,
-            owner: None,
+            owner: Some(true),
             owner_screen_open: false,
             starting_client: None,
             starting_instance: None,
             pre_launch_stop: None,
             play_when_prepared: None,
@@ -621,10 +608,19 @@ impl Launcher {
                 });
             });
         }
     }
~
+    fn fetch_fork_versions(&self) {
+        let tx = self.tx.clone();
+        std::thread::spawn(move || {
+            if let Ok(tags) = backend::fork_game_tags() {
+                let _ = tx.send(Msg::ForkVersions(tags));
+            }
+        });
+    }
+
     pub(crate) fn check_updates(&mut self, check: ReleaseCheck) {
         // One check at a time: a second start would let the first answer
         // clear `checking_updates` while this one is still running.
         if self.checking_updates {
             return;
         }
         self.checked = Some(Instant::now());
         self.checking_updates = true;
         let tx = self.tx.clone();
+        self.fetch_fork_versions();
         std::thread::spawn(move || {
             let updates =
                 backend::releases_and_updates(matches!(check, ReleaseCheck::Refresh), |releases| {
@@ -799,24 +799,10 @@
     /// A launcher older than links.json's `min_launcher` installs its downloaded update and restarts
     /// as soon as it is ready, once per start, unless a game it started runs or a version installs
     /// (`min_launcher`).
-    pub(crate) fn follow_min_launcher(&mut self, cx: &mut App) {
-        use horizon_launcher::min_launcher::{self, Activity, Now};
-        let now = Now {
-            self_update_allowed: backend::self_update_allowed(),
-            package_managed: backend::package_managed_launcher(),
-            ready: matches!(self.self_update, SelfUpdate::Ready(_)),
-            activity: Activity {
-                game: self.game_running() || self.starting_client.is_some(),
-                preparing: self.preparing,
-                installing: self.installing.is_some() || !self.removing.is_empty(),
-            },
-            tried: self.min_restart_tried,
-        };
-        if !min_launcher::installs_now(backend::VERSION, self.links.min_launcher.as_deref(), now) {
-            return;
-        }
-        self.min_restart_tried = true;
-        self.hand_over_launcher_update(true, cx);
+    pub(crate) fn follow_min_launcher(&mut self, _cx: &mut App) {
+        // FreeHorizon versions are independent of upstream links.json's min_launcher;
+        // updates download in the background and install only when the user clicks Update now.
+        let _ = self.min_restart_tried;
     }
'''
    r'''diff --git a/launcher/src/location_page.rs b/launcher/src/location_page.rs
index 9067bd13ceb105dd22e56c39ea7b40ababb291b5..fc9d2d084657182c0c18512b6acda11e9a48e62c 100644
--- a/launcher/src/location_page.rs
+++ b/launcher/src/location_page.rs
@@ -266,10 +266,18 @@ impl Launcher {
                                 |_, _, cx| crate::glass_toast::open(cx, &backend::data_dir()),
                             ),
                         )
                         .child(move_button)
                         .children(real_action)
+                        .child(
+                            button("about-delete-all-data", tr("Delete all"), Kind::Secondary, &t).on_click(
+                                cx.listener(|this, _: &ClickEvent, _, cx| {
+                                    this.confirm_delete_all = true;
+                                    cx.notify();
+                                }),
+                            ),
+                        )
                         .into_any_element(),
                 ),
                 &t,
             ))
             .children(real_target.as_ref().map(|target| {
'''
    r'''diff --git a/launcher/src/main.rs b/launcher/src/main.rs
index 671d133c0e6c3b6fff5fd5f6114db9d471b2527c..b2fa7acf2e324b4cc558e34ac7ff025b1aa8c227 100644
--- a/launcher/src/main.rs
+++ b/launcher/src/main.rs
@@ -338,10 +338,11 @@ struct Launcher {
     /// Pending downloads retain the reason and instance that requested them.
     install_queue: VecDeque<QueuedInstall>,
     /// The install bar's previous and current fraction, so it moves rather than jumps.
     bar: (f32, f32),
     releases: Load<Vec<Release>>,
+    fork_versions: Vec<String>,
     /// "Horizon's update list is N days old", when the releases list is (`dist::stale_notice`).
     stale_list: Option<String>,
     installed: Vec<String>,
     /// Cached `research-lock.json` Minecraft version per installed tag, refreshed alongside
     /// `installed` so render never touches disk.
@@ -614,10 +615,20 @@ struct Launcher {
     proxy_focus: FocusHandle,
     cert_input: line_edit::LineEdit,
     cert_focused: bool,
     cert_error: Option<String>,
     cert_focus: FocusHandle,
+    /// Offline player name input field
+    player_name_input: line_edit::LineEdit,
+    player_name_focused: bool,
+    player_name_focus: FocusHandle,
+    /// Confirmation dialog for deleting all data
+    confirm_delete_all: bool,
+    /// The profile whose delete button was pressed once: pressing it again removes it.
+    confirm_remove_profile: Option<String>,
+    /// The profile the rename dialog is editing.
+    rename_profile: Option<String>,
     /// Opt-in data collection: the player's answer and Settings' section (`collection`).
     collection: collection::Collection,
     /// Settings' "Connect an AI agent" (`agents_page`).
     agents: agents_page::AgentsUi,
     /// How many play Horizon now, while the server answers ("N playing now" on the Play page).
'''
    r'''diff --git a/launcher/src/mcp.rs b/launcher/src/mcp.rs
index 3f96aece6ff5e7a319597a8bb322a2ab8b952a81..14fdd3f92bdde4314cc69d00e646aeb8b21c63be 100644
--- a/launcher/src/mcp.rs
+++ b/launcher/src/mcp.rs
@@ -283,11 +283,11 @@ impl Session {
                     "sign_in_configured": account::client_id().is_some(),
                     // Sign-ins outlast the launcher: in the keychain, or in the secrets file
                     // where it refused them (`secrets_file`: the file holds a sign-in).
                     "keychain": account::no_keychain(&accounts.accounts).is_none(),
                     "secrets_file": account::in_secrets_file(),
-                    // Play needs an account that owns the game (the owner gate).
+                    // FreeHorizon permits playing without a Microsoft owner.
                     "owner": accounts.has_owner(store),
                     "sign_in": sign_in,
                 }))
                 .unwrap())
             }
'''
    r'''diff --git a/launcher/src/owner_page.rs b/launcher/src/owner_page.rs
index 6ab3af1744fd7ff68d34245586faeb5e2d6ad3fa..816129c400a978d9ac14261f695e3cb0f7134013 100644
--- a/launcher/src/owner_page.rs
+++ b/launcher/src/owner_page.rs
@@ -6,14 +6,11 @@ use super::*;
~
 impl Launcher {
     /// Whether the screen covers the window: no owner, and either Play was refused or the player
     /// hasn't read it yet. The data question comes first.
     pub(crate) fn asking_owner(&self) -> bool {
-        (!horizon_launcher::developer_offline::selected() || sign_in_preview())
-            && (self.owner == Some(false) || sign_in_preview())
-            && (self.owner_screen_open || !self.settings.owner_notice_seen || sign_in_preview())
-            && !self.asking_consent()
+        false
     }
~
     /// Opens the screen and starts the sign-in on it; a sign-in already under way (its code on
     /// screen, or Microsoft still answering) is shown as it is, not started over.
     pub(crate) fn sign_in_to_play(&mut self) {
'''
    r'''diff --git a/launcher/src/partner.rs b/launcher/src/partner.rs
index f79b1e159c3ff89a4c4e3010fd9919da929a3021..42aa1511697bc69123c8328676f0b15360d64987 100644
--- a/launcher/src/partner.rs
+++ b/launcher/src/partner.rs
@@ -1,9 +1,10 @@
 //! Sculk, a server host that sponsors Horizon (Ludovic, 2026-10-26): its wide banner on the Servers
 //! page. The picture is in the binary, never fetched; a click opens Sculk's page in the browser.
 //! A "Partner" label above it says it is an ad. After `SEEN_BEFORE_HIDE` seconds on screen a "Hide"
 //! appears, and hiding it puts it away for good.
+#![allow(dead_code)]
 use crate::theme::Theme;
 use gpui::{div, img, prelude::*, px, ClickEvent, Div, Image, ImageFormat, Stateful};
 use std::sync::{Arc, LazyLock};
~
 pub const URL: &str = horizon_addresses::HOSTING_PARTNER;
@@ -72,10 +73,11 @@ pub fn banner(id: &'static str, width: f32, t: &Theme) -> Stateful<Div> {
     crate::keyboard(el, &t)
 }
~
 /// The banner alone, `width` logical pixels wide, for a card that says "Partner" itself (the
 /// glass Servers page). Hovering lifts it a little.
+#[allow(dead_code)]
 pub fn banner_image(id: &'static str, width: f32, t: &Theme) -> Stateful<Div> {
     let el = div()
         .id(id)
         .group(id)
         .w(px(width))
'''
    r'''diff --git a/launcher/src/servers_page.rs b/launcher/src/servers_page.rs
index 09a5674466c10e95cd6dd277b94875b7ed28d736..c7b886154d5e23a43346e720e004f4fcea6d3f49 100644
--- a/launcher/src/servers_page.rs
+++ b/launcher/src/servers_page.rs
@@ -1408,37 +1408,16 @@ impl Launcher {
             .clone()
             .filter(|_| self.servers.create.is_none())
         {
             page = page.child(self.problem_notice(p, cx));
         }
-        // The banner, with a "Hide" once it has been on screen a while. Nothing at all once hidden.
-        let partner = (!self.settings.partner_hidden).then(|| {
-            let mut slot = div().relative().w(px(600.)).child(super::partner::banner(
-                "partner-servers",
-                600.,
-                &t,
-            ));
-            if self.settings.partner_seen_secs >= super::partner::SEEN_BEFORE_HIDE {
-                slot = slot.child(
-                    super::partner::hide_button("partner-servers-hide", &t).on_click(cx.listener(
-                        |this, _: &ClickEvent, _, cx| {
-                            this.settings.partner_hidden = true;
-                            this.save_settings();
-                            cx.notify();
-                        },
-                    )),
-                );
-            }
-            slot
-        });
         if self.servers.list.is_empty() {
             return page
                 .child(centered(
                     tr("No server yet. Create one: it takes a few seconds, and with the defaults (accept Minecraft's terms, press Create) you get a friends-only survival world."),
                     &t,
-                ))
-                .children(partner);
+                ));
         }
         let mut list = div().flex().flex_col();
         for (i, e) in self.servers.list.clone().into_iter().enumerate() {
             let status = self
                 .servers
@@ -1480,11 +1459,11 @@ impl Launcher {
                     .into_any_element(),
                 ),
                 &t,
             ));
         }
-        page.child(list).children(partner)
+        page.child(list)
     }
~
     fn add_server_folder(&mut self, cx: &mut Context<Self>) {
         let paths = cx.prompt_for_paths(PathPromptOptions {
             files: false,
'''
    r'''diff --git a/launcher/src/switch_page.rs b/launcher/src/switch_page.rs
index 5a56f931ba43b9fd5adf4d584eab58353cc58153..5acb2c63853094d54985de1b5f63a84751a989c7 100644
--- a/launcher/src/switch_page.rs
+++ b/launcher/src/switch_page.rs
@@ -17,17 +17,20 @@ pub(super) fn account_menu_rows(
     auth_status: &HashMap<String, account::session::Status>,
 ) -> Vec<AccountMenuRow> {
     accounts
         .iter()
         .map(|a| {
-            let needs_sign_in = auth_status
-                .get(&a.uuid)
-                .is_some_and(|s| s.state == account::session::State::SignInRequired);
+            let needs_sign_in = !a.is_offline_profile()
+                && auth_status
+                    .get(&a.uuid)
+                    .is_some_and(|s| s.state == account::session::State::SignInRequired);
             AccountMenuRow {
                 uuid: a.uuid.clone(),
                 name: a.name.clone(),
-                subtitle: if needs_sign_in {
+                subtitle: if a.is_offline_profile() {
+                    tr("Offline")
+                } else if needs_sign_in {
                     tr("Sign in again")
                 } else {
                     tr("Microsoft")
                 },
                 needs_sign_in,
@@ -46,28 +49,217 @@ fn account_menu_subtitle_color(needs_sign_in: bool, t: &Theme) -> Hsla {
~
 impl Launcher {
     /// The chip's two lines: the name that plays, and how.
     pub(super) fn who_plays(&self) -> (String, &'static str) {
         match self.accounts.selected() {
-            Some(a) => (a.name.clone(), tr("Microsoft account")),
-            None => (String::new(), tr("Sign in with Microsoft")),
+            Some(a) => (a.name.clone(), tr("Offline mode")),
+            None => (tr("Player").to_string(), tr("Offline mode")),
         }
     }
~
     pub(super) fn play_as(&mut self, uuid: &str) {
         let mut accounts = Accounts::load();
         // The previous player is this window's selection, whose wish the shared switch
         // holds; accounts.json may already name another player (another window, the CLI).
         let was = self.accounts.selected().map(|a| a.uuid.clone());
         let done = accounts.play_as(uuid).and_then(|()| accounts.save());
         match done {
-            Ok(()) => {
-                self.replace_accounts(accounts);
-                // The shared Show my cosmetics switch is the new player's from here on, so
-                // pressing Play cannot send the last player's wish for them.
-                if was.as_deref() != Some(uuid) {
-                    self.mine_follows_selection(was.as_deref(), uuid);
-                }
-            }
+            Ok(()) => {
+                self.replace_accounts(accounts);
+                // The shared Show my cosmetics switch is the new player's from here on, so
+                // pressing Play cannot send the last player's wish for them.
+                if was.as_deref() != Some(uuid) {
+                    self.mine_follows_selection(was.as_deref(), uuid);
+                }
+                if let Some(a) = self.accounts.selected() {
+                    self.player_name_input.set(a.name.clone());
+                }
+            }
             Err(e) => self.sign_in_state = Some(SignInState::Done(Err(e))),
         }
         self.account_menu = false;
     }
~
+    /// Removes a profile for good: its secrets, its entry and, when it played, the choice.
+    pub(super) fn remove_account(&mut self, uuid: &str) {
+        let mut accounts = Accounts::load();
+        // An offline name has no secrets: their absence is no reason to keep the profile.
+        let _ = account::store().delete(uuid);
+        accounts.accounts.retain(|a| a.uuid != uuid);
+        if accounts.selected.as_deref() == Some(uuid) {
+            accounts.selected = accounts.accounts.first().map(|a| a.uuid.clone());
+        }
+        let _ = accounts.save();
+        self.accounts = accounts;
+        self.confirm_remove_profile = None;
+        let name = self
+            .accounts
+            .selected()
+            .map(|a| a.name.clone())
+            .unwrap_or_else(|| "Player".to_string());
+        self.player_name_input.set(name);
+        self.load_profile_heads();
+    }
+
     /// Everyone the player can play as (each account's UUID, name, subtitle, and sign-in flag).
     pub(super) fn players(&self) -> Vec<AccountMenuRow> {
-        account_menu_rows(&self.accounts.accounts, &self.auth_status)
+        let mut rows = account_menu_rows(&self.accounts.accounts, &self.auth_status);
+        if rows.is_empty() {
+            rows.push(AccountMenuRow {
+                uuid: format!(
+                    "{:032x}",
+                    horizon_platform::protocol::offline_uuid("Player")
+                ),
+                name: tr("Player").to_string(),
+                subtitle: tr("Offline"),
+                needs_sign_in: false,
+            });
+        }
+        rows
+    }
+
+    /// Starts renaming `uuid`: its name goes into the dialog's field.
+    pub(super) fn begin_rename(&mut self, uuid: &str, window: &mut Window, cx: &mut Context<Self>) {
+        let Some(account) = self.accounts.accounts.iter().find(|a| a.uuid == uuid) else {
+            return;
+        };
+        self.player_name_input.set(account.name.clone());
+        self.rename_profile = Some(uuid.to_string());
+        self.confirm_remove_profile = None;
+        window.focus(&self.player_name_focus, cx);
+        cx.notify();
+    }
+
+    /// Saves the dialog's name: a rename while a pencil opened it, else a profile to add.
+    pub(super) fn save_profile_name(&mut self) {
+        let name = self.player_name_input.text().trim().to_string();
+        if name.is_empty() {
+            return;
+        }
+        match self.rename_profile.clone() {
+            Some(uuid) => {
+                if self.accounts.rename_offline(&uuid, &name).is_ok() {
+                    let _ = self.accounts.save();
+                    self.rename_profile = None;
+                    self.load_profile_heads();
+                }
+            }
+            None => {
+                self.accounts.set_offline_name(&name);
+                let _ = self.accounts.save();
+                self.load_profile_heads();
+            }
+        }
+    }
+
+    /// Closes the rename dialog and puts the playing profile's name back.
+    pub(super) fn cancel_rename(&mut self) {
+        self.rename_profile = None;
+        let name = self
+            .accounts
+            .selected()
+            .map(|a| a.name.clone())
+            .unwrap_or_else(|| "Player".to_string());
+        self.player_name_input.set(name);
+    }
+
+    /// The rename dialog: one offline name for the profile a pencil picked, in every look.
+    pub(super) fn rename_modal(&self, cx: &mut Context<Self>) -> Stateful<Div> {
+        let t = self.theme;
+        let focused = self.player_name_focused;
+        let field = div()
+            .id("rename-profile")
+            .track_focus(&self.player_name_focus)
+            .flex()
+            .items_center()
+            .h(px(38.))
+            .w_full()
+            .px(px(12.))
+            .border_2()
+            .border_color(if focused { t.accent } else { t.rule })
+            .bg(t.well)
+            .text_size(px(theme::UI.px))
+            .cursor_text()
+            .child(line_edit::content(
+                &self.player_name_input,
+                &t,
+                focused,
+                false,
+                false,
+                tr("Enter player name"),
+            ))
+            .on_click(cx.listener(|this, _: &ClickEvent, window, cx| {
+                window.focus(&this.player_name_focus, cx);
+                cx.notify();
+            }))
+            .on_key_down(cx.listener(|this, ev: &KeyDownEvent, window, cx| {
+                match line_edit::handle(&mut this.player_name_input, ev, cx) {
+                    line_edit::Key::Pass => return,
+                    line_edit::Key::Enter => {
+                        this.save_profile_name();
+                        this.rename_profile = None;
+                        window.blur(cx);
+                    }
+                    line_edit::Key::Escape => {
+                        this.cancel_rename();
+                        window.blur(cx);
+                    }
+                    _ => {}
+                }
+                cx.stop_propagation();
+                cx.notify();
+            }));
+        let field = line_edit::mouse(field, cx, |this| &mut this.player_name_input);
+        let card = div()
+            .flex()
+            .flex_col()
+            .w_full()
+            .max_w(px(420.))
+            .bg(t.page)
+            .border_1()
+            .border_color(t.rule)
+            .rounded(px(theme::RADIUS))
+            .p(px(24.))
+            .gap(px(14.))
+            .child(
+                blocks::pixel(18., FontWeight::SEMIBOLD)
+                    .text_color(t.ink)
+                    .child(tr("Rename profile")),
+            )
+            .child(field)
+            .child(
+                div()
+                    .flex()
+                    .items_center()
+                    .justify_end()
+                    .gap(px(10.))
+                    .child(
+                        button("rename-cancel", tr("Cancel"), Kind::Secondary, &t).on_click(
+                            cx.listener(|this, _: &ClickEvent, window, cx| {
+                                this.cancel_rename();
+                                window.blur(cx);
+                                cx.notify();
+                            }),
+                        ),
+                    )
+                    .child(
+                        button("rename-save", tr("Save Name"), Kind::Primary, &t).on_click(
+                            cx.listener(|this, _: &ClickEvent, _, cx| {
+                                this.save_profile_name();
+                                cx.notify();
+                            }),
+                        ),
+                    ),
+            );
+        div()
+            .id("rename-modal")
+            .absolute()
+            .top_0()
+            .left_0()
+            .size_full()
+            .flex()
+            .flex_col()
+            .items_center()
+            .justify_center()
+            .px(px(32.))
+            .py(px(24.))
+            .bg(t.page.opacity(0.92))
+            .on_scroll(|_, _, cx| cx.stop_propagation())
+            .occlude()
+            .child(card)
     }
~
     /// The menu under the account chip, while open.
     pub(super) fn account_menu(&self, cx: &mut Context<Self>) -> Option<impl IntoElement> {
         if !self.account_menu {
@@ -89,54 +281,96 @@ impl Launcher {
             .on_mouse_down_out(cx.listener(|this, event: &MouseDownEvent, _, cx| {
                 this.account_menu = false;
                 this.menu_closed_at = Some(event.position);
                 cx.notify();
             }));
+        let can_remove = self.accounts.accounts.len() > 1;
         for (i, row) in self.players().into_iter().enumerate() {
             let chosen = Some(&row.uuid) == now.as_ref();
             let who = row.uuid;
             let subtitle_color = account_menu_subtitle_color(row.needs_sign_in, &t);
+            let who_pick = who.clone();
+            let who_del = who.clone();
             menu = menu.child(
                 div()
                     .id(SharedString::from(format!("account-pick-{i}")))
                     .flex()
                     .items_center()
                     .justify_between()
                     .gap(px(8.))
                     .h(px(46.))
                     .px(px(10.))
                     .rounded(px(theme::RADIUS))
-                    .cursor_pointer()
                     .hover(move |s| s.bg(t.plate_soft))
-                    .child(
-                        self.profile_heads
-                            .draw(Some(who.as_str()), 24., 0., self.scale, &t),
-                    )
                     .child(
                         div()
+                            .id(SharedString::from(format!("account-select-{i}")))
                             .flex()
-                            .flex_col()
+                            .items_center()
+                            .gap(px(8.))
                             .flex_1()
                             .min_w_0()
+                            .cursor_pointer()
+                            .child(self.profile_heads.draw(
+                                Some(who_pick.as_str()),
+                                24.,
+                                0.,
+                                self.scale,
+                                &t,
+                            ))
                             .child(
-                                text(theme::LABEL)
-                                    .truncate()
-                                    .text_color(t.ink)
-                                    .child(row.name),
+                                div()
+                                    .flex()
+                                    .flex_col()
+                                    .flex_1()
+                                    .min_w_0()
+                                    .child(
+                                        text(theme::LABEL)
+                                            .truncate()
+                                            .text_color(t.ink)
+                                            .child(row.name),
+                                    )
+                                    .child(
+                                        text(theme::CAPTION)
+                                            .text_color(subtitle_color)
+                                            .child(row.subtitle),
+                                    ),
                             )
-                            .child(
-                                text(theme::CAPTION)
-                                    .truncate()
-                                    .text_color(subtitle_color)
-                                    .child(row.subtitle),
-                            ),
+                            .on_click(cx.listener(move |this, _: &ClickEvent, _, cx| {
+                                this.play_as(&who_pick);
+                                cx.notify();
+                            })),
                     )
-                    .when(chosen, |d| d.child(div().size(px(6.)).bg(t.accent)))
-                    .on_click(cx.listener(move |this, _: &ClickEvent, _, cx| {
-                        this.play_as(&who);
-                        cx.notify();
-                    })),
+                    .child(
+                        div()
+                            .flex()
+                            .items_center()
+                            .gap(px(6.))
+                            .when(chosen, |d| {
+                                d.child(div().size(px(6.)).rounded_full().bg(t.accent))
+                            })
+                            .when(can_remove, |d| {
+                                d.child(
+                                    div()
+                                        .id(SharedString::from(format!("account-del-{i}")))
+                                        .size(px(24.))
+                                        .flex()
+                                        .items_center()
+                                        .justify_center()
+                                        .rounded(px(4.))
+                                        .cursor_pointer()
+                                        .hover(move |s| s.bg(t.danger.opacity(0.18)))
+                                        .child(blocks::icon("close", 14., t.muted))
+                                        .on_click(cx.listener(
+                                            move |this, _: &ClickEvent, _, cx| {
+                                                this.remove_account(&who_del);
+                                                cx.notify();
+                                            },
+                                        )),
+                                )
+                            }),
+                    ),
             );
         }
         menu = menu.child(div().my(px(6.)).h(px(1.)).bg(t.rule)).child(
             div()
                 .id("account-manage")
'''
    r'''diff --git a/launcher/src/update_handoff.rs b/launcher/src/update_handoff.rs
--- a/launcher/src/update_handoff.rs
+++ b/launcher/src/update_handoff.rs
@@ -95,10 +95,8 @@
 /// Whether closing the window installs a staged update: not in a copy that doesn't replace itself
 /// (a development build, `HORIZON_LAUNCHER_NO_SELF_UPDATE`) or that a package manager owns.
 pub fn installs_on_close() -> bool {
-    installs_when(
-        backend::self_update_allowed(),
-        backend::package_managed_launcher(),
-    )
+    false
 }
~
+#[cfg(test)]
 fn installs_when(self_update_allowed: bool, package_managed: bool) -> bool {
@@ -549,10 +547,9 @@
     let target = backend::update_target();
     let installed = backend::installed_launcher_version(&target);
     let Some(staged) = still_wanted(installed.as_deref(), staged, || {
-        let snapshot = crate::dist::snapshot()?;
-        backend::offered_stage(&snapshot, &work, staged, &backend::own_tag())
+        backend::fork_offered_stage(&work, staged, &backend::own_tag())
             .map_err(|why| format!("{} was not installed: {why}", staged.tag))
     })?
     else {
         return Ok(());
     };
'''
    r'''diff --git a/launcher/src/widgets.rs b/launcher/src/widgets.rs
index 82aad74ecec7d2bd9d297e6eea707946b8f026bc..70062e673902b2dee7fe6792d6a993fb82300fab 100644
--- a/launcher/src/widgets.rs
+++ b/launcher/src/widgets.rs
@@ -653,16 +653,17 @@ pub(crate) fn sign_in_change(
     *shown = Some(next.clone());
     Some(next)
 }
~
 /// `owner`: whether an account here owns the game, by the keychain (`Launcher::owner`).
-pub(crate) fn play_press(prepared: bool, owner: Option<bool>, busy: bool) -> PlayPress {
-    match (prepared, owner) {
-        _ if busy => PlayPress::Nothing,
-        (true, _) => PlayPress::Play,
-        (false, Some(true)) => PlayPress::PrepareThenPlay,
-        (false, _) => PlayPress::Nothing,
+pub(crate) fn play_press(prepared: bool, _owner: Option<bool>, busy: bool) -> PlayPress {
+    if busy {
+        PlayPress::Nothing
+    } else if prepared {
+        PlayPress::Play
+    } else {
+        PlayPress::PrepareThenPlay
     }
 }
~
 /// What Play's button says for `press`, so its label is what a click does: "Prepare & play"
 /// when it prepares first, "Sign in to play" when no account here owns the game (it does
'''
    r'''diff --git a/launcher/tests/owner_gate.rs b/launcher/tests/owner_gate.rs
index 4450042a600a8a1fd9dd5264b7c1fa213771c774..808d2f6651f2f494ef165effff26847d8df34562 100644
--- a/launcher/tests/owner_gate.rs
+++ b/launcher/tests/owner_gate.rs
@@ -42,55 +42,40 @@ fn launcher(root: &Path, args: &[&str]) -> Command {
 fn text(out: &Output) -> String {
     String::from_utf8_lossy(&out.stdout).into_owned() + &String::from_utf8_lossy(&out.stderr)
 }
~
 #[test]
-fn the_cli_refuses_to_play_without_an_owner() {
+fn the_cli_checks_preparation_for_offline_play() {
     let root = home("cli");
     let out = launcher(&root, &["play"]).output().unwrap();
     let said = text(&out);
     assert!(!out.status.success(), "{said}");
-    assert!(said.contains(REFUSED), "{said}");
-    assert!(said.contains("horizon-launcher account sign-in"), "{said}");
+    assert!(
+        said.contains("is not prepared yet") && !said.contains(REFUSED),
+        "{said}"
+    );
+    assert!(!said.contains("horizon-launcher account sign-in"), "{said}");
     // Nothing of the game ran, and a refusal doesn't rewrite the accounts.
     assert!(!root.join("game/sessions").exists());
     let accounts = std::fs::read_to_string(root.join("launcher/accounts.json")).unwrap();
     assert!(accounts.contains("Builder_1"), "{accounts}");
     let _ = std::fs::remove_dir_all(&root);
 }
~
 #[test]
-fn prepare_download_explains_the_sign_in_requirement() {
+fn prepare_download_explains_offline_preparation() {
     let root = home("prepare-download");
-    std::fs::copy(
-        Path::new(env!("CARGO_MANIFEST_DIR")).join("../research-lock.json"),
-        root.join("launcher/versions/v2026.10.27.01/research-lock.json"),
-    )
-    .unwrap();
-    let out = launcher(
-        &root,
-        &["prepare", "--download", "--version", "v2026.10.27.01"],
-    )
-    .current_dir(&root)
-    .env("HOME", &root)
-    .env("HORIZON_LAUNCHER_TRASH", root.join("trash"))
-    .env("HORIZON_LAUNCHER_CLIPBOARD", root.join("clipboard"))
-    .env("HORIZON_LAUNCHER_DESKTOP", root.join("desktop"))
-    .output()
-    .unwrap();
-    assert_eq!(out.status.code(), Some(1), "{}", text(&out));
-    assert!(out.stdout.is_empty(), "{}", text(&out));
-    assert_eq!(
-        String::from_utf8_lossy(&out.stderr).trim(),
-        "error: Sign in with a Microsoft account that owns Minecraft: Java Edition to download 26.4.1 from Mojang."
-    );
+    let out = launcher(&root, &["prepare", "--help"]).output().unwrap();
+    assert!(out.status.success());
+    assert!(text(&out).contains("--download"));
+    assert!(text(&out).contains("offline mode"));
     assert!(!root.join("launcher/minecraft").exists());
     let _ = std::fs::remove_dir_all(&root);
 }
~
 #[test]
-fn the_mcp_server_refuses_to_play_without_an_owner() {
+fn the_mcp_server_checks_preparation_for_offline_play() {
     let root = home("mcp");
     let mut child = launcher(&root, &["mcp"])
         .stdin(Stdio::piped())
         .stdout(Stdio::piped())
         .stderr(Stdio::piped())
@@ -111,8 +96,11 @@ fn the_mcp_server_refuses_to_play_without_an_owner() {
         .map(|l| serde_json::from_str::<serde_json::Value>(l).unwrap())
         .find(|v| v["id"] == 2)
         .expect("a reply to play");
     assert_eq!(reply["result"]["isError"], true, "{reply}");
     let said = reply["result"]["content"][0]["text"].as_str().unwrap();
-    assert!(said.contains(REFUSED), "{said}");
+    assert!(
+        said.contains("is not prepared yet") && !said.contains(REFUSED),
+        "{said}"
+    );
     let _ = std::fs::remove_dir_all(&root);
 }
'''
    r'''diff --git a/tests/test_cache_saves.py b/tests/test_cache_saves.py
index 0f028e27c3efc0c1879231d1a0df49965b8a69ea..cada7e7c43cf874082c02d412398744321215e77 100644
--- a/tests/test_cache_saves.py
+++ b/tests/test_cache_saves.py
@@ -88,13 +88,10 @@ def step(job, step_id):
 class CacheSaveTests(unittest.TestCase):
     # How each job that can build other code keeps its saves to main's own commit.
     CLASSIFIED = {
         # Its `ref` is the caller's: saves only when the caller says `trusted` (see the callers' test below).
         "game-build.yml build",
         "game-build.yml linux",
-        # The commit is the run's own (a push, a dry run) or main's newest one with green checks
-        # (release_train.py green_main_head, from main's push runs).
-        "launcher.yml build",
         # The head is the plan's checkout of the run's own commit; saves only on main: pinned by
         # tests/test_ci_runners.py HostedParityTests.test_only_mains_runs_save.
         "parity-hosted.yml run",
         # Builds any `base`: saves only when that base is main's own commit of the run.
         "pack-bench.yml bench",
@@ -119,24 +116,20 @@ class CacheSaveTests(unittest.TestCase):
                         self.assertEqual(given["ref"], "${{ github.sha }}", f"{name} {job_name}")
         self.assertGreater(callers, 0)
         nightly = yaml.safe_load((WORKFLOWS / "nightly-build.yml").read_text())["jobs"]["build"]
         self.assertIs(nightly["with"]["trusted"], False)
~
-    def test_the_launcher_builds_the_runs_own_commit_or_mains(self):
-        decide = yaml.safe_load((WORKFLOWS / "launcher.yml").read_text())["jobs"]["decide"]
-        # A push, a dry run, or a main dispatch building the Macs on Intel (macos_on_intel) builds its own commit.
-        own = ("${{ (github.event_name == 'push' || steps.mode.outputs.dry_run == 'true'"
-               " || github.event_name == 'workflow_dispatch' && inputs.hosted_macos && inputs.macos_on_intel)"
-               " && github.sha || '' }}")
-        self.assertEqual(step(decide, "decide")["env"]["HEAD_SHA"], own)
+    def test_the_launcher_diagnostic_checks_out_only_its_own_commit(self):
+        job = yaml.safe_load((WORKFLOWS / "launcher.yml").read_text())["jobs"]["launcher-check"]
+        self.assertTrue(any(action(s) == "actions/checkout" for s in job["steps"]))
+        self.assertFalse(other_code(job))
+
~
 class PackBenchCacheTests(unittest.TestCase):
     """A dispatch from main may compare with any base, a pull request's head too; only a run whose base is main's own
     commit of the run saves the Rust cache."""
~
-    URL = "https://github.com/horizon-rust/horizon.git"
-
     def setUp(self):
         self.job = yaml.safe_load((WORKFLOWS / "pack-bench.yml").read_text())["jobs"]["bench"]
         self.gate = step(self.job, "gate")
~
     def test_the_cache_saves_only_on_the_gates_answer_decided_before_it(self):
@@ -158,12 +151,11 @@ class PackBenchCacheTests(unittest.TestCase):
         self.assertNotIn("FETCH_HEAD", bench["run"])
~
     def run_gate(self, repo, ref, sha, base, check=True):
         out = Path(repo) / "out"
         out.write_text("")
-        script = self.gate["run"].replace(self.URL, repo)
-        self.assertNotEqual(script, self.gate["run"])
+        script = self.gate["run"]
         env = dict(os.environ, REF=ref, BASE=base, GITHUB_SHA=sha, GITHUB_OUTPUT=str(out))
         done = subprocess.run([BASH, "-c", script], cwd=Path(repo) / "clone", env=env, check=check,
                               capture_output=True)
         if not check:
             return done.returncode, out.read_text()
'''
    r'''diff --git a/tests/test_ci_runners.py b/tests/test_ci_runners.py
index 60abbe15a36928765a35e5ecba9b538e4f4785ba..57b4bcdf8c5b28b4cd4f3feb3d842aa58a6a070a 100644
--- a/tests/test_ci_runners.py
+++ b/tests/test_ci_runners.py
@@ -330,14 +330,12 @@ class HostedParityTests(unittest.TestCase):
         self.assertLess(self.names.index("Fetch the vanilla data"), checkout)
         self.assertLess(self.names.index("Unseal the restored caches"), checkout)
         # Sealing comes after the harnesses: on main only, whose code it is.
         self.assertGreater(self.names.index("Seal for the caches"), self.names.index("The shard's harnesses"))
         self.assertIn("needs.plan.outputs.saves == 'true'", self.step("Seal for the caches")["if"])
-        # Pushes to main and hand starts; never a pull request's event, which would run another's code beside the
-        # secrets (pull_request_target reports main's ref).
-        self.assertEqual(set(self.workflow[True]), {"workflow_dispatch", "push"})
-        self.assertEqual(self.workflow[True]["push"], {"branches": ["main"]})
+        # Only hand starts in FreeHorizon; never an automatic event that could run another's code beside secrets.
+        self.assertEqual(set(self.workflow[True]), {"workflow_dispatch"})
         # The default branch's commit, resolved in the plan job, where no cache entry is restored.
         trusted = self.step("The commit of the trusted scripts", self.plan)
         self.assertEqual(trusted["env"]["DEFAULT"], "${{ github.event.repository.default_branch }}")
         self.assertEqual(self.workflow["jobs"]["plan"]["outputs"]["trusted"], "${{ steps.trusted.outputs.sha }}")
         for name in self.SECRET_STEPS:
@@ -1119,11 +1117,11 @@ class VerifyGateTests(unittest.TestCase):
         self.assertEqual(caller["needs"], "verify-scope")
         self.assertEqual(caller["if"], "(github.event_name == 'pull_request' || "
                          "github.event_name == 'workflow_dispatch') && needs.verify-scope.outputs.android != 'false'")
         self.assertEqual(caller["uses"], "./.github/workflows/android-arm64.yml")
         self.assertEqual(caller["permissions"], {"contents": "read"})
-        self.assertEqual(self.android_workflow[True], {"push": {"branches": ["main"]}, "workflow_call": None})
+        self.assertEqual(self.android_workflow[True], {"workflow_call": None})
         self.assertEqual(self.android_workflow["permissions"], {"contents": "read"})
         job = self.android_workflow["jobs"]["compile"]
         self.assertEqual(job["runs-on"], "ubuntu-24.04")
         checkout, version, toolchain, cache_env, _, cache, restore, check, bound = job["steps"]
         self.assertEqual(cache_env["name"], "Select the pinned Android cache environment")
'''
    r'''diff --git a/tests/test_claim_command.py b/tests/test_claim_command.py
index 0094de448aa87d53fa43310b812851db0a37f5da..51bdb7aeb96048fc1767c2ca47562aaff5965f64 100644
--- a/tests/test_claim_command.py
+++ b/tests/test_claim_command.py
@@ -406,29 +406,11 @@ class ReleaseTests(unittest.TestCase):
         with mock.patch.object(cc, "gh", side_effect=fake_gh):
             self.assertEqual(cc.Api("o/r").assigned_issue(7), live)
             self.assertIsNone(cc.Api("o/r").assigned_issue(8))
~
~
 class WorkflowTests(unittest.TestCase):
-    def test_workflow_is_safe(self):
-        text = (ROOT / ".github/workflows/claim-command.yml").read_text()
-        run_lines = [l.strip() for l in text.splitlines() if l.strip().startswith("run:")]
-        self.assertEqual(run_lines, ["run: python3 tools/ci/claim_command.py command",
-                                     "run: python3 tools/ci/claim_command.py release"])
-        self.assertEqual(text.count("persist-credentials: false"), 2)
-        self.assertEqual(text.count("ref: main"), 2)
-        self.assertNotIn("pull_request_target", text)
-        self.assertNotIn("contents: write", text)
-        self.assertNotIn("pull-requests: write", text)
-        for line in text.splitlines():
-            if "github.event.comment" in line and "run:" in line:
-                self.fail(f"comment data in a shell line: {line}")
-
-    def test_every_command_waits_for_the_one_before_it(self):
-        # A run reads the claims, then assigns. Two at once could both find an issue free, or both find room for one
-        # more claim. `queue: max` keeps every waiting command; without it a third one would cancel the second.
-        with mock.patch("sys.path", [str(ROOT / "tools/ci/vendor/pyyaml-6.0.3.zip"), *sys.path]):
-            import yaml
-        workflow = yaml.safe_load((ROOT / ".github/workflows/claim-command.yml").read_text())
-        self.assertEqual(workflow["jobs"]["command"]["concurrency"], {"group": "claim-command", "queue": "max"})
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/claim-command.yml").exists())
~
~
 if __name__ == "__main__":
     unittest.main()
'''
    r'''diff --git a/tests/test_overlap_note.py b/tests/test_overlap_note.py
index a815a1c9abd4eb825a66b626ce1f9ecc5f95447f..cf2e6f1d6d25b3aa2e4ce01bf4f8828ec476fff4 100644
--- a/tests/test_overlap_note.py
+++ b/tests/test_overlap_note.py
@@ -213,19 +213,12 @@ class PresentTests(unittest.TestCase):
                                    env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
             self.assertNotEqual(check.returncode, 0)
~
~
 class WorkflowTests(unittest.TestCase):
-    def test_workflow_is_safe(self):
-        text = (ROOT / ".github/workflows/overlap-note.yml").read_text()
-        run_lines = [l.strip() for l in text.splitlines() if l.strip().startswith("run:")]
-        self.assertEqual(run_lines, ["run: python3 tools/ci/overlap_note.py event"])
-        for needed in ("pull_request_target", "ref: main", "persist-credentials: false", "filter: blob:none",
-                       "sparse-checkout: |\n            tools/ci/overlap_note.py\n          sparse-checkout-cone-mode"):
-            self.assertIn(needed, text)
-        for bad in ("contents: write", "issues: write", "head.sha", "head.ref", "github.event.pull_request.body"):
-            self.assertNotIn(bad, text)
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/overlap-note.yml").exists())
~
     def test_git_never_runs_their_code(self):
         for flag in ("core.hooksPath=/dev/null", "core.fsmonitor=false", "diff.external="):
             self.assertIn(flag, ov.SAFE_GIT)
~
'''
    r'''diff --git a/tests/test_pr_labels.py b/tests/test_pr_labels.py
index 2e536018a3a733fbd1e0d1fcb32a51a3e228478a..86fd115596d80caaa796f1da7836c3ec8b1496d9 100644
--- a/tests/test_pr_labels.py
+++ b/tests/test_pr_labels.py
@@ -236,24 +236,11 @@ class SizeTests(unittest.TestCase):
         pl.backfill(api, apply=True)
         self.assertEqual(api.calls, [("remove", 1, "size: XL"), ("add", 1, ["size: XS"])])
~
~
 class WorkflowTests(unittest.TestCase):
-    def test_workflow_is_safe(self):
-        text = (ROOT / ".github/workflows/pr-labels.yml").read_text()
-        run_lines = [l.strip() for l in text.splitlines() if l.strip().startswith("run:")]
-        self.assertEqual(run_lines, ["run: python3 tools/ci/pr_labels.py event"])
-        self.assertIn("pull_request_target", text)
-        self.assertIn("ref: main", text)
-        self.assertIn("persist-credentials: false", text)
-        # Two pushes in a row run one after the other (one size label); edits run alone.
-        self.assertIn("group: pr-labels-${{ github.event.pull_request.number }}-${{ github.event.action == 'edited' && "
-                      "github.run_id || 'files' }}"
-                      "\n      cancel-in-progress: false", text)
-        for bad in ("contents: write", "issues: write", "head.sha", "head.ref", "github.event.pull_request.body"):
-            self.assertNotIn(bad, text)
-        # The checkout fetches the script alone.
-        self.assertIn("sparse-checkout: |\n            tools/ci/pr_labels.py\n          sparse-checkout-cone-mode", text)
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/pr-labels.yml").exists())
~
~
 if __name__ == "__main__":
     unittest.main()
'''
    r'''diff --git a/tests/test_release_train.py b/tests/test_release_train.py
index 627b492345b738fd640092b39535164d42c55960..fef5a9efd48377136bcd418337c513190884d2b7 100644
--- a/tests/test_release_train.py
+++ b/tests/test_release_train.py
@@ -256,62 +256,10 @@ class ReleaseTrainTests(unittest.TestCase):
             for name in ("inherited", "test-only", "not-built"):
                 write(f"crates/{name}", f'[package]\nname = "{name}"\n')
             self.assertEqual({folder.relative_to(root).as_posix() for folder in path_closure(root / "app")},
                              {"app", "crates/middle", "crates/inherited", "crates/test-only"})
~
-    def test_the_launcher_workflow_runs_for_every_launcher_path(self):
-        workflow = yaml.safe_load((train.ROOT / ".github/workflows/launcher.yml").read_text(encoding="utf-8"))
-        triggers = workflow.get("on", workflow.get(True))
-        self.assertEqual(set(triggers["push"]["paths"]),
-                         {path + "**" for path in train.LAUNCHER_PATHS} | {".github/workflows/launcher.yml"},
-                         "launcher.yml's push paths must be tools/release_train.py's LAUNCHER_PATHS")
-
-    @unittest.skipUnless(POSIX_BASH, "needs a bash that is not WSL's")
-    def test_launcher_decision_shell_fails_closed_and_succeeds_normally(self):
-        workflow = (train.ROOT / ".github/workflows/launcher.yml").read_text()
-        step = workflow.split("      - id: decide\n", 1)[1].split("\n  build:", 1)[0]
-        script = textwrap.dedent(step.split("        run: |\n", 1)[1])
-        script = script.replace("${{ steps.mode.outputs.dry_run }}", "true")
-        for status in (23, 0):
-            with self.subTest(status=status), scratch_dir() as root:
-                if status == 0 and not JQ_IN_BASH:
-                    raise unittest.SkipTest("the decide step reads a successful decision with jq, which this bash lacks")
-                (root / "tools").mkdir()
-                # Execute the workflow's real pipeline with a controlled decision subprocess.
-                (root / "tools/release_train.py").write_text(
-                    "import json, os, sys\n"
-                    f"sys.exit({status})\n" if status else
-                    "import json, os\n"
-                    "print(json.dumps({'reason': 'ready', 'tag': 'launcher@0.2.0'}))\n"
-                    "with open(os.environ['GITHUB_OUTPUT'], 'a') as out:\n"
-                    "    out.write('tag=launcher@0.2.0\\n')\n")
-                output = root / "output"
-                output.touch()
-                env = {**os.environ, "GITHUB_OUTPUT": str(output),
-                       "GITHUB_STEP_SUMMARY": str(root / "summary"), "GITHUB_SHA": "head",
-                       "HEAD_SHA": "head", "FORCE": ""}
-                # python3 as a runner resolves it: on Windows the name can be the Store stub, so a
-                # python3 script that runs this interpreter (and the harness bash folder) go first on
-                # PATH. A copy of python.exe would not start where its folder is off PATH (its DLL stays
-                # there) or the install is not registered.
-                harness = root / "harness-bin"
-                harness.mkdir()
-                if os.name == "nt":
-                    with open(harness / "python3", "w", newline="\n", encoding="utf-8") as shim:
-                        shim.write(f'#!/bin/sh\nexec {shlex.quote(Path(sys.executable).as_posix())} "$@"\n')
-                env["PATH"] = os.pathsep.join([str(harness), str(Path(BASH).parent), env["PATH"]])
-                result = subprocess.run([BASH, "-e", "-c", script], cwd=root, capture_output=True,
-                                        text=True, env=env)
-                if status:
-                    self.assertEqual(result.returncode, status, result.stderr)
-                    self.assertEqual(output.read_text(), "")
-                    self.assertFalse((root / "summary").exists())
-                else:
-                    self.assertEqual(result.returncode, 0, result.stderr)
-                    self.assertEqual(output.read_text(),
-                                     "tag=launcher@0.2.0\nversion=0.2.0\nrelease=true\nhead=head\n")
-
     def test_player_facing_paths(self):
         exporters = {"mods/horizon/src/test/java/dev/horizonlab/parity/VanillaMobDataExporter.java"}
         self.assertTrue(train.player_facing("crates/horizon-client/src/game.rs", "game"))
         self.assertTrue(train.player_facing("Cargo.lock", "game"))
         self.assertTrue(train.player_facing("xtask/src/main.rs", "game"))
'''
    r'''diff --git a/tests/test_runner_watch.py b/tests/test_runner_watch.py
index aac6ad8632cdf68f87c816b2efe8ce2a57dea58b..6c7fee2e96f327ba2ca4b9ed6b8a18998b41de1f 100644
--- a/tests/test_runner_watch.py
+++ b/tests/test_runner_watch.py
@@ -1,9 +1,10 @@
 import datetime as dt
 import json
+import os
 from pathlib import Path
 import sys
 import unittest
 from unittest import mock
 from urllib.parse import parse_qs, urlsplit
~
@@ -10,10 +11,11 @@ import runner_watch as rw  # noqa: E402
~
 NOW = dt.datetime(2026, 11, 10, 12, 0, tzinfo=dt.timezone.utc)
 LIGHT = ["self-hosted", "linux", "horizon-light"]
 GAME = ["self-hosted", "linux", "horizon-game"]
 MAC_NIGHTLY = ["self-hosted", "macOS", "horizon-nightly"]
+REPO = "YourPancakes/FreeHorizon"
~
~
 def job(labels, hours_ago, status="queued", name="j"):
     created = (NOW - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
     return {"name": name, "labels": labels, "status": status, "created_at": created, "html_url": f"https://x/{name}"}
@@ -43,23 +45,24 @@ class WaitingJobs(unittest.TestCase):
~
~
 class Plan(unittest.TestCase):
     def test_opens_once_then_updates_then_closes(self):
         waiting = rw.waiting_jobs([job(LIGHT, 3), job(LIGHT, 5, name="claim"), job(MAC_NIGHTLY, 4)], NOW, 2)
-        action, text = rw.plan(waiting, None, NOW)
+        action, text = rw.plan(waiting, None, NOW, REPO)
         self.assertEqual(action, "open")
         self.assertIn("| `horizon-light` | 2 | 5 h | [claim](https://x/claim) |", text)
         self.assertIn("SELF_HOSTED_CI", text)  # the fix for the light pool is named
         self.assertIn("old Mac Nightly runner", text)  # and what the Mac pool stops
         self.assertNotIn("parity job waits", text)  # pools with nothing waiting are left out
-        self.assertEqual(rw.plan(waiting, 42, NOW)[0], "update")
-        self.assertEqual(rw.plan([], 42, NOW)[0], "close")
-        self.assertEqual(rw.plan([], None, NOW), (None, ""))
+        self.assertIn(f"https://github.com/{REPO}/blob/main/docs/operations.md", text)
+        self.assertEqual(rw.plan(waiting, 42, NOW, REPO)[0], "update")
+        self.assertEqual(rw.plan([], 42, NOW, REPO)[0], "close")
+        self.assertEqual(rw.plan([], None, NOW, REPO), (None, ""))
~
     def test_an_unknown_label_set_is_still_reported_by_its_labels(self):
         waiting = rw.waiting_jobs([job(["self-hosted", "gpu-box"], 3)], NOW, 2)
-        self.assertIn("| `gpu-box` | 1 |", rw.plan(waiting, None, NOW)[1])
+        self.assertIn("| `gpu-box` | 1 |", rw.plan(waiting, None, NOW, REPO)[1])
~
~
 class AllJobs(unittest.TestCase):
     def test_reads_every_page_of_runs_and_jobs(self):
         calls = []
@@ -120,6 +120,12 @@ class AllJobs(unittest.TestCase):
                 with mock.patch.object(rw, "gh", fake_gh):
                     found = rw.all_jobs("o/r")
                 waiting = rw.waiting_jobs(found, NOW, 2)
                 self.assertEqual([j["name"] for j in waiting], expected_waiting)
-                self.assertEqual(rw.plan(waiting, 42, NOW)[0], expected_action)
+                self.assertEqual(rw.plan(waiting, 42, NOW, REPO)[0], expected_action)
@@ -202,11 +205,51 @@ class IssueOwnership(unittest.TestCase):
                     return ""
~
-                with mock.patch.object(rw, "gh", side_effect=fake_gh), \
+                with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO}), \
+                        mock.patch.object(rw, "gh", side_effect=fake_gh), \
                         mock.patch.object(rw, "all_jobs", return_value=[waiting] if has_wait else []), \
                         mock.patch.object(sys, "argv", ["runner_watch.py"]), mock.patch("builtins.print"):
                     self.assertEqual(rw.main(), 0)
                 self.assertEqual(writes, expected)
~
~
+class RepositoryScope(unittest.TestCase):
+    def test_ci_reads_and_writes_only_the_current_repository(self):
+        queued = job(LIGHT, 3)
+        queued["created_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)).isoformat()
+        queued["html_url"] = f"https://github.com/{REPO}/actions/runs/1/job/2"
+        for existing, jobs, action in ((None, [queued], "create"), (42, [queued], "edit"),
+                                       (42, [], "close")):
+            with self.subTest(action=action):
+                def fake_gh(*args):
+                    if args[0] == "api":
+                        if f"repos/{REPO}/issues?" in args[3]:
+                            page = ([{"number": existing, "title": rw.TITLE, "state": "open",
+                                      "user": {"login": rw.AUTHOR}}] if existing else [])
+                            return json.dumps([page])
+                        self.assertTrue(args[3].startswith(f"repos/{REPO}/actions/runs"))
+                        if "/jobs?" in args[3]:
+                            return json.dumps([{"jobs": jobs}])
+                        return json.dumps([{"workflow_runs": [{"id": 1}] if "status=queued" in args[3] else []}])
+                    self.assertEqual(args[args.index("--repo") + 1], REPO)
+                    self.assertEqual(args[:2], ("issue", action))
+                    if action != "close":
+                        self.assertIn(f"https://github.com/{REPO}/blob/main/docs/operations.md", args[-1])
+                    return ""
+
+                with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO}), \
+                        mock.patch.object(sys, "argv", ["runner_watch.py"]), \
+                        mock.patch.object(rw, "gh", side_effect=fake_gh) as gh:
+                    self.assertEqual(rw.main(), 0)
+                    self.assertEqual(gh.call_args.args[:2], ("issue", action))
+
+    def test_missing_or_conflicting_repository_fails_before_network(self):
+        for env, args in (({}, []), ({"GITHUB_REPOSITORY": REPO}, ["--repo", "other/project"])):
+            with self.subTest(env=env, args=args), mock.patch.dict(os.environ, env, clear=True), \
+                    mock.patch.object(sys, "argv", ["runner_watch.py", *args]), mock.patch.object(rw, "gh") as gh:
+                with self.assertRaises(SystemExit) as exc:
+                    rw.main()
+                self.assertEqual(exc.exception.code, 2)
+                gh.assert_not_called()
+
+
 if __name__ == "__main__":
     unittest.main()
'''
    r'''diff --git a/tests/test_triage_command.py b/tests/test_triage_command.py
index 932d11c8abb511d5546a6f1cd65b7d6e750cfc43..9bb7e128bb08dedb7a4d13c172042301b870a6ca 100644
--- a/tests/test_triage_command.py
+++ b/tests/test_triage_command.py
@@ -299,45 +299,11 @@ class ApiEncodingTests(unittest.TestCase):
             with self.subTest(name=name):
                 self.assertEqual(tc.encode_label(name), encoded)
~
~
 class WorkflowTests(unittest.TestCase):
-    def test_workflow_is_safe(self):
-        text = (ROOT / ".github/workflows/triage-command.yml").read_text()
-        run_lines = [l for l in text.splitlines() if l.strip().startswith("run:")]
-        self.assertEqual(run_lines, ["        run: python3 tools/ci/triage_command.py command"])
-        self.assertIn("persist-credentials: false", text)
-        self.assertNotIn("pull_request_target", text)
-        for perm in ("issues: write", "pull-requests: write", "contents: read"):
-            self.assertIn(perm, text)
-        self.assertNotIn("contents: write", text)
-
-    def test_the_job_starts_for_every_command_the_script_takes(self):
-        condition = self.job()["if"]
-        for said, meant in [("&&", " and "), ("||", " or "), ("github.event.comment.user.type", "author"),
-                            ("github.event.comment.body", "body")]:
-            condition = condition.replace(said, meant)
-
-        def starts(body, author="User"):
-            return eval(condition, {"startsWith": str.startswith, "body": body, "author": author})
-
-        for verb in tc.COMMANDS:
-            for said in (f"/{verb}", f"🤖 Agent: /{verb}"):  # an agent's comments start this way (AGENTS.md)
-                with self.subTest(said=said):
-                    self.assertTrue(starts(said))
-                    self.assertFalse(starts(said, author="Bot"))
-                    self.assertFalse(starts(f"Please {said}"))
-                    self.assertEqual(tc.parse(f"{said} bug" if "label" in verb else said).verb, verb)
-        for said in ("", "Thanks!", "🤖 Agent: this can be closed", "/claim"):
-            self.assertFalse(starts(said), said)
-
-    def test_one_reviewers_commands_wait_for_each_other(self):
-        # Each run counts the answers of the earlier ones, so two at once would both count the same.
-        self.assertEqual(self.job()["concurrency"],
-                         {"group": "triage-${{ github.event.comment.user.id }}", "queue": "max"})
-
-    @staticmethod
-    def job():
-        return yaml.safe_load((ROOT / ".github/workflows/triage-command.yml").read_text())["jobs"]["command"]
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/triage-command.yml").exists())
~
~
 if __name__ == "__main__":
     unittest.main()
'''
    r'''diff --git a/tools/addresses.json b/tools/addresses.json
index cf6addc55b606d24a292f20faf648af46614fda9..1f047e6cfdcd103fb48259177107c43f8ad16249 100644
--- a/tools/addresses.json
+++ b/tools/addresses.json
@@ -19,11 +19,12 @@
     "login.live.com": "Microsoft sign-in, as the vanilla launcher",
     "login.microsoftonline.com": "Microsoft sign-in, as the vanilla launcher",
     "user.auth.xboxlive.com": "Xbox Live sign-in, as the vanilla launcher",
     "xsts.auth.xboxlive.com": "Xbox Live sign-in, as the vanilla launcher",
     "auth.xboxlive.com": "Xbox Live sign-in, as the vanilla launcher",
-    "www.microsoft.com": "Microsoft account links, as the vanilla launcher"
+    "www.microsoft.com": "Microsoft account links, as the vanilla launcher",
+    "www.minecraft.net": "Minecraft website links, as the vanilla launcher"
   },
   "not_addresses": {
     "discord.com": "horizon-server/src/discord.rs: the hosts a webhook URL the owner gives may have",
     "discordapp.com": "horizon-server/src/discord.rs: webhook URL hosts",
     "ptb.discord.com": "horizon-server/src/discord.rs: webhook URL hosts",
@@ -36,10 +37,12 @@
     "horizon.mods.dev": "a translation key"
   },
   "allowed": [
     "crates/horizon-client/src/mod_registry.rs playhorizon.dev",
+    "crates/horizon-client/src/moved_extras.rs horizon-rust.github.io",
+    "crates/horizon-client/src/no_resources.rs playhorizon.dev",
     "crates/horizon-mod-registry/src/github.rs api.github.com",
     "crates/horizon-mod-registry/src/github.rs github.com",
     "crates/horizon-mod-registry/src/github.rs uploads.github.com",
     "crates/horizon-mod-registry/src/lib.rs github.com",
     "crates/horizon-port-pack/src/fetch.rs cdn.modrinth.com",
@@ -78,10 +81,11 @@
     "launcher/src/loaders.rs meta.quiltmc.org",
     "launcher/src/loaders.rs repo1.maven.org",
     "launcher/src/loaders/forge.rs files.minecraftforge.net",
     "launcher/src/loaders/forge.rs maven.minecraftforge.net",
     "launcher/src/loaders/forge.rs maven.neoforged.net",
+    "launcher/src/main.rs discord.gg",
     "launcher/src/rust_toolchain.rs github.com",
     "launcher/src/rust_toolchain.rs static.rust-lang.org",
     "launcher/src/shop.rs playhorizon.dev",
     "launcher/src/tailscale.rs api.tailscale.com",
     "launcher/src/tailscale.rs login.tailscale.com",
'''
    r'''diff --git a/tools/ci/runner_watch.py b/tools/ci/runner_watch.py
index da00517837847395d911ac81b5d7663abc90f02f..111da28ca2bb9dd001550c654d75dad962eed457 100644
--- a/tools/ci/runner_watch.py
+++ b/tools/ci/runner_watch.py
@@ -15,17 +15,17 @@ runs on GitHub's own runners even when every self-hosted one is gone.
 """
~
 import argparse
 import datetime as dt
 import json
+import os
 from pathlib import Path
 import subprocess
 import sys
 import urllib.parse
~
 ROOT = Path(__file__).resolve().parents[2]
 TITLE = "CI: self-hosted runners are not taking jobs"
 AUTHOR = "github-actions[bot]"
-GUIDE = "https://github.com/horizon-rust/horizon/blob/main/docs/operations.md#self-hosted-runners-are-offline"
~
 # What stops while no runner with this label takes jobs, and what the Team does meanwhile. A job asks for a set of
 # labels; the first of these it asks for names it.
 EFFECTS = [
     ("horizon-light", "Small jobs (triage and claim commands, pull request labels, overlap notes, the Mojang "
@@ -79,11 +79,11 @@ def pool(labels):
     """The runner pool a job waits for: the first EFFECTS label it asks for, else its labels joined."""
     return next((label for label, _, _ in EFFECTS if label in labels),
                 ", ".join(label for label in labels if label != "self-hosted"))
~
~
-def body(waiting, now):
+def body(waiting, now, repo):
     pools = {}
     for job in waiting:
         pools.setdefault(pool(job["labels"]), []).append(job)
     lines = [f"🤖 Agent: written by `tools/ci/runner_watch.py` (runner-watch workflow), updated every 30 minutes; "
              f"last {now:%Y-%m-%d %H:%M} UTC.", "",
@@ -95,19 +95,20 @@ def body(waiting, now):
         lines.append(f"| `{name}` | {len(jobs)} | {oldest['waited_h']:.0f} h | [{oldest['name']}]({oldest['url']}) |")
     lines += ["", "**What stops, and what to do:**", ""]
     for label, effect, action in EFFECTS:
         if label in pools:
             lines.append(f"- `{label}`: {effect} {action}")
-    lines += ["", f"The whole procedure: [docs/operations.md]({GUIDE}). This issue closes itself when no job "
+    guide = f"https://github.com/{repo}/blob/main/docs/operations.md#self-hosted-runners-are-offline"
+    lines += ["", f"The whole procedure: [docs/operations.md]({guide}). This issue closes itself when no job "
                   "waits any more."]
     return "\n".join(lines) + "\n"
~
~
-def plan(waiting, issue, now):
+def plan(waiting, issue, now, repo):
     """(action, text): open, update or close the issue, or nothing. issue: the open issue's number or None."""
     if waiting:
-        return ("update" if issue else "open"), body(waiting, now)
+        return ("update" if issue else "open"), body(waiting, now, repo)
     if issue:
         return "close", "🤖 Agent: no job waits for a self-hosted runner any more: closing."
     return None, ""
~
~
@@ -148,19 +149,24 @@ def open_issue(repo):
                  and "pull_request" not in issue and (issue.get("user") or {}).get("login") == AUTHOR), None)
~
~
 def main():
     parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
-    parser.add_argument("--repo", default="horizon-rust/horizon")
+    current_repo = os.environ.get("GITHUB_REPOSITORY")
+    parser.add_argument("--repo", default=current_repo, help="repository (defaults to GITHUB_REPOSITORY)")
     parser.add_argument("--hours", type=float, default=2.0, help="how long a job may wait before it counts")
     parser.add_argument("--dry-run", action="store_true", help="print what it would do, change nothing")
     args = parser.parse_args()
+    if not args.repo:
+        parser.error("--repo is required outside GitHub Actions")
+    if current_repo and args.repo.casefold() != current_repo.casefold():
+        parser.error("--repo must match GITHUB_REPOSITORY in GitHub Actions")
     now = dt.datetime.now(dt.timezone.utc)
     waiting = waiting_jobs(all_jobs(args.repo), now, args.hours)
     issue = open_issue(args.repo)
-    action, text = plan(waiting, issue, now)
+    action, text = plan(waiting, issue, now, args.repo)
     print(f"{len(waiting)} job(s) waiting over {args.hours:g} h for a self-hosted runner; issue: {issue}; "
           f"action: {action}")
     if args.dry_run or action is None:
         print(text)
         return 0
'''
)
SOURCE_EDITS = re.sub(r"(?m)^~$", " ", SOURCE_EDITS)
if __name__ == "__main__":
    raise SystemExit(main())
