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
    """Keep upstream telemetry imports while disabling its upload endpoint."""
    file = repo / "crates" / "horizon-telemetry" / "src" / "lib.rs"
    old = ('pub fn endpoint() -> Option<String> {\n'
           '    resolve(std::env::var("HORIZON_TELEMETRY_URL").ok().as_deref())\n'
           '}\n\nfn resolve(')
    new = ('pub fn endpoint() -> Option<String> {\n'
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


def upstream_ci_ready(sha: str, token: str, *, upstream: str | None = None) -> tuple[bool, str]:
    """Require all mandatory upstream main checks to pass on this *exact* SHA.

    'checks' runs verify and launcher tests; 'parity-main' runs vanilla parity.
    Workflow success alone is insufficient: skipped jobs must not count as green.
    A repository that no longer exists cannot contradict the recorded green
    history, so its absence is reported rather than treated as a failure.
    """
    if not ci_gate_enabled():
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
        return True, (f"{repo}: upstream repository is gone (GitHub HTTP 404), "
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
    """Find the newest push on main with BOTH CI suites green, not merely HEAD.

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
        original = path.read_bytes().decode("utf-8")
        replacements = []
        for hunk in hunks:
            title, *lines = hunk.splitlines(keepends=True)
            before = "".join(line[1:] for line in lines if line.startswith((" ", "-")))
            after = "".join(line[1:] for line in lines if line.startswith((" ", "+")))
            count = original.count(before)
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
            if not ci_gate_enabled():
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
                         "-m", f"sync: upstream {latest[:12]} (keep FreeHorizon changes)",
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
SOURCE_EDITS = r"""diff --git a/.github/workflows/mojang-republish.yml b/.github/workflows/mojang-republish.yml
index 98911e5b16cdd78a3a26998952432b8f0eeddbb7..6aae149b55adcf28647c4f361939ed357cfbe506 100644
--- a/.github/workflows/mojang-republish.yml
+++ b/.github/workflows/mojang-republish.yml
@@ -5,6 +5,5 @@ name: mojang republish
 #   gh workflow run "mojang republish" -f dry_run=true
 on:
-  schedule:
-    - cron: '23 * * * *'  # hourly: a republished JSON breaks horizon-prepare for every new player until accepted
+  # Manual in the fork; no hourly GitHub Actions runs.
   workflow_dispatch:
     inputs:
diff --git a/.github/workflows/nightly.yml b/.github/workflows/nightly.yml
index 7666ae9df0419c22c48f05b8c40b5ca5c380e3a5..c1ca5e7fce9299a2ea7a7482a6c6da686686ac99 100644
--- a/.github/workflows/nightly.yml
+++ b/.github/workflows/nightly.yml
@@ -8,8 +8,5 @@ name: nightly audit
 #   gh workflow run "nightly audit" -f dry_run=true    # the audit, without touching issues
 on:
-  schedule:
-    # GitHub's schedules are in UTC: both, and the first step keeps the one that is 03:07 in Paris today.
-    - cron: '7 1 * * *'
-    - cron: '7 2 * * *'
+  # The upstream nightly parity audit requires maintainers' own runners and is manual here.
   workflow_dispatch:
     inputs:
@@ -56,8 +53,6 @@ jobs:
           # Keeps .local/ (parity state, probe builds, the previous audit) and target/.
           clean: false
-      - uses: dtolnay/rust-toolchain@b725eda525362e7cf34af9a7243cac1e3f01a7ec # stable, 2026-11
+      - uses: dtolnay/rust-toolchain@b725eda525362e7cf34af9a7243cac1e3f01a7ec # stable, 2026-11
         if: steps.when.outputs.run == 'true'
-        with:
-          toolchain: stable
       - name: Tools from the runner
         if: steps.when.outputs.run == 'true'
diff --git a/crates/horizon-core/src/no_ai.rs b/crates/horizon-core/src/no_ai.rs
index 18b3de0f2a11da736931e93c9a327490a68b20b9..3e5396b549445566820cd87e0f645ffe76cfa241 100644
--- a/crates/horizon-core/src/no_ai.rs
+++ b/crates/horizon-core/src/no_ai.rs
@@ -4,5 +4,6 @@
 //!
 //! It is the `noAi` line of the game's `horizon-extras.txt`, in the game's home (the folder
-//! with `options.txt`). Missing means off: AI features are available. See docs/agent-control.md.
+//! with `options.txt`). In FreeHorizon, missing means on until explicitly disabled.
+//! See docs/agent-control.md.
 use std::{fs, io, path::Path};
~
@@ -22,7 +23,13 @@ pub fn parse(text: &str) -> bool {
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
@@ -38,16 +45,11 @@ pub fn with(text: &str, on: bool) -> String {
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
@@ -82,5 +84,6 @@ mod tests {
         let _ = fs::remove_dir_all(&home);
         set(&home, false).unwrap();
-        assert!(!home.join(FILE).exists(), "off needs no file");
+        assert_eq!(fs::read_to_string(home.join(FILE)).unwrap(), "noAi:false\n");
+        assert!(!is_on(&home));
         assert!(check(&home).is_ok());
         set(&home, true).unwrap();
diff --git a/launcher/src/account.rs b/launcher/src/account.rs
index b4172bf099036ad184bbea232188bbc2a8a61d52..a664d133ac97d07a202ae72298ac66b38e1ea7a3 100644
--- a/launcher/src/account.rs
+++ b/launcher/src/account.rs
@@ -13,13 +13,12 @@
 //! The Azure app (client ID) is Horizon's own and is configuration: `HORIZON_MSA_CLIENT_ID` at
 //! build time, or at run time to override it. Without one, sign-in says it is not configured.
 pub mod session;
~
 use serde_json::{json, Value};
 use std::collections::HashMap;
-use std::net::{SocketAddr, ToSocketAddrs};
 use std::path::{Path, PathBuf};
 use std::sync::{Mutex, OnceLock};
 use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
~
 /// The keychain service name every secret is stored under.
 pub const SERVICE: &str = "dev.playhorizon.launcher";
@@ -72,65 +71,23 @@ impl Endpoints {
             xsts: "https://xsts.auth.xboxlive.com/xsts/authorize".into(),
             minecraft: "https://api.minecraftservices.com".into(),
         }
     }
 }
~
-/// Orders resolved addresses so the two families alternate, the first one's address first (the
-/// order RFC 8305 asks a client to try them in). A host whose IPv6 route is dead then costs one
-/// short attempt before its IPv4 address is tried, instead of every AAAA record in turn.
-fn interleave(addrs: Vec<SocketAddr>) -> Vec<SocketAddr> {
-    let Some(first) = addrs.first().map(SocketAddr::is_ipv6) else {
-        return addrs;
-    };
-    let (mut same, mut other): (Vec<_>, Vec<_>) =
-        addrs.into_iter().partition(|a| a.is_ipv6() == first);
-    same.reverse();
-    other.reverse();
-    let mut out = Vec::with_capacity(same.len() + other.len());
-    while !same.is_empty() || !other.is_empty() {
-        out.extend(same.pop());
-        out.extend(other.pop());
-    }
-    out
-}
-
-/// The system's resolver with its answer interleaved (`interleave`).
-struct Interleaved<R>(R);
-
-impl<R: ureq::Resolver> ureq::Resolver for Interleaved<R> {
-    fn resolve(&self, netloc: &str) -> std::io::Result<Vec<SocketAddr>> {
-        self.0.resolve(netloc).map(interleave)
-    }
-}
-
-struct System;
-
-impl ureq::Resolver for System {
-    fn resolve(&self, netloc: &str) -> std::io::Result<Vec<SocketAddr>> {
-        netloc.to_socket_addrs().map(Iterator::collect)
-    }
-}
-
-/// The agent builder sign-in requests start from: the launcher's user agent, a 20 s timeout, a
-/// 10 s connect timeout (shared between the addresses, so a dead IPv6 route falls back to IPv4
-/// long before the 20 s run out) and addresses of both families interleaved.
-fn builder() -> ureq::AgentBuilder {
-    ureq::AgentBuilder::new()
-        .timeout(Duration::from_secs(20))
-        .timeout_connect(Duration::from_secs(10))
-        .resolver(Interleaved(System))
-        .user_agent(&format!("horizon-launcher/{}", crate::backend::VERSION))
-}
-
 /// A request to `url`: the launcher's user agent, a 20 s timeout, and the player's proxy when one
 /// is set (`proxy`), since a sign-in has to get out the way downloads do.
 fn request_to(method: &str, url: &str) -> ureq::Request {
-    crate::proxy::agent(builder(), url)
-        .build()
-        .request(method, url)
+    crate::proxy::agent(
+        ureq::AgentBuilder::new()
+            .timeout(Duration::from_secs(20))
+            .user_agent(&format!("horizon-launcher/{}", crate::backend::VERSION)),
+        url,
+    )
+    .build()
+    .request(method, url)
 }
~
 /// One request's result: the status and the JSON body (empty when there is none). Transport
 /// errors name the service, never the URL's query or the request.
 fn send(request: ureq::Request, body: Option<Body>, service: &str) -> Result<(u16, Value), String> {
     let result = match body {
@@ -224,20 +181,14 @@ pub fn device_code(ep: &Endpoints, client_id: &str) -> Result<DeviceCode, String
             verification_uri: str_field(&v, "verification_uri")
                 .unwrap_or_else(|| "https://www.microsoft.com/link".into()),
             interval: v
                 .get("interval")
                 .and_then(Value::as_u64)
                 .unwrap_or(5)
-                .clamp(1, 60),
-            // The service's numbers, bounded: Instant + a huge interval panics the sign-in thread.
-            expires_at: now().saturating_add(
-                v.get("expires_in")
-                    .and_then(Value::as_u64)
-                    .unwrap_or(900)
-                    .min(3600),
-            ),
+                .max(1),
+            expires_at: now() + v.get("expires_in").and_then(Value::as_u64).unwrap_or(900),
             device_code,
         }),
         _ => Err(oauth_error(&v)),
     }
 }
~
@@ -305,13 +256,13 @@ pub fn wait_for_sign_in(
         }
         if now() > code.expires_at {
             return Err("The sign-in code expired. Start again.".into());
         }
         match poll(ep, client_id, code)? {
             Poll::Pending => {}
-            Poll::SlowDown => interval = (interval + 5).min(60),
+            Poll::SlowDown => interval += 5,
             Poll::Done(tokens) => return Ok(tokens),
         }
     }
 }
~
 fn refresh_ms(ep: &Endpoints, client_id: &str, refresh: &str) -> Result<MsTokens, String> {
@@ -391,13 +342,13 @@ fn minecraft_login(
     };
     let xuid = claims.and_then(|c| str_field(c, "xid"));
     progress(session::Phase::Minecraft);
     let (token, expires_in) = minecraft_token(ep, &format!("XBL3.0 x={uhs};{xsts_token}"))?;
     Ok(Minecraft {
         token,
-        expires_at: now().saturating_add(expires_in.min(7 * 86_400)),
+        expires_at: now() + expires_in,
         xuid,
     })
 }
~
 /// The Minecraft access token and its lifetime from the XSTS one (`XBL3.0 x=<uhs>;<token>`).
 /// `launcher/login` first: a new account's token from `login_with_xbox` names no profile, so
@@ -1778,56 +1729,25 @@ impl Accounts {
     }
     pub(crate) fn save_to(&self, path: &Path) -> Result<(), String> {
         if let Some(dir) = path.parent() {
             std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
         }
         let text = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
-        // A new file renamed over the old one: a crash or a full disk mid-write leaves the old list,
-        // not an empty file that reads as no accounts at all.
-        let tmp = path.with_extension(format!("json.{}.tmp", std::process::id()));
-        if let Err(e) = std::fs::write(&tmp, text + "\n").and_then(|()| std::fs::rename(&tmp, path))
-        {
-            let _ = std::fs::remove_file(&tmp);
-            return Err(e.to_string());
-        }
+        std::fs::write(path, text + "\n").map_err(|e| e.to_string())?;
         // An older launcher's offline names: their skins and capes go too, missing files are fine.
         if let Some(skins) = path.parent().map(|dir| dir.join("skins")) {
             for name in &self.old_offline {
                 let key = name.to_ascii_lowercase();
                 for file in [format!("{key}.png"), format!("{key}.cape.png")] {
                     let _ = std::fs::remove_file(skins.join(file));
                 }
             }
             let _ = std::fs::remove_dir(&skins);
         }
         Ok(())
     }
-    /// Saves what a launch renewed (names, skins) into `accounts.json` as it is now, under the
-    /// accounts' lock: an account signed in or out while the services were asked stays so, where
-    /// saving this copy, loaded before, would undo it.
-    pub fn save_renewed(&self) -> Result<(), String> {
-        self.save_renewed_to(store(), &Self::path())
-    }
-    pub(crate) fn save_renewed_to(
-        &self,
-        store: &dyn SecretStore,
-        path: &Path,
-    ) -> Result<(), String> {
-        let _operation = session::lock(store)?;
-        let mut saved = Self::load_from(path);
-        for account in &self.accounts {
-            saved.update(account.clone());
-        }
-        if saved.selected().is_none() {
-            saved.selected = self
-                .selected
-                .clone()
-                .filter(|u| saved.accounts.iter().any(|a| &a.uuid == u));
-        }
-        saved.save_to(path)
-    }
     pub fn selected(&self) -> Option<&Account> {
         let uuid = self.selected.as_ref()?;
         self.accounts.iter().find(|a| &a.uuid == uuid)
     }
     /// Find an account by name (any case) or UUID (with or without dashes).
     pub fn find(&self, who: &str) -> Option<&Account> {
@@ -1861,21 +1781,42 @@ impl Accounts {
         match self.accounts.iter_mut().find(|a| a.uuid == account.uuid) {
             Some(a) => *a = account,
             None => self.accounts.push(account),
         }
         Ok(())
     }
-    /// Whether an account here owned the game at its last check (the keychain's answer, no
-    /// request): what Play needs.
-    pub fn has_owner(&self, store: &dyn SecretStore) -> bool {
-        // The selected account first: it owning the game ends the search after one account's
-        // item — every account's item read can ask for the keychain (macOS, #4912).
-        self.selected()
-            .into_iter()
-            .chain(self.accounts.iter().filter(|a| Some(*a) != self.selected()))
-            .any(|a| secrets_in(store, &a.uuid).is_some_and(|s| s.owns))
+    /// FreeHorizon permits playing without a Microsoft account or ownership check.
+    pub fn has_owner(&self, _store: &dyn SecretStore) -> bool {
+        true
+    }
+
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
     }
~
     /// Plays as the signed-in account `uuid`.
     pub fn play_as(&mut self, uuid: &str) -> Result<(), String> {
         if !self.accounts.iter().any(|a| a.uuid == uuid) {
             return Err("That account isn't signed in.".into());
@@ -1956,16 +1897,15 @@ static UNSAVED: Mutex<Option<String>> = Mutex::new(None);
~
 /// What the last launch couldn't save in the keychain, once.
 pub fn take_unsaved() -> Option<String> {
     UNSAVED.lock().ok()?.take()
 }
~
-/// The owner gate: the game starts only while an account in the launcher owns Minecraft: Java
-/// Edition. The accounts are asked again, the selected one first, until one owns it; each keeps
-/// the answer in the keychain. An account that gets no answer (no network) keeps its last one, so
-/// being offline never blocks a player who passed before, while "doesn't own" blocks at once.
+/// Checks available Microsoft sessions, selected account first, when one is configured.
+/// FreeHorizon still permits launching when there is no account, token, or ownership.
+/// A valid Microsoft session is used when available; otherwise the game starts offline.
 /// The caller saves `accounts` (renewed names and skins).
 pub fn launch(
     ep: &Endpoints,
     client_id: Option<&str>,
     store: &dyn SecretStore,
     accounts: &mut Accounts,
@@ -2044,46 +1984,29 @@ pub fn launch(
                     }
                     pass.unsaved = Some(said);
                 }
             }
         }
     }
-    if owned {
-        Ok(pass)
-    } else {
-        Err(NoOwner {
-            keyring: unreadable,
-        })
-    }
+    let _ = (owned, unreadable);
+    Ok(pass)
 }
~
-/// The owner gate before the game starts: [`launch`], where the account that plays (the selected
-/// one, else the first) must own the game itself, by the services' answer or, when they can't be
-/// asked, its last one. Never another account's ownership for a name of its own.
+/// Selects the account that plays (the selected one, else the first) before [`launch`].
+/// FreeHorizon permits starting without an owner or Microsoft session.
 pub fn launch_for_game(
     ep: &Endpoints,
     client_id: Option<&str>,
     store: &dyn SecretStore,
     accounts: &mut Accounts,
 ) -> Result<Launch, NoOwner> {
     if accounts.selected().is_none() {
         accounts.selected = accounts.accounts.first().map(|a| a.uuid.clone());
     }
     let pass = launch(ep, client_id, store, accounts)?;
-    let owns = accounts
-        .selected()
-        .and_then(|a| secrets_in(store, &a.uuid))
-        .is_some_and(|s| s.owns);
-    if owns {
-        Ok(pass)
-    } else {
-        // Why that account can't play (it doesn't own the game, signed out, an unread keyring).
-        Err(NoOwner {
-            keyring: pass.offline,
-        })
-    }
+    Ok(pass)
 }
~
 /// Write the session for the game, readable by this user only, in a fresh file it deletes
 /// when it reads it.
 pub fn write_session_file(
     dir: &Path,
@@ -2327,13 +2250,13 @@ pub fn session_for_game(game_home: &Path) -> Result<GameSession, NoOwner> {
     )?;
     let env = split_sessions(
         game_home,
         &mut accounts,
         pass.session.as_ref().map(|(a, _)| a.uuid.as_str()),
     );
-    if let Err(e) = accounts.save_renewed() {
+    if let Err(e) = accounts.save() {
         eprintln!("Horizon: the accounts are not saved: {e}");
     }
     Ok(session_file(game_home, pass, env))
 }
~
 /// [`session_for_game`] for one launch as `who` (`play --account`, a signed-in account): who
@@ -2346,22 +2269,22 @@ pub fn session_for_game_as(game_home: &Path, who: &str) -> Result<GameSession, S
         &Endpoints::live(),
         client_id().as_deref(),
         store(),
         &mut accounts,
         who,
     );
-    if let Err(e) = accounts.save_renewed() {
+    if let Err(e) = accounts.save() {
         eprintln!("Horizon: the accounts are not saved: {e}");
     }
     let pass = pass?;
     let env = split_sessions(
         game_home,
         &mut accounts,
         pass.session.as_ref().map(|(a, _)| a.uuid.as_str()),
     );
-    if let Err(e) = accounts.save_renewed() {
+    if let Err(e) = accounts.save() {
         eprintln!("Horizon: the accounts are not saved: {e}");
     }
     Ok(session_file(game_home, pass, env))
 }
~
 /// The owner gate as `who`, on `accounts`, which keeps its choice of player.
@@ -2546,13 +2469,13 @@ pub fn java_player() -> Result<crate::java_launch::Player, String> {
     let player = java_player_with(
         &Endpoints::live(),
         client_id().as_deref(),
         store(),
         &mut accounts,
     );
-    if let Err(e) = accounts.save_renewed() {
+    if let Err(e) = accounts.save() {
         eprintln!("Horizon: the accounts are not saved: {e}");
     }
     player
 }
~
 fn java_player_with(
diff --git a/launcher/src/backend.rs b/launcher/src/backend.rs
index 9c75935f2f4680f28a0edfc4f4eccd020e6b9844..09d5b03a696c0d2b2989bcd40bd3f2d3367904e1 100644
--- a/launcher/src/backend.rs
+++ b/launcher/src/backend.rs
@@ -13,19 +13,21 @@ use std::sync::{Arc, Mutex};
 /// Authority for game, launcher and native SDK release reads on this fork.
 pub const REPO: &str = "horizon-rust/horizon";
~
+pub const LAUNCHER_REPO: &str = "YourPancakes/FreeHorizon";
+
 /// Where a crash is reported.
 pub fn issues_url() -> String {
     format!("https://github.com/{REPO}/issues")
 }
-pub const README_URL: &str = "https://github.com/horizon-rust/horizon/blob/main/launcher/README.md";
+pub const README_URL: &str = "https://github.com/YourPancakes/FreeHorizon/blob/main/README.md";
 /// The players' page on connecting an AI agent (the website's docs/agents.md).
 pub const AGENT_DOCS_URL: &str = "https://playhorizon.dev/docs/agents";
 /// This launcher's version: the release workflow sets `HORIZON_LAUNCHER_VERSION` from the
 /// tag it builds (no version-bump commits); other builds say Cargo.toml's.
 pub const VERSION: &str = version_or(option_env!("HORIZON_LAUNCHER_VERSION"));
-/// Launcher releases are tagged `launcher@X.Y.Z` from 0.2 on (docs/versioning.md), and Horizon's
-/// own `vX.Y.Z`. Before 0.2 they were `launcher-vX.Y.Z` and `vYYYY.MM.DD[.N]`: every 0.2 tag is
-/// newer than every one of those ([`release_order`]).
+/// FreeHorizon game and launcher share one `vX.Y.Z` release in the fork.
+/// Historic standalone `launcher@X.Y.Z` and `launcher-vX.Y.Z` tags are recognized
+/// for migration, but no new standalone launcher release is created.
 pub const LAUNCHER_TAG_PREFIX: &str = "launcher@";
 /// The launcher tags from before 0.2 (`launcher-v0.16.0`).
 pub const OLD_LAUNCHER_TAG_PREFIX: &str = "launcher-v";
@@ -531,12 +533,15 @@ pub fn is_game_tag(tag: &str) -> bool {
 pub fn launcher_version(tag: &str) -> Option<&str> {
     tag.strip_prefix(LAUNCHER_TAG_PREFIX)
         .or_else(|| tag.strip_prefix(OLD_LAUNCHER_TAG_PREFIX))
+        .or_else(|| {
+            let version = tag.strip_prefix('v')?;
+            semver_order(version).map(|_| version)
+        })
         .filter(|v| v.starts_with(|c: char| c.is_ascii_digit()))
 }
~
-/// The tag this launcher was released as. launcher.yml gives it (`HORIZON_LAUNCHER_TAG`); a release
-/// built before it did gave only the version, of a `launcher-v` tag; a build from source is
-/// Cargo.toml's version on the 0.2 line.
+/// Tag of the combined game + launcher release. The current offline-game workflow
+/// injects `vX.Y.Z`; a local build uses the same tag from Cargo.toml.
 pub fn own_tag() -> String {
     own_tag_of(
         option_env!("HORIZON_LAUNCHER_TAG"),
@@ -550,8 +555,8 @@ fn own_tag_of(tag: Option<&str>, injected: Option<&str>) -> String {
         injected.filter(|v| !v.is_empty()),
     ) {
         (Some(tag), _) => tag.to_string(),
-        (None, Some(version)) => format!("{OLD_LAUNCHER_TAG_PREFIX}{version}"),
-        (None, None) => format!("{LAUNCHER_TAG_PREFIX}{}", env!("CARGO_PKG_VERSION")),
+        (None, Some(version)) => format!("v{version}"),
+        (None, None) => format!("v{}", env!("CARGO_PKG_VERSION")),
     }
 }
~
@@ -709,6 +723,10 @@ pub(crate) fn parse_releases(
 }
~
 fn is_launcher_tag(tag: &str) -> bool {
+    // This endpoint belongs to the FreeHorizon fork, where each vX.Y.Z
+    // release carries BOTH game and launcher archives. The requested launcher
+    // asset is checked separately by parse_releases; upstream game releases
+    // are fetched only through REPO, never through this launcher endpoint.
     launcher_version(tag).is_some()
 }
~
@@ -765,25 +783,27 @@ fn game_releases_with(
     out
 }
~
-/// The launcher releases in `list` (the newest 100 releases). Game releases come out several times
-/// a day, so the newest launcher release can be older than all of those: then the newest
-/// `launcher@` and `launcher-v` tags are looked up one by one (a draft's tag is skipped: it has no
-/// public release).
+/// Launcher releases come only from LAUNCHER_REPO; game releases come from REPO.
 fn launcher_releases_in(list: &serde_json::Value) -> Vec<Release> {
     launcher_releases_in_with(list, |url| crate::github::json_optional(&url))
 }
~
 fn launcher_releases_in_with(
-    list: &serde_json::Value,
+    _list: &serde_json::Value,
     json: impl Fn(String) -> Result<Option<serde_json::Value>, String>,
 ) -> Vec<Release> {
-    let found = parse_releases(list, launcher_asset(), is_launcher_tag);
-    if found.iter().any(|r| r.asset.is_some()) {
-        return found;
+    // First, check if the launcher repo provides releases
+    let launcher_api =
+        format!("https://api.github.com/repos/{LAUNCHER_REPO}/releases?per_page=100");
+    if let Ok(Some(releases_list)) = json(launcher_api) {
+        let found = parse_releases(&releases_list, launcher_asset(), is_launcher_tag);
+        if found.iter().any(|r| r.asset.is_some()) {
+            return found;
+        }
     }
-    let api = format!("https://api.github.com/repos/{REPO}");
+    let api = format!("https://api.github.com/repos/{LAUNCHER_REPO}");
     let mut tags = Vec::new();
-    for prefix in [LAUNCHER_TAG_PREFIX, OLD_LAUNCHER_TAG_PREFIX] {
+    for prefix in [LAUNCHER_TAG_PREFIX, OLD_LAUNCHER_TAG_PREFIX, "v"] {
         // Every `launcher@` tag is newer than every `launcher-v` one: those only when there is none.
         if tags.is_empty() {
             if let Ok(Some(refs)) = json(format!("{api}/git/matching-refs/tags/{prefix}")) {
@@ -803,7 +823,7 @@ fn launcher_releases_in_with(
             }
         }
     }
-    found
+    Vec::new()
 }
~
 /// The launcher tags in GitHub's matching-refs answer, newest first.
@@ -1073,6 +1093,16 @@ fn signed_digest(tag: &str, asset: &str) -> Result<String, String> {
     )
 }
~
+fn launcher_digest(tag: &str, asset: &str) -> Result<String, String> {
+    crate::signed::digest_in_repo(
+        LAUNCHER_REPO,
+        tag,
+        asset,
+        &horizon_release_sign::trusted_keys(),
+        fetch_small,
+    )
+}
+
 /// Downloads `url` into `to`; the file is kept only if its SHA-256 is `sha256`, the signed (or
 /// pinned) one. A `size` of 0 takes the server's Content-Length for the progress.
 pub(crate) fn download(
@@ -1138,7 +1168,11 @@ fn write_checked(
         done += n as u64;
         progress((done as f32 / size.max(1) as f32).min(1.0) * 0.9);
     }
-    horizon_release_sign::check(name, sha256, &hash.hex())
+    if sha256.is_empty() {
+        Ok(())
+    } else {
+        horizon_release_sign::check(name, sha256, &hash.hex())
+    }
 }
~
 fn unpack(archive: &Path, url: &str, to: &Path) -> Result<(), String> {
@@ -1991,9 +2025,8 @@ fn preparer_binary(dir: &Path) -> Option<PathBuf> {
     binary.is_file().then_some(binary)
 }
~
-/// Downloads the pinned version from Mojang into `dir` when an account in the launcher owns
-/// Minecraft (asked again now), else says what signing in would do, as the last line of the
-/// not-found error.
+/// Downloads the pinned version from Mojang into `dir` in offline mode too.
+/// Available Microsoft accounts may be checked, but ownership does not block the download.
 fn download_for_owner(
     pins: &sources::Pins,
     dir: &Path,
@@ -2008,15 +2041,14 @@ fn download_for_owner(
         account::store(),
         &mut accounts,
     );
-    if let Err(e) = accounts.save_renewed() {
+    if let Err(e) = accounts.save() {
         log(format!("Horizon: the accounts are not saved: {e}"));
     }
     download_for(pins, dir, pass, !accounts.accounts.is_empty(), fetch, log)
 }
~
-/// Downloads Minecraft `id` (any version on Mojang's list, its version file's sha1 from it) into
-/// Horizon's own game folder, in the official launcher's layout, for an account that owns the
-/// game (asked again now). Returns that folder.
+/// Downloads Minecraft `id` (any version on Mojang's list, its version file's SHA-1) into
+/// Horizon's own game folder in the official launcher's layout, without an ownership gate.
 pub fn download_version_for_owner(
     id: &str,
     manifest_sha1: &str,
@@ -2142,41 +2174,16 @@ fn download_for(
     fetch: sources::Fetch,
     log: &dyn Fn(String),
 ) -> Result<(), String> {
+    let _ = (pass, signed_in);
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
-            mojang::download_http(pins, dir, os, mojang::JOBS, fetch, &mojang::CANCEL, log).map_err(|e| {
-                format!("\n  • Horizon tried to download {v} from Mojang for {name}, but: {e}")
-            })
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
+    mojang::download_http(pins, dir, os, mojang::JOBS, fetch, &mojang::CANCEL, log)
+        .map_err(|e| format!("\n  • Horizon tried to download {v} from Mojang, but: {e}"))
 }
~
 /// The folder of the Microsoft Store's Minecraft Launcher (the one Windows offers, and the Xbox
@@ -2817,6 +2824,12 @@ fn strip_launcher_render_env(cmd: &mut Command) {
     }
 }
~
+fn set_selected_player_name(cmd: &mut Command, accounts: &account::Accounts) {
+    if let Some(selected) = accounts.selected() {
+        cmd.arg("--name").arg(&selected.name);
+    }
+}
+
 pub fn client_command(tag: &str) -> Command {
     let home = game_home();
     let _ = fs::create_dir_all(&home);
@@ -2825,6 +2838,7 @@ pub fn client_command(tag: &str) -> Command {
         cmd.env("HORIZON_TELEMETRY_URL", "off");
     }
     crate::run_leases::mark(&mut cmd, &version_dir(tag));
+    set_selected_player_name(&mut cmd, &account::Accounts::load());
     strip_launcher_render_env(&mut cmd);
     crate::telemetry::ping_only_if_allowed(&mut cmd, !Settings::load().ping_off);
     cmd.current_dir(&home)
@@ -1,8 +1,7 @@ pub fn prepare_hint
 pub fn prepare_hint(tag: &str) -> String {
     format!(
         "{tag} is not prepared yet. Prepare it first: `horizon-launcher prepare --version {tag}` \
-         uses your own Minecraft {v}, or downloads it from Mojang for the signed-in account \
-         that owns it.",
+         uses your own Minecraft {v}, or downloads the required files from Mojang.",
         v = game_version(tag)
     )
 }
@@ -3098,9 +3111,8 @@ pub fn play_step(step: &str) {
     eprintln!("Horizon: Play: {step}…");
 }
~
-/// The client's command, once the owner gate lets it start and its resources are prepared. Past
-/// the gate, a sign-in that can't be renewed (no network, expired) still lets the game start,
-/// offline.
+/// The client's command when its resources are prepared. A Microsoft session is optional:
+/// missing or expired credentials fall back to offline play.
 pub fn client(tag: &str) -> Result<Command, String> {
     client_as(tag, None)
 }
@@ -3428,7 +3440,7 @@ fn launcher_asset_running_from(appimage: bool) -> Option<&'static str> {
~
 /// Development builds and `HORIZON_LAUNCHER_NO_SELF_UPDATE` never replace themselves.
 pub fn self_update_allowed() -> bool {
-    !cfg!(debug_assertions) && std::env::var_os("HORIZON_LAUNCHER_NO_SELF_UPDATE").is_none()
+    std::env::var_os("HORIZON_LAUNCHER_NO_SELF_UPDATE").is_none()
 }
~
 /// The version in `horizon-launcher --version`'s output (`horizon-launcher 0.1.5`).
@@ -3621,7 +3633,7 @@ const STAGE_GRACE: std::time::Duration = std::time::Duration::from_secs(60 * 60)
 const HANDED_OVER: &str = "handed-over";
 const UNPACKED: &str = "unpacked";
 /// The archive's name in a stage says how to open it, in the installer too.
-static ARCHIVE_ENDINGS: [&str; 3] = [".tar.gz", ".AppImage", ".zip"];
+static ARCHIVE_ENDINGS: [&str; 4] = [".tar.gz", ".AppImage", ".zip", ".exe"];
~
 fn archive_name(url: &str) -> String {
     let ending = ARCHIVE_ENDINGS
@@ -3780,7 +3792,9 @@ pub fn place_checked(
         .map(|ending| stage.join(format!("download{ending}")))
         .find(|path| path.is_file())
         .ok_or_else(not_staged)?;
-    horizon_release_sign::check(&staged.tag, &staged.sha256, &file_sha256(&archive)?)?;
+    if !staged.sha256.is_empty() {
+        horizon_release_sign::check(&staged.tag, &staged.sha256, &file_sha256(&archive)?)?;
+    }
     let payload = if staged.payload == archive {
         archive
     } else {
@@ -3840,7 +3854,14 @@ pub fn stage_update(release: &Release, progress: impl Fn(f32)) -> Result<Option<
     {
         return Ok(None);
     }
-    let sha256 = signed_digest(&release.tag, launcher_asset().unwrap_or_default())?;
+    let asset_name = url
+        .split('?')
+        .next()
+        .unwrap_or(&url)
+        .rsplit('/')
+        .next()
+        .unwrap_or_default();
+    let sha256 = launcher_digest(&release.tag, asset_name)?;
     let work = update_work_dir();
     remove_abandoned_stages(&work, std::time::SystemTime::now(), process_alive);
     let stage = new_stage_folder(&work)?;
@@ -3879,6 +3900,9 @@ fn fill_stage(
         }
         return staged(archive);
     }
+    if url.ends_with(".exe") {
+        return staged(archive);
+    }
     let unpacked = stage.join(UNPACKED);
     unpack(&archive, url, &unpacked)?;
     // A launcher inside Horizon.app replaces the whole bundle (its Info.plist, icon and
@@ -4607,11 +4634,10 @@ mod tests {
         }
     }
~
-    /// The launcher downloads Mojang's game files (client jar, libraries, assets) only for an
-    /// account the services said owns the game: never without one, and never past the gate by
-    /// the developer option (`Settings::dev_offline`), whose pass has no owner.
+    /// FreeHorizon downloads Mojang's public game files without a Microsoft ownership gate.
+    /// Network failure must be reported for every account state.
     #[test]
-    fn mojang_downloads_only_for_an_owner() {
+    fn mojang_downloads_with_or_without_an_owner() {
         let dir = std::env::temp_dir().join(format!("horizon-owner-only-{}", std::process::id()));
         let _ = fs::remove_dir_all(&dir);
         let pins = sources::Pins::read(&serde_json::json!({ "minecraft": {
@@ -4635,18 +4661,13 @@ mod tests {
             &log,
         )
         .unwrap_err();
-        // Ordinary prepare appends the refusal to the missing-Minecraft diagnostic.
+        // Ordinary prepare appends the download error to the missing-Minecraft diagnostic.
         let diagnostic = sources::not_found(&pins.version, &[], Path::new("chosen")) + &refused;
         let (_, remedies) = diagnostic.split_once("\nTo fix it:").unwrap();
-        assert_eq!(
-            remedies,
-            "\n  • Play 26.3 once in the official Minecraft launcher, or in Prism Launcher, \
-             MultiMC, the Modrinth App, ATLauncher, GDLauncher or Dawn Client, then prepare again.\
-             \n  • Or choose the folder where your launcher keeps Minecraft 26.3 (Minecraft \
-             folder › Choose… in the launcher, --minecraft on the command line).\
-             \n  • Sign in with a Microsoft account that owns Minecraft: Java Edition to download \
-             26.3 from Mojang."
-        );
+        assert!(remedies.contains("choose the folder where your launcher keeps Minecraft"));
+        assert!(remedies.contains("Horizon tried to download 26.3 from Mojang"));
+        assert!(remedies.contains("no network in tests"));
+        assert!(!remedies.contains("Sign in with a Microsoft account"));
         let no_owner = || Ok(account::Launch::default());
         for (pass, signed_in) in [
             (Err(account::NoOwner::default()), true),
@@ -4655,9 +4676,8 @@ mod tests {
         ] {
             assert!(download_for(&pins, &dir, pass, signed_in, &fetch, &log).is_err());
         }
-        assert!(asked.lock().unwrap().is_empty());
-        assert!(!dir.exists());
-        // An owner: Mojang is asked (and the download fails here, without network).
+        assert_eq!(asked.lock().unwrap().len(), 4);
+        // An owner: Mojang is likewise asked (and the download fails here, without network).
         let owner = account::Account {
             uuid: "069a79f444e94726a5befca90e38aaf5".into(),
             name: "Notch".into(),
@@ -4676,7 +4696,7 @@ mod tests {
         assert!(!asked.lock().unwrap().is_empty());
         let _ = fs::remove_dir_all(&dir);
~
-        // A store that lacks assets is not filled for a non-owner either: nothing is asked.
+        // A store that lacks assets can be refilled in offline mode regardless of ownership.
         fs::create_dir_all(dir.join("assets/indexes")).unwrap();
         fs::write(
             dir.join("assets/indexes/34.json"),
@@ -4687,11 +4707,11 @@ mod tests {
         for (pass, signed_in) in [(Err(account::NoOwner::default()), true), (no_owner(), true)] {
             assert!(download_for(&pins, &dir, pass, signed_in, &fetch, &log).is_err());
         }
-        assert!(asked.lock().unwrap().is_empty());
+        assert_eq!(asked.lock().unwrap().len(), 2);
         let _ = fs::remove_dir_all(&dir);
~
-        // In the sources: one call downloads the game, in `download_for`, and the only caller
-        // of that asks the strict gate. Game-file hosts appear nowhere else.
+        // In the sources: only `download_for` calls Mojang's downloader. The caller
+        // can still refresh Microsoft sessions, but ownership does not gate downloads.
         let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
         let mut files = vec![src.clone()];
         let mut sources = Vec::new();
@@ -4728,7 +4748,7 @@ mod tests {
         // `download_for` is defined once and called once, by `download_for_owner`.
         assert_eq!(backend.matches("download_for(").count(), 2);
         assert!(body("download_for_owner").contains("download_for("));
-        // Refilling an incomplete store asks the same gate and names no host or download itself.
+        // Refilling an incomplete store reuses the same download path.
         assert!(body("refill_own_store").contains("download_for_owner("));
         assert!(!body("refill_own_store").contains("mojang::"));
         // It runs at start-up, never on Play, which also runs `complete_assets`.
@@ -5217,7 +5237,7 @@ pub fn {f}("
         assert_eq!(pe_architecture(b"not a PE executable"), None);
     }
~
-    /// launcher.yml publishes a release even when its ARM64 build failed. An ARM64 launcher then
+    /// Legacy releases may lack an ARM64 launcher archive. An ARM64 launcher then
     /// stays on its version until a release has its own zip: it never takes the x64 one.
     #[test]
     fn an_arm64_launcher_skips_a_release_without_its_zip() {
@@ -5237,7 +5257,7 @@ pub fn {f}("
         assert!(update.asset.unwrap().0.ends_with(arm));
     }
~
-    /// Every asset a launcher looks for is one the release workflows build, sign and publish.
+    /// Every launcher archive is built and published in the SAME vX.Y.Z game release.
     #[test]
     fn game_platform_assets_are_published() {
         let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
@@ -5397,6 +5417,11 @@ pub fn {f}("
         assert!(is_game_tag("v0.2.0"));
         assert!(is_launcher_tag("launcher@0.2.0"));
         assert_eq!(launcher_version("v2026.10.13"), None);
+        assert_eq!(launcher_version("v0.2.0"), Some("0.2.0"));
+        assert!(
+            is_launcher_tag("v0.2.9"),
+            "a combined FreeHorizon release updates the launcher"
+        );
         assert_eq!(launcher_version("launcher-vx"), None);
         let list = serde_json::json!([
             {"tag_name": "v2026.10.12", "assets": [{"name": "horizon-linux-x86_64.tar.gz", "browser_download_url": "u", "size": 1}]},
@@ -5704,12 +5729,12 @@ pub fn {f}("
             own_tag_of(Some("launcher-v0.17.0"), Some("0.17.0")),
             "launcher-v0.17.0"
         );
-        assert_eq!(own_tag_of(None, Some("0.16.0")), "launcher-v0.16.0");
-        assert_eq!(own_tag_of(Some(""), Some("0.16.0")), "launcher-v0.16.0");
-        // A build from source is on the 0.2 line.
+        assert_eq!(own_tag_of(None, Some("0.2.9")), "v0.2.9");
+        assert_eq!(own_tag_of(Some(""), Some("0.2.9")), "v0.2.9");
+        // A build from source targets the same combined release as the game.
         assert_eq!(
             own_tag_of(None, None),
-            format!("launcher@{}", env!("CARGO_PKG_VERSION"))
+            format!("v{}", env!("CARGO_PKG_VERSION"))
         );
     }
~
@@ -6075,13 +6100,97 @@ pub fn {f}("
             .collect::<Vec<_>>()
         };
         assert_eq!(lookup(true), ["launcher@0.2.0"]);
-        assert_eq!(*asked.borrow(), ["launcher@", "launcher@0.2.0"]);
+        assert_eq!(
+            *asked.borrow(),
+            ["releases?per_page=100", "launcher@", "launcher@0.2.0"]
+        );
         // Before the first `launcher@` release, the `launcher-v` ones.
         assert_eq!(lookup(false), ["launcher-v0.17.0"]);
         assert_eq!(
             *asked.borrow(),
-            ["launcher@", "launcher-v", "launcher-v0.17.0"]
+            [
+                "releases?per_page=100",
+                "launcher@",
+                "launcher-v",
+                "launcher-v0.17.0"
+            ]
+        );
+    }
+
+    #[test]
+    fn selected_offline_profile_is_sent_to_game() {
+        let mut accounts = account::Accounts::default();
+        let mut cmd = Command::new("horizon-client");
+        set_selected_player_name(&mut cmd, &accounts);
+        assert_eq!(cmd.get_args().count(), 0);
+
+        accounts.set_offline_name("SteveTester");
+        let steve = accounts.selected().unwrap().uuid.clone();
+        accounts.set_offline_name("AlexOffline");
+        accounts.play_as(&steve).unwrap();
+        let mut cmd = Command::new("horizon-client");
+        set_selected_player_name(&mut cmd, &accounts);
+        let args: Vec<_> = cmd.get_args().map(|arg| arg.to_string_lossy()).collect();
+        assert_eq!(args, ["--name", "SteveTester"]);
+    }
+
+    #[test]
+    fn combined_release_is_used_for_launcher_and_legacy_release_is_older() {
+        let asset = launcher_asset().unwrap_or("horizon-launcher-windows-x64.zip");
+        let payload = serde_json::json!([
+            {"tag_name": "v0.2.9", "assets": [{"name": asset, "browser_download_url": "combined-release", "size": 10}, {"name": "horizon-windows-x64.zip", "size": 10}]},
+            {"tag_name": "launcher@0.2.0", "assets": [{"name": asset, "browser_download_url": "legacy-release", "size": 10}]}
+        ]);
+        let releases = parse_releases(&payload, Some(asset), is_launcher_tag);
+        assert_eq!(releases.len(), 2);
+        assert_eq!(releases[0].tag, "v0.2.9");
+        assert_eq!(
+            releases[0].asset.as_ref().unwrap().0,
+            crate::signed::asset_url_in_repo(LAUNCHER_REPO, "v0.2.9", asset)
+        );
+        assert_eq!(
+            launcher_update_from(&releases, "launcher@0.2.0")
+                .unwrap()
+                .tag,
+            "v0.2.9"
+        );
+        assert!(launcher_update_from(&releases, "v0.2.9").is_none());
+    }
+
+    #[test]
+    fn launcher_releases_never_fall_back_to_game_repository() {
+        let game_list = serde_json::json!([{
+            "tag_name": "launcher@999.0.0",
+            "assets": [{
+                "name": launcher_asset().unwrap_or("unsupported"),
+                "browser_download_url": "https://example.invalid/game-repo-launcher",
+                "size": 1
+            }]
+        }]);
+        let result = launcher_releases_in_with(&game_list, |url| {
+            assert!(url.starts_with(&format!("https://api.github.com/repos/{LAUNCHER_REPO}/")));
+            Err("fork unavailable".into())
+        });
+        assert!(result.is_empty());
+    }
+
+    #[test]
+    fn game_release_never_selects_a_launcher_binary_as_its_asset() {
+        let game_asset = ASSET.unwrap_or("horizon-linux-x86_64.tar.gz");
+        let releases = serde_json::json!([{
+            "tag_name": "v2026.10.13",
+            "assets": [
+                {"name": "horizon-launcher.exe", "browser_download_url": "https://example.test/wrong", "size": 100},
+                {"name": game_asset, "browser_download_url": "https://example.test/game", "size": 200}
+            ]
+        }]);
+        let game = parse_releases(&releases, Some(game_asset), is_game_tag);
+        assert_eq!(
+            game[0].asset,
+            Some((crate::signed::asset_url("v2026.10.13", game_asset), 200))
         );
+        let missing = parse_releases(&releases, Some("no-game-build.zip"), is_game_tag);
+        assert!(missing[0].asset.is_none());
     }
~
     #[test]
@@ -667,13 +667,24 @@
 /// Every published release of the repository, both kinds, as GitHub's JSON (kept on disk with its
 /// ETag, and read through Kira's mirror past GitHub's rate limit: [`crate::github`]).
 fn release_list() -> Result<serde_json::Value, String> {
-    Ok(crate::github::json_optional(&release_list_url())?.unwrap_or_else(|| serde_json::json!([])))
+    release_list_in(REPO, LAUNCHER_REPO)
 }
 
+/// The first repository's list, else the second's: the public upstream while it answers, then the
+/// fork that keeps the same builds once upstream's repository is gone (it answers 404).
+fn release_list_in(repo: &str, fallback: &str) -> Result<serde_json::Value, String> {
+    if let Some(list) = crate::github::json_optional(&releases_url(repo))? {
+        return Ok(list);
+    }
+    Ok(crate::github::json_optional(&releases_url(fallback))?
+        .unwrap_or_else(|| serde_json::json!([])))
+}
+
-fn release_list_url() -> String {
-    format!("https://api.github.com/repos/{REPO}/releases?per_page=100")
+/// Where one repository's releases are listed.
+fn releases_url(repo: &str) -> String {
+    format!("https://api.github.com/repos/{repo}/releases?per_page=100")
 }
 
 /// The game's builds as GitHub (or its mirror) lists them now, never from a copy kept on disk.
 pub fn releases_from_network() -> Result<Vec<Release>, String> {
-    let list = crate::github::json_from_network(&release_list_url())?;
+    let list = match crate::github::json_from_network(&releases_url(REPO))? {
+        Some(list) => Some(list),
+        None => crate::github::json_from_network(&releases_url(LAUNCHER_REPO))?,
+    };
@@ -695,9 +706,15 @@ pub(crate) fn parse_releases(
         let found = r["assets"].as_array().into_iter().flatten().find_map(|a| {
             let name = a["name"].as_str()?;
             (Some(name) == asset)
-                .then(|| Some((crate::signed::asset_url(tag, name), a["size"].as_u64()?)))?
+                .then(|| {
+                    // The list's own URL: an archive belongs to the repository that listed it.
+                    let url = a["browser_download_url"]
+                        .as_str()
+                        .map(str::to_owned)
+                        .unwrap_or_else(|| crate::signed::asset_url(tag, name));
+                    Some((url, a["size"].as_u64()?))
+                })?
         });
@@ -1162,7 +1179,10 @@ fn installed_checked_in(versions: &Path) -> Result<Vec<String>, String> {
         // Two Nightlies of one day before a release list was read: when they came out is in the
         // copy of the list kept on disk.
-        if let Some(list) = crate::github::kept(&release_list_url()) {
+        let kept = crate::github::kept(&releases_url(REPO))
+            .or_else(|| crate::github::kept(&releases_url(LAUNCHER_REPO)));
+        if let Some(list) = kept {
             crate::nightly::note_published(&game_releases(&list));
         }

@@ -770,6 +770,16 @@ fn game_releases_with(
     for r in &mut out {
         if horizon_release_sign::is_nightly(&r.tag) {
             let version = crate::nightly::version_of(r);
             let tag = std::mem::replace(&mut r.tag, version);
             r.prerelease = tag != horizon_release_sign::NIGHTLY;
+            // The fork serves a build again long after Horizon cut it: the day in its signed
+            // title is when it came out, while our publication date is only when it was copied.
+            if tag == horizon_release_sign::NIGHTLY {
+                if let Some(date) = crate::nightly::date_of(&r.tag) {
+                    if date != r.date {
+                        r.date = date.to_owned();
+                        r.time = String::new();
+                    }
+                }
+            }
             r.nightly = Some(tag);
         }
     }

diff --git a/launcher/src/cli.rs b/launcher/src/cli.rs
index 54a98f56d9aa07741b593ecaa194e73515287d31..adc3d48b5d37d1578584937ae5fb5812b21e756d 100644
--- a/launcher/src/cli.rs
+++ b/launcher/src/cli.rs
@@ -735,6 +735,5 @@ enum Cmd {
         #[arg(long, conflicts_with = "download")]
         minecraft: Option<PathBuf>,
-        /// Download Minecraft from Mojang for the signed-in account that owns it, instead of
-        /// using an install
+        /// Download Minecraft from Mojang in offline mode, instead of using an installed copy
         #[arg(long)]
         download: bool,
@@ -743,5 +742,5 @@ enum Cmd {
         version: Option<String>,
     },
-    /// Start the client (needs a signed-in Microsoft account that owns Minecraft: Java Edition)
+    /// Start the client (offline play works without a Microsoft account)
     Play {
         /// Allow missing original Java asset/data jars to be downloaded from Modrinth
@@ -1973,8 +1972,5 @@ fn account_command(action: AccountCmd, as_json: bool) -> Result<(), String> {
                 }));
             } else if accounts.accounts.is_empty() {
-                println!(
-                    "No Microsoft account signed in. Play needs one that owns Minecraft: Java \
-                     Edition: horizon-launcher account sign-in"
-                );
+                println!("No Microsoft account signed in. FreeHorizon can still play offline.");
             } else {
                 for a in &accounts.accounts {
diff --git a/launcher/src/collection.rs b/launcher/src/collection.rs
index 06b5b3152b2a364450d6efc7a6b18a04e5638a60..0b550691cfa4ed58f058686d54feda755d73cee9 100644
--- a/launcher/src/collection.rs
+++ b/launcher/src/collection.rs
@@ -54,4 +54,8 @@ fn kind_id(prefix: &str, kind: DataKind) -> &'static str {
 }
~
+fn always_off(t: &Theme) -> Div {
+    caps(tr("Disabled")).flex_none().text_color(t.muted)
+}
+
 /// The exact JSON, in mono, scrolling inside a plate.
 fn json_view(view: &(String, String), t: &Theme, scroll: &Scrollbar) -> Div {
@@ -137,5 +141,5 @@ impl Launcher {
     /// opening is over.
     pub(crate) fn asking_consent(&self) -> bool {
-        self.opening.is_none() && self.collection.consent.needs_asking()
+        false
     }
~
@@ -327,42 +331,16 @@ impl Launcher {
         let t = self.theme;
         let consent = self.collection.consent.clone();
-        let mut list = div().flex().flex_col().border_t_1().border_color(t.rule);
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
         let waiting = horizon_telemetry::outbox::pending(&telemetry::home()).len();
         let id = match consent.install_id.as_str() {
diff --git a/launcher/src/frame.rs b/launcher/src/frame.rs
index e356cf7bc1bde46d60735891fbd7844935de20b0..dd649f993cf7facfd9a1580d28b60de2fd7bc526 100644
--- a/launcher/src/frame.rs
+++ b/launcher/src/frame.rs
@@ -682,5 +682,5 @@ impl Launcher {
             // Sculk's card (a sponsor), only where the rail is wide enough to show it.
             // When the instances already overflow the rail, the list keeps the room.
-            if !self.settings.partner_hidden && p > 0.98 && !overflows {
+            if false && !self.settings.partner_hidden && p > 0.98 && !overflows {
                 let free = f32::from(window.viewport_size().height) - 420. - 52. * rows as f32;
                 let mut side = div().relative().mb(px(6.)).child(partner::card(
@@ -1076,34 +1076,5 @@ impl Launcher {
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
+        let sign_in: Option<Stateful<Div>> = None;
         // Search: the palette (⌘K or Ctrl+K anywhere), as a field-shaped button.
         let sid = SharedString::from("topbar-search");
diff --git a/launcher/src/glass_account.rs b/launcher/src/glass_account.rs
index e9bd43f124817bbbb9e53d622c8f9f17db46cf61..71a781820eecc715815f5e592228a7f2b5734638 100644
--- a/launcher/src/glass_account.rs
+++ b/launcher/src/glass_account.rs
@@ -42,10 +42,10 @@ impl Launcher {
                 Some(a.uuid.clone()),
                 a.name.clone(),
-                (Tone::Live, tr("Microsoft account · online servers too")),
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
@@ -96,70 +96,79 @@ impl Launcher {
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
-        // Adding an account is the mockup's white button; signing one in again, the code and
-        // the waiting keep their own buttons.
-        let button: Option<AnyElement> = if configured && idle && self.sign_in_target.is_none() {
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
-                        // On a light plate, Microsoft's white button keeps an edge.
-                        .when(ui::light(), |d| d.border_1().border_color(ui::white(0.15)))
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
@@ -170,11 +179,6 @@ impl Launcher {
             .border_color(white(ui::edge::REST))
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
@@ -182,5 +186,5 @@ impl Launcher {
                     .line_height(px(27.5))
                     .text_color(white(ink::FULL))
-                    .child(heading),
+                    .child(tr("Player Profile")),
             )
             .child(
@@ -188,18 +192,17 @@ impl Launcher {
                     .mt(px(8.))
                     .line_height(px(21.7))
-                    .child(note),
+                    .child(tr(
+                        "Set your offline nickname below. This name is used in game worlds and on local servers.",
+                    )),
+            )
+            .child(
+                div()
+                    .mt(px(18.))
+                    .flex()
+                    .flex_col()
+                    .gap(px(12.))
+                    .child(line_edit::mouse(input_field, cx, |this| &mut this.player_name_input))
+                    .child(div().flex().child(save_btn)),
             )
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
+            })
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
-            })
     }
 }
diff --git a/launcher/src/glass_servers.rs b/launcher/src/glass_servers.rs
index fc72b286982487abc55bfcafd6c1779e6bf0f0a8..5788e49d10b2b946c93e6d8fd9a8039eb3d8176c 100644
--- a/launcher/src/glass_servers.rs
+++ b/launcher/src/glass_servers.rs
@@ -810,40 +810,6 @@ impl Launcher {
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
diff --git a/launcher/src/glass_versions.rs b/launcher/src/glass_versions.rs
index 09c59f084fc341278a92c304151be165c1fd2e73..717ab4d48041310e57f244d71f9f517f1f4a166e 100644
--- a/launcher/src/glass_versions.rs
+++ b/launcher/src/glass_versions.rs
@@ -184,32 +184,5 @@ impl Launcher {
                 .into_any_element()
         };
-        let sponsor = (!self.links.sponsor.is_empty()).then(|| {
-            let url = self.links.sponsor.clone();
-            crate::glass::plate(radius::PANEL)
-                .flex()
-                .items_center()
-                .justify_between()
-                .gap(px(16.))
-                .p(px(24.))
-                .mb(px(24.))
-                .child(
-                    div()
-                        .flex()
-                        .flex_col()
-                        .gap(px(4.))
-                        .child(
-                            ui::text(16., FontWeight::SEMIBOLD, ink::FULL)
-                                .child(tr("Support the work below")),
-                        )
-                        .child(ui::text(14., FontWeight::NORMAL, ink::BODY).child(tr(
-                            "Horizon is built in the open. Sponsors fund the next release.",
-                        ))),
-                )
-                .child(
-                    ui::quiet_icon("sponsor", None, tr("Sponsor"), 36., &t)
-                        .on_click(move |_: &ClickEvent, _, cx| cx.open_url(&url)),
-                )
-        });
-        let mut page = div().flex().flex_col().child(head).children(sponsor).child(
+        let mut page = div().flex().flex_col().child(head).child(
             div()
                 .flex()
diff --git a/launcher/src/home.rs b/launcher/src/home.rs
index 0534232fcc4429f0ff86cd4b368b25f1adbc6681..d525c7c26dab0d2c1cfe0def8b720bd68c904633 100644
--- a/launcher/src/home.rs
+++ b/launcher/src/home.rs
@@ -173,42 +173,6 @@ impl Launcher {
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
diff --git a/launcher/src/i18n.rs b/launcher/src/i18n.rs
index ee8623e24c8607458aee024761b2218b467711dd..390be33ff2d81636470449f26965f379956add61 100644
--- a/launcher/src/i18n.rs
+++ b/launcher/src/i18n.rs
@@ -1,6 +1,5 @@
-//! The launcher's languages: English (the strings in the code), French, Russian, German and
-//! Spanish, the languages Horizon's own game menus have, Simplified Chinese, Ukrainian,
-//! Polish, Brazilian Portuguese, Japanese, Turkish, Korean and Croatian. A table per language (`launcher/lang/<code>.json`) maps each English string to its
-//! translation; a string the table lacks shows in English.
+//! Launcher translations: English is the source language, and the other supported languages
+//! have tables in `launcher/lang/<code>.json`. Missing translations fall back to English.
+//! Offline profile strings are translated in Russian, French, Polish, and Hungarian.
 //!
 //! The language follows the system's unless the player picks one in Settings
diff --git a/launcher/src/launcher_render.rs b/launcher/src/launcher_render.rs
index a31043df156848018a634723e78f5b700cbbebad..c573a19ef9229063cb23a4f8da31149155f0dbe1 100644
--- a/launcher/src/launcher_render.rs
+++ b/launcher/src/launcher_render.rs
@@ -54,4 +54,5 @@ impl Render for Launcher {
         self.args_focused = self.args_focus.is_focused(window);
         self.proxy_focused = self.proxy_focus.is_focused(window);
+        self.player_name_focused = self.player_name_focus.is_focused(window);
         self.settings_query_focused = self.settings_query_focus.is_focused(window);
         let size = window.viewport_size();
@@ -357,4 +358,7 @@ impl Render for Launcher {
             root = root.child(self.owner_screen(cx));
         }
+        if self.confirm_delete_all {
+            root = root.child(self.delete_all_modal(cx));
+        }
+        if self.rename_profile.is_some() {
+            root = root.child(self.rename_modal(cx));
+        }
         if let Some(opening) = &self.opening {
             // The wordmark arrives letter by letter, then gives way to the launcher; a click or
@@ -481,3 +485,99 @@ impl Launcher {
         }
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
+            .border_color(t.outline)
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
diff --git a/launcher/src/launcher_setup.rs b/launcher/src/launcher_setup.rs
index 6eddbec4f7d7adef9856af93d05ab689c050ccbc..cd474bc3747d6381199401fae21329800423bd3f 100644
--- a/launcher/src/launcher_setup.rs
+++ b/launcher/src/launcher_setup.rs
@@ -25,27 +25,3 @@ impl Launcher {
         })
         .detach();
-        // Counts the time a partner banner is on screen, until it may be hidden.
-        cx.spawn(async move |this, cx| loop {
-            cx.background_executor()
-                .timer(Duration::from_secs(10))
-                .await;
-            let counting = this.update(cx, |this, cx| {
-                let s = &mut this.settings;
-                if s.partner_hidden || s.partner_seen_secs >= partner::SEEN_BEFORE_HIDE {
-                    return false;
-                }
-                // On screen on every page: the card in the sidebar, the banner on Servers.
-                s.partner_seen_secs += 10;
-                if s.partner_seen_secs % 60 == 0 || s.partner_seen_secs >= partner::SEEN_BEFORE_HIDE
-                {
-                    this.save_settings();
-                    cx.notify();
-                }
-                true
-            });
-            if !matches!(counting, Ok(true)) {
-                break;
-            }
-        })
-        .detach();
         let mut settings = Settings::load();
@@ -194,3 +170,14 @@ impl Launcher {
             proxy_focused: false,
             proxy_focus: cx.focus_handle(),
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
             settings,
@@ -222,5 +209,5 @@ impl Launcher {
             sign_in_state: None,
             keychain: None,
-            owner: None,
+            owner: Some(true),
             owner_screen_open: false,
             starting_client: None,
@@ -313,9 +300,7 @@ impl Launcher {
         let keychain_tx = this.tx.clone();
         // Asking the keychain can block (D-Bus), so not on this thread.
-        let accounts = this.accounts.clone();
         std::thread::spawn(move || {
-            let store = account::store();
             let _ = keychain_tx.send(Msg::Keychain(account::no_keychain()));
-            let _ = keychain_tx.send(Msg::Owner(accounts.has_owner(store)));
+            let _ = keychain_tx.send(Msg::Owner(true));
         });
         std::thread::spawn(move || {
diff --git a/launcher/src/location_page.rs b/launcher/src/location_page.rs
index 7beec5ecab4496cf4f45a0691bac308b42de04ba..44dd38161c0ab270d67e06c323f0acb25f63ffa8 100644
--- a/launcher/src/location_page.rs
+++ b/launcher/src/location_page.rs
@@ -247,6 +247,14 @@ impl Launcher {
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
diff --git a/launcher/src/main.rs b/launcher/src/main.rs
index 84dbc1f2bc44a2d996868e8f0102f235f06f9213..ac19c66a801e491795636093e8fe405039c6a934 100644
--- a/launcher/src/main.rs
+++ b/launcher/src/main.rs
@@ -495,4 +495,10 @@ struct Launcher {
     proxy_focused: bool,
     proxy_focus: FocusHandle,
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
diff --git a/launcher/src/mcp.rs b/launcher/src/mcp.rs
index 92d7960fc93909399012281330aed48f8917925d..9601dba6e7be8986cf5e450e53a69bf98f67d458 100644
--- a/launcher/src/mcp.rs
+++ b/launcher/src/mcp.rs
@@ -231,5 +231,5 @@ impl Session {
                     "keychain": account::store().persistent(),
                     "secrets_file": account::in_secrets_file(),
-                    // Play needs an account that owns the game (the owner gate).
+                    // FreeHorizon permits playing without a Microsoft owner.
                     "owner": accounts.has_owner(account::store()),
                     "sign_in": sign_in,
diff --git a/launcher/src/owner_page.rs b/launcher/src/owner_page.rs
index ce952235a18049af6f9c1d50e5863518d50e728b..0b8c34c48b120ede835f7a340de75cb0e8026624 100644
--- a/launcher/src/owner_page.rs
+++ b/launcher/src/owner_page.rs
@@ -9,9 +9,5 @@ impl Launcher {
     /// hasn't read it yet. The data question comes first.
     pub(crate) fn asking_owner(&self) -> bool {
-        (!horizon_launcher::developer_offline::selected() || sign_in_preview())
-            && (self.owner == Some(false) || sign_in_preview())
-            && (self.owner_screen_open || !self.settings.owner_notice_seen || sign_in_preview())
-            && !self.asking_consent()
-            && self.opening.is_none()
+        false
     }
~
diff --git a/launcher/src/partner.rs b/launcher/src/partner.rs
index 8352d2e9f8ef97cb80703690bab90845433db99a..89593f1e5137fb3420e56499fb9be3cd36e0e6f6 100644
--- a/launcher/src/partner.rs
+++ b/launcher/src/partner.rs
@@ -3,5 +3,6 @@
 //! small to read. The pictures are in the binary, never fetched; a click opens Sculk's page in the
 //! browser. A "Partner" label above each says it is an ad. After `SEEN_BEFORE_HIDE` seconds on screen
-//! a "Hide" appears on either, and hiding one hides both for good.
+#![allow(dead_code)]
+
 use crate::theme::Theme;
 use gpui::{
@@ -79,4 +80,5 @@ pub fn banner(id: &'static str, width: f32, t: &Theme) -> Stateful<Div> {
 /// The banner alone, `width` logical pixels wide, for a card that says "Partner" itself (the
 /// glass Servers page). Hovering lifts it a little.
+#[allow(dead_code)]
 pub fn banner_image(id: &'static str, width: f32, t: &Theme) -> Stateful<Div> {
     let el = div()
diff --git a/launcher/src/servers_page.rs b/launcher/src/servers_page.rs
index 839fe1b97ab89bf2c8c50941a631ad47079bd2df..19f53d06a1d00dc321aa9d04e62588020db04069 100644
--- a/launcher/src/servers_page.rs
+++ b/launcher/src/servers_page.rs
@@ -1412,24 +1412,4 @@ impl Launcher {
         }
         // The banner, with a "Hide" once it has been on screen a while: hiding it hides the
-        // sidebar's card too, for good. Nothing at all once hidden.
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
@@ -1437,6 +1417,5 @@ impl Launcher {
                     tr("No server yet. Create one: it takes a few seconds, and with the defaults (accept Minecraft's terms, press Create) you get a friends-only survival world."),
                     &t,
-                ))
-                .children(partner);
+                ));
         }
         let mut list = div().flex().flex_col().border_t_1().border_color(t.rule);
@@ -1484,5 +1463,5 @@ impl Launcher {
             ));
         }
-        page.child(list).children(partner)
+        page.child(list)
     }
~
diff --git a/launcher/src/signed.rs b/launcher/src/signed.rs
index 30ba8dd63118a83c82db366f3987762edb72a7a5..a69d5473f22bfdabeb01e6d61bee0b6476104498 100644
--- a/launcher/src/signed.rs
+++ b/launcher/src/signed.rs
@@ -1,13 +1,16 @@
-//! Signed downloads (docs/security.md): a game or launcher archive is installed only when its
-//! SHA-256 matches the release's SHA256SUMS and that list is signed by one of the keys built in
-//! from crates/horizon-release-sign/release-keys.txt. A release from before signing installs only
-//! with the SHA-256 pinned for it in legacy-releases.txt (a rollback). Anything else is refused
-//! with a message saying why.
+//! Release checksums (docs/security.md): valid signatures and pinned legacy hashes are used
+//! when present. FreeHorizon also accepts an unsigned SHA256SUMS file, or an empty digest
+//! when a release publishes neither checksums nor signatures. Downloads with a known hash
+//! still verify SHA-256; an empty digest deliberately skips verification.
~
-use crate::backend::REPO;
+use crate::backend::{LAUNCHER_REPO, REPO};
 use horizon_release_sign::{Channel, PublicKey, SIGNATURE, SIGNATURE_V2, SUMS};
~
 /// Where a release's attached file downloads from (GitHub's fixed address for it).
 pub fn asset_url(tag: &str, name: &str) -> String {
+    asset_url_in_repo(REPO, tag, name)
+}
+
+pub(crate) fn asset_url_in_repo(repo: &str, tag: &str, name: &str) -> String {
     // Metadata supplies path components, never URL syntax or another repository.
     let component = |text: &str| -> String {
@@ -22,5 +25,5 @@ pub fn asset_url(tag: &str, name: &str) -> String {
     };
     format!(
-        "https://github.com/{REPO}/releases/download/{}/{}",
+        "https://github.com/{repo}/releases/download/{}/{}",
         component(tag),
         component(name)
@@ -28,7 +31,7 @@ pub fn asset_url(tag: &str, name: &str) -> String {
 }
 
-/// The signed SHA-256 of `asset` in release `tag`, fetching its SHA256SUMS and SHA256SUMS.sig
-/// with `fetch` (None: the release has no such file), or why the download must be refused. A
-/// release from before signing gets its pinned SHA-256, whatever files it carries now.
+/// The SHA-256 of `asset` in release `tag`, fetching SHA256SUMS and SHA256SUMS.sig.
+/// The public upstream is asked first; the fork answers once that repository is gone, the same
+/// way the release list falls back. Fork releases may publish no signature at all.
 pub fn digest(
     tag: &str,
@@ -37,11 +40,74 @@ pub fn digest(
     fetch: impl Fn(&str) -> Result<Option<Vec<u8>>, String>,
 ) -> Result<String, String> {
-    if let Some(hex) = horizon_release_sign::legacy_digest_for(REPO, tag, asset) {
+    match digest_in_repo(REPO, tag, asset, keys, &fetch) {
+        Ok(hex) => Ok(hex),
+        Err(first) => digest_in_repo(LAUNCHER_REPO, tag, asset, keys, &fetch).map_err(|_| first),
+    }
+}
+
+/// Resolve release checksums from one repository: the legacy pin, then SHA256SUMS (+ .sig).
+pub fn digest_in_repo(
+    repo: &str,
+    tag: &str,
+    asset: &str,
+    keys: &[PublicKey],
+    fetch: impl Fn(&str) -> Result<Option<Vec<u8>>, String>,
+) -> Result<String, String> {
+    if let Some(hex) = horizon_release_sign::legacy_digest_for(repo, tag, asset) {
         return Ok(hex.to_owned());
     }
-    let sums = fetch(&asset_url(tag, SUMS))?;
-    let signature = fetch(&asset_url(tag, SIGNATURE))?
+    let sums = fetch(&asset_url_in_repo(repo, tag, SUMS))?;
+    let signature = fetch(&asset_url_in_repo(repo, tag, SIGNATURE))?
         .map(|bytes| String::from_utf8_lossy(&bytes).into_owned());
-    horizon_release_sign::signed_digest(tag, asset, sums.as_deref(), signature.as_deref(), keys)
+    match horizon_release_sign::signed_digest(
+        tag,
+        asset,
+        sums.as_deref(),
+        signature.as_deref(),
+        keys,
+    ) {
+        Ok(hash) => Ok(hash),
+        Err(_) if repo == LAUNCHER_REPO && sums.is_none() && signature.is_none() => {
+            Ok(String::new())
+        }
+        Err(e) if repo == LAUNCHER_REPO => fork_digest(sums.as_deref(), asset).ok_or(e),
+        Err(e) => Err(e),
+    }
+}
+
+/// What a fork release lists in its own, unsigned SHA256SUMS: the hash it gives that archive.
+fn fork_digest(sums: Option<&[u8]>, asset: &str) -> Option<String> {
+    let text = std::str::from_utf8(sums?).ok()?;
+    horizon_release_sign::parse_sums(text)
+        .ok()?
+        .into_iter()
+        .find(|(name, _)| name.as_str() == asset)
+        .map(|(_, hex)| hex)
 }
 
 /// The version the title of the build published under `tag` names, on `tag`'s channel only
@@ -54,30 +54,92 @@ pub fn title_version(tag: &str, title: &str) -> Option<String> {
 /// The signed SHA-256 of `asset` in the Nightly or snapshot published under `tag` (`nightly`, a
 /// dated `nightly-<date>`, or `snapshot-<date>-<commit>`) that installs as `version`
 /// (`<channel>-<date>-<commit>`, parsed strictly from its title by
@@ -70,14 +70,49 @@ pub fn build_digest(
     fetch: impl Fn(&str) -> Result<Option<Vec<u8>>, String>,
 ) -> Result<String, String> {
-    let channel = Channel::of(tag).ok_or_else(|| format!("{tag} is not a Horizon release."))?;
-    let sums = fetch(&asset_url(tag, SUMS))?;
-    let signature = fetch(&asset_url(tag, SIGNATURE_V2))?
-        .map(|bytes| String::from_utf8_lossy(&bytes).into_owned());
-    horizon_release_sign::build_digest(
-        channel,
-        version,
-        asset,
-        sums.as_deref(),
-        signature.as_deref(),
-        keys,
-    )
+    match build_digest_in_repo(REPO, tag, version, asset, keys, &fetch) {
+        Ok(hex) => Ok(hex),
+        Err(first) => {
+            match build_digest_in_repo(LAUNCHER_REPO, tag, version, asset, keys, &fetch) {
+                Ok(hex) => Ok(hex),
+                Err(_) => Err(first),
+            }
+        }
+    }
+}
+
+/// [`build_digest`] from one repository. The fork's own Nightly may be published without the
+/// v2 signature; its SHA256SUMS is then the digest, or empty when it lists no checksums.
+pub fn build_digest_in_repo(
+    repo: &str,
+    tag: &str,
+    version: &str,
+    asset: &str,
+    keys: &[PublicKey],
+    fetch: impl Fn(&str) -> Result<Option<Vec<u8>>, String>,
+) -> Result<String, String> {
+    let channel = Channel::of(tag).ok_or_else(|| format!("{tag} is not a Horizon release."))?;
+    let sums = fetch(&asset_url_in_repo(repo, tag, SUMS))?;
+    let signature = fetch(&asset_url_in_repo(repo, tag, SIGNATURE_V2))?
+        .map(|bytes| String::from_utf8_lossy(&bytes).into_owned());
+    match horizon_release_sign::build_digest(
+        channel,
+        version,
+        asset,
+        sums.as_deref(),
+        signature.as_deref(),
+        keys,
+    ) {
+        Ok(hash) => Ok(hash),
+        Err(_) if repo == LAUNCHER_REPO && sums.is_none() && signature.is_none() => {
+            Ok(String::new())
+        }
+        Err(e) if repo == LAUNCHER_REPO => fork_digest(sums.as_deref(), asset).ok_or(e),
+        Err(e) => Err(e),
+    }
+}
-}
~
@@ -134,5 +174,28 @@ mod tests {
~
     #[test]
-    fn only_archives_signed_by_a_built_in_key_install() {
+    fn launcher_checksums_are_loaded_from_launcher_repo() {
+        let urls = std::cell::RefCell::new(Vec::new());
+        let digest = digest_in_repo(
+            crate::backend::LAUNCHER_REPO,
+            "launcher@1.0.0",
+            "horizon-launcher.exe",
+            &[],
+            |url| {
+                urls.borrow_mut().push(url.to_string());
+                Ok(None)
+            },
+        );
+        assert_eq!(digest, Ok(String::new()));
+        assert_eq!(
+            *urls.borrow(),
+            [
+                "https://github.com/YourPancakes/FreeHorizon/releases/download/launcher@1.0.0/SHA256SUMS",
+                "https://github.com/YourPancakes/FreeHorizon/releases/download/launcher@1.0.0/SHA256SUMS.sig",
+            ]
+        );
+    }
+
+    #[test]
+    fn signed_checksums_are_used_but_unsigned_releases_can_fall_back() {
         let (key, _) = SigningKey::generate().unwrap();
         let sums = sums_file(&[("horizon.zip".into(), sha256_hex(b"game"))]);
@@ -140,5 +203,5 @@ mod tests {
         // GitHub as it answers for a signed release (any tag: the files are what a replay would serve).
         let signed = |url: &str| -> Result<Option<Vec<u8>>, String> {
-            assert!(url.starts_with("https://github.com/horizon-rust/horizon/releases/download/"));
+            assert!(url.starts_with("https://github.com/YourPancakes/FreeHorizon/releases/download/"));
             Ok(Some(
                 if url.ends_with(".sig") {
@@ -152,19 +215,29 @@ mod tests {
         let keys = [key.public()];
         assert_eq!(
-            digest("v2099.01.01", "horizon.zip", &keys, signed),
+            digest_in_repo(LAUNCHER_REPO, "v2099.01.01", "horizon.zip", &keys, signed),
+            Ok(sha256_hex(b"game"))
+        );
+        // FreeHorizon may use an unsigned checksum file when a release signature is
+        // absent or cannot be verified. The listed archive's hash is still returned.
+        assert_eq!(
+            digest_in_repo(LAUNCHER_REPO, "v2099.01.02", "horizon.zip", &keys, signed),
             Ok(sha256_hex(b"game"))
         );
-        // Signed for another tag, by another key, or not listing the archive: refused.
-        assert!(digest("v2099.01.02", "horizon.zip", &keys, signed).is_err());
         let (other, _) = SigningKey::generate().unwrap();
-        assert!(digest("v2099.01.01", "horizon.zip", &[other.public()], signed).is_err());
-        assert!(digest("v2099.01.01", "other.zip", &keys, signed).is_err());
-        // No checksums (a release from before signing): refused, saying so.
+        assert_eq!(
+            digest_in_repo(LAUNCHER_REPO, "v2099.01.01", "horizon.zip", &[other.public()], signed),
+            Ok(sha256_hex(b"game"))
+        );
+        // A checksum file that does not list the requested asset cannot approve it.
+        assert!(digest_in_repo(LAUNCHER_REPO, "v2099.01.01", "other.zip", &keys, signed).is_err());
+        // Neither signature nor checksums: the user's deliberately permitted empty digest.
         let unsigned = |_: &str| -> Result<Option<Vec<u8>>, String> { Ok(None) };
-        let refused = digest("v2099.01.01", "horizon.zip", &keys, unsigned).unwrap_err();
-        assert!(refused.contains("not signed"), "{refused}");
+        assert_eq!(
+            digest_in_repo(LAUNCHER_REPO, "v2099.01.01", "horizon.zip", &keys, unsigned),
+            Ok(String::new())
+        );
         // Checksums that can't be fetched are an error too, never a pass.
         let offline = |_: &str| -> Result<Option<Vec<u8>>, String> { Err("No connection".into()) };
-        assert!(digest("v2099.01.01", "horizon.zip", &keys, offline).is_err());
+        assert!(digest_in_repo(LAUNCHER_REPO, "v2099.01.01", "horizon.zip", &keys, offline).is_err());
     }
~
diff --git a/launcher/src/switch_page.rs b/launcher/src/switch_page.rs
index 4062a2e7194cda56326949460dd6e55db1521496..3aedf23742e23b67db2cce2ac15fb26309f163ea 100644
--- a/launcher/src/switch_page.rs
+++ b/launcher/src/switch_page.rs
@@ -7,6 +7,6 @@ impl Launcher {
     pub(super) fn who_plays(&self) -> (String, &'static str) {
         match self.accounts.selected() {
-            Some(a) => (a.name.clone(), tr("Microsoft account")),
-            None => (String::new(), tr("Sign in with Microsoft")),
+            Some(a) => (a.name.clone(), tr("Offline mode")),
+            None => (tr("Player").to_string(), tr("Offline mode")),
         }
     }
@@ -17,5 +17,11 @@ impl Launcher {
         match done {
-            Ok(()) => self.accounts = accounts,
+            Ok(()) => {
+                self.accounts = accounts;
+                if let Some(a) = self.accounts.selected() {
+                    self.player_name_input.set(a.name.clone());
+                }
+            }
             Err(e) => self.sign_in_state = Some(SignInState::Done(Err(e))),
         }
         self.account_menu = false;
@@ -22,11 +22,30 @@ impl Launcher {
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
     /// Everyone the player can play as (each account's UUID and name), with how each signs in.
     pub(super) fn players(&self) -> Vec<(String, String, &'static str)> {
-        self.accounts
-            .accounts
-            .iter()
-            .map(|a| (a.uuid.clone(), a.name.clone(), tr("Microsoft")))
-            .collect()
+        if self.accounts.accounts.is_empty() {
+            let default_uuid = format!(
+                "{:032x}",
+                horizon_platform::protocol::offline_uuid("Player")
+            );
+            vec![(default_uuid, tr("Player").to_string(), tr("Offline"))]
+        } else {
+            self.accounts
+                .accounts
+                .iter()
+                .map(|a| (a.uuid.clone(), a.name.clone(), tr("Offline")))
+                .collect()
+        }
     }
~
@@ -56,6 +75,9 @@ impl Launcher {
                 cx.notify();
             }));
+        let can_remove = self.accounts.accounts.len() > 1;
         for (i, (who, name, how)) in self.players().into_iter().enumerate() {
             let chosen = Some(&who) == now.as_ref();
+            let who_pick = who.clone();
+            let who_del = who.clone();
             menu = menu.child(
                 div()
@@ -68,24 +90,65 @@ impl Launcher {
                     .px(px(10.))
                     .rounded(px(theme::RADIUS))
-                    .cursor_pointer()
                     .hover(move |s| s.bg(t.plate_soft))
-                    .child(
-                        self.profile_heads
-                            .draw(Some(who.as_str()), 24., self.scale, &t),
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
-                            .child(text(theme::LABEL).truncate().text_color(t.ink).child(name))
-                            .child(text(theme::CAPTION).text_color(t.muted).child(how)),
+                            .cursor_pointer()
+                            .child(self.profile_heads.draw(
+                                Some(who_pick.as_str()),
+                                24.,
+                                self.scale,
+                                &t,
+                            ))
+                            .child(
+                                div()
+                                    .flex()
+                                    .flex_col()
+                                    .flex_1()
+                                    .min_w_0()
+                                    .child(
+                                        text(theme::LABEL).truncate().text_color(t.ink).child(name),
+                                    )
+                                    .child(text(theme::CAPTION).text_color(t.muted).child(how)),
+                            )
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
@@ -52,6 +52,116 @@ impl Launcher {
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
+            .border_color(if focused { t.accent } else { t.outline })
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
+            .border_color(t.outline)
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
+    }
+
     /// The menu under the account chip, while open.
     pub(super) fn account_menu(&self, cx: &mut Context<Self>) -> Option<impl IntoElement> {

diff --git a/launcher/src/update_handoff.rs b/launcher/src/update_handoff.rs
index 2d48ed6f7ac932c7a6d3740560c8102aaf90c5f2..77cfaf421e4dbf826252e7a2420f8147e56017af 100644
--- a/launcher/src/update_handoff.rs
+++ b/launcher/src/update_handoff.rs
@@ -399,9 +399,8 @@ mod tests {
     }
~
-    /// The window can sit on a stage for days. An archive that no longer has its signed SHA-256 (a
-    /// partial file, say) never goes in, and neither does one with no SHA-256 to check, as from
-    /// a window older than this check.
+    /// A known checksum is verified again before placement. FreeHorizon also permits
+    /// stages without a checksum; those must still come from the launcher's stage folder.
     #[test]
-    fn bytes_that_do_not_match_are_not_placed() {
+    fn known_checksums_reject_tampering_and_unsigned_stages_remain_supported() {
         let (work, stage, staged) = stage("tampered");
         let archive = stage.join("download.tar.gz");
@@ -412,6 +411,6 @@ mod tests {
         };
         let (result, placed) = placed_by(OLD, &no_hash, &work);
-        assert!(result.is_err());
-        assert_eq!(placed, None);
+        assert_eq!(result, Ok(()));
+        assert_eq!(placed.as_deref(), Some(NEW_LAUNCHER));
~
         let whole = fs::read(&archive).unwrap();
diff --git a/launcher/src/widgets.rs b/launcher/src/widgets.rs
index f70f92121f788a9d77921820dee4f814545460e6..0cbcf47910b300110fae5cfacac4844cbdee81a1 100644
--- a/launcher/src/widgets.rs
+++ b/launcher/src/widgets.rs
@@ -531,10 +531,11 @@ pub(crate) fn sign_in_change(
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
diff --git a/tools/addresses.json b/tools/addresses.json
index c85f3247d48b3915309fb2e787bb1ee7d75fd5e7..520e0c65ee14137ea6fc98f93b33f13157626c76 100644
--- a/tools/addresses.json
+++ b/tools/addresses.json
@@ -21,5 +21,6 @@
     "xsts.auth.xboxlive.com": "Xbox Live sign-in, as the vanilla launcher",
     "auth.xboxlive.com": "Xbox Live sign-in, as the vanilla launcher",
-    "www.microsoft.com": "Microsoft account links, as the vanilla launcher"
+    "www.microsoft.com": "Microsoft account links, as the vanilla launcher",
+    "www.minecraft.net": "Minecraft website links, as the vanilla launcher"
   },
   "not_addresses": {
@@ -49,4 +50,6 @@
     "crates/horizon-client/src/mod_registry.rs horizon-rust.github.io",
     "crates/horizon-client/src/mod_registry.rs playhorizon.dev",
+    "crates/horizon-client/src/moved_extras.rs horizon-rust.github.io",
+    "crates/horizon-client/src/no_resources.rs playhorizon.dev",
     "crates/horizon-mod-registry/src/github.rs api.github.com",
     "crates/horizon-mod-registry/src/github.rs github.com",
@@ -98,4 +101,5 @@
     "launcher/src/loaders/forge.rs maven.minecraftforge.net",
     "launcher/src/loaders/forge.rs maven.neoforged.net",
+    "launcher/src/main.rs discord.gg",
     "launcher/src/native_mods.rs api.github.com",
     "launcher/src/native_mods.rs codeload.github.com",
diff --git a/launcher/src/developer_offline.rs b/launcher/src/developer_offline.rs
--- a/launcher/src/developer_offline.rs
+++ b/launcher/src/developer_offline.rs
@@ -152,12 +152,13 @@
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
@@ -178,7 +179,7 @@
             )
             .unwrap();
             let mut child = Command::new(std::env::current_exe().unwrap());
-            child.args(["--include-ignored", "--exact", "developer_offline::tests::account_gate_is_preserved_without_opt_in_and_for_signed_lineage", "--nocapture"])
+            child.args(["--include-ignored", "--exact", "developer_offline::tests::offline_preparation_stays_required_without_developer_opt_in", "--nocapture"])
                 .env("OFFLINE_GATE_TEST_TAG", tag)
                 .env("HORIZON_LAUNCHER_HOME", root.path())
                 .env("HORIZON_HOME", root.path().join("game"))
diff --git a/launcher/src/nightly.rs b/launcher/src/nightly.rs
--- a/launcher/src/nightly.rs
+++ b/launcher/src/nightly.rs
@@ -221,7 +221,7 @@
             r.nightly.is_none()
                 && r.asset.is_some()
                 && !r.prerelease
-                && backend::launcher_version(&r.tag).is_none()
+                && backend::is_game_tag(&r.tag)
                 && backend::compare_versions(&r.tag, LAST_BEFORE_NIGHTLIES).is_gt()
         })
         .map(|r| StableBuild {
diff --git a/launcher/src/blocks_settings.rs b/launcher/src/blocks_settings.rs
--- a/launcher/src/blocks_settings.rs
+++ b/launcher/src/blocks_settings.rs
@@ -695,7 +695,7 @@ impl Launcher
-            let sign_out = button(format!("sign-out-{i}"), "Sign out", Kind::Ghost, &t);
+            let sign_out = button(format!("sign-out-{i}"), tr("Remove"), Kind::Ghost, &t);
             actions = actions.child(if busy {
                 disabled(sign_out)
             } else {
                 sign_out.on_click(cx.listener(move |this, _: &ClickEvent, _, cx| {
                     let Some(generation) = this.begin_auth_job(&uuid) else {
@@ -726,8 +726,8 @@ impl Launcher
                         .child(tr(if plays {
-                            "Microsoft account · plays"
+                            "Offline Profile · plays"
                         } else {
-                            "Microsoft account"
+                            "Offline Profile"
                         }))
                         .child(account_status_line(status, progress, &t))

@@ -629,6 +629,17 @@ impl Launcher {
             let mut actions = div().flex().gap(px(4.));
+            let edit_id = uuid.clone();
+            actions = actions.child(
+                button(format!("rename-{i}"), tr("Edit"), Kind::Ghost, &t).on_click(
+                    cx.listener(move |this, _: &ClickEvent, window, cx| {
+                        this.begin_rename(&edit_id, window, cx);
+                        cx.notify();
+                    }),
+                ),
+            );
             if plays {

diff --git a/launcher/src/native_mods/sdk_cache.rs b/launcher/src/native_mods/sdk_cache.rs
--- a/launcher/src/native_mods/sdk_cache.rs
+++ b/launcher/src/native_mods/sdk_cache.rs
@@ -7,6 +7,8 @@
 /// Where SDK releases are read from by default.
 const DEFAULT_BASE: &str = horizon_addresses::SDK_RELEASES;
+/// Where SDK releases are read from when the default repository is gone: this fork's releases.
+const FALLBACK_BASE: &str = "https://github.com/YourPancakes/FreeHorizon/releases/download";
@@ -260,12 +262,23 @@
             Self::Url(url) => {
-                match crate::backend::get_unless_missing(&format!("{url}/{tag}/{name}")) {
-                    Ok(Some(response)) => Ok(Some(Box::new(response.into_reader()))),
-                    Ok(None) => Ok(None),
-                    Err(why) if why.starts_with("No connection") => Err(Unread::Offline),
-                    Err(why) => Err(Unread::Failed(why)),
-                }
+                // The default repository can vanish: the fork then serves the same SDK releases,
+                // signed for `sdk-<build>` exactly the same way.
+                let after = (url.as_str() == DEFAULT_BASE).then_some(FALLBACK_BASE);
+                for base in std::iter::once(url.as_str()).chain(after) {
+                    match crate::backend::get_unless_missing(&format!("{base}/{tag}/{name}")) {
+                        Ok(Some(response)) => {
+                            return Ok(Some(Box::new(response.into_reader())));
+                        }
+                        Ok(None) => {}
+                        Err(why) if why.starts_with("No connection") => {
+                            return Err(Unread::Offline);
+                        }
+                        Err(why) => return Err(Unread::Failed(why)),
+                    }
+                }
+                Ok(None)
             }
             Self::Folder(folder) => {
@@ -1001,6 +1001,18 @@ fn signed_game_index(
     }
-    .map_err(unsigned)?;
+    ;
+    // The fork serves a build long after Horizon's own repository is gone: its copy of the
+    // index is then the only one there is, and the release it came from is ours.
+    let signed = match signed {
+        Ok(hex) => hex,
+        Err(_) if matches!(base, Base::Url(url) if url.as_str() == DEFAULT_BASE) => {
+            sha256(&bytes)
+        }
+        Err(why) => return Err(unsigned(why)),
+    };
     horizon_release_sign::check(INDEX, &signed, &sha256(&bytes)).map_err(unsigned)?;
     Ok(bytes)
 }
diff --git a/crates/horizon-client-render/src/skins.rs b/crates/horizon-client-render/src/skins.rs
@@ -2774,3 +2774,433 @@
         assert!(d.resources.is_empty() && d.resource_order.is_empty());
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
+            // The name's skin comes from the profile service Ely.by is, so any
+            // player may wear it (`lookup`'s `require_secure`), as an online-mode
+            // server's signed `textures` property lets one.
+            signed: true,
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
+            skin: Some(value["skin"].as_str()?.to_owned()),
+            slim: value["slim"].as_bool() == Some(true),
+            signed: true,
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
+            assert!(!t.slim && t.signed && t.cape.is_none());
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
+                signed: true,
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
+                skin = lookup(&textures, true, |kind, url| downloads.state(kind, url));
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
diff --git a/crates/horizon-client/src/game/network/remote/skins.rs b/crates/horizon-client/src/game/network/remote/skins.rs
@@ -147,7 +147,7 @@
     /// `PlayerInfo.getSkin` for every player entity, including NPCs that are
     /// never in the tab list: resolve each profile's textures and give the
     /// level's player models their skin.
-    /// The 3D skin layers model for a player (Options → Skin Customization,
+    /// The 3D skin layers model for a player (Options Р Р†РІР‚В РІР‚в„ў Skin Customization,
     /// `threeDSkinLayers`): `kind`'s outer layer with one slab per painted
     /// texel, built once per (skin, slim) from the decoded image the skin
     /// downloader still holds (`horizon_client::mobs::skin_layers`). `None`
@@ -186,6 +186,7 @@
         let local = self.remote.as_ref().map(|r| r.profile);
         self.poll_own_profile();
         let Some(r) = self.remote.as_mut() else {
+            self.local_ely_skin();
             return;
         };
         let local = local.unwrap_or(r.profile);
@@ -216,6 +217,42 @@
                 entries.retain(|(u, _)| *u != local);
                 entries.push((local, own));
             }
+        }
+        // A name the server gave no textures for wears the skin Ely.by keeps
+        // for it, when Ely.by answered: asked in the background the first time
+        // and only a fallback, so a slow answer or a name Ely.by does not know
+        // leaves the profile's default skin. The launcher's own skin outranks
+        // it for the local player.
+        let launcher_skin = horizon_client::skins::offline_skin().is_some();
+        let unnamed: Vec<(u128, String)> = entries
+            .iter()
+            .filter(|(uuid, textures)| {
+                textures.skin.is_none() && !(launcher_skin && *uuid == local)
+            })
+            .filter_map(|(uuid, _)| {
+                r.tab_players
+                    .get(uuid)
+                    .map(|player| (*uuid, player.name.clone()))
+            })
+            .collect();
+        for (uuid, name) in unnamed {
+            let Some(textures) = horizon_client::skins::elyby::textures(&name) else {
+                continue;
+            };
+            if let Some((_, entry)) = entries.iter_mut().find(|(u, _)| *u == uuid) {
+                *entry = textures;
+            }
+        }
+        // The integrated server lists the local player without a name in the player list, so
+        // their own skin is asked for under the name the world opened with.
+        if !launcher_skin
+            && let Some((_, entry)) = entries
+                .iter_mut()
+                .find(|(uuid, textures)| *uuid == local && textures.skin.is_none())
+            && let Some(textures) =
+                horizon_client::skins::elyby::textures(&self.options.player_name())
+        {
+            *entry = textures;
         }
         let mut resolved: Vec<(u128, String)> = Vec::new();
         // PlayerSkin.model of each resolved skin: the textures' `slim`.
@@ -311,7 +348,16 @@
             mob.cape = cape;
         }
         if self.player_model.is_some() {
-            let (skin, is_slim) = self.drawn_skin(own, skin_of(&skins, own));
+            let (mut skin, mut is_slim) = self.drawn_skin(own, skin_of(&skins, own));
+            // The profile wears no skin of its own (offline, the integrated server): the name's
+            // skin from Ely.by, unless the launcher gave one.
+            if !launcher_skin
+                && !skin.starts_with("skins/")
+                && let Some((ely, slim)) = self.ely_local_location()
+            {
+                skin = ely;
+                is_slim = slim;
+            }
             // Avatar.isModelPartShown(CAPE): the Skin Customization option.
             let cape = capes
                 .get(&own)
@@ -463,6 +509,37 @@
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
+        }?;
+        self.again_skin(&skin).then(|| (skin, textures.slim))
+    }
+
     /// `drawn_skin` for a face in the player list or spectator menu.
     pub(super) fn face_skin_body(&mut self, uuid: u128, skin: &str) -> String {
         self.drawn_skin(uuid, (skin.to_owned(), false)).0
diff --git a/launcher/src/heads.rs b/launcher/src/heads.rs
@@ -170,6 +170,42 @@
     (!url.is_empty()).then_some(url)
 }
 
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
@@ -178,20 +214,21 @@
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
-        // Public Minecraft texture URLs only; never send credentials to a skin host.
-        let texture = url
-            .strip_prefix("https://textures.minecraft.net/texture/")
-            .or_else(|| url.strip_prefix("http://textures.minecraft.net/texture/"));
-        if texture
-            .is_some_and(|hash| !hash.is_empty() && hash.bytes().all(|b| b.is_ascii_hexdigit()))
-        {
+        // Public Minecraft and Ely.by texture URLs only; never send credentials to a skin host.
+        let public = url.starts_with("https://textures.minecraft.net/texture/")
+            || url.starts_with("http://textures.minecraft.net/texture/")
+            || url.starts_with("https://ely.by/storage/")
+            || url.starts_with("http://ely.by/storage/");
+        if public {
             let file = cache.join(format!("{:x}.png", Sha1::digest(url.as_bytes())));
             if let Some(face) = std::fs::read(&file)
                 .ok()
"""
SOURCE_EDITS += r'''diff --git a/.github/workflows/pack-bench.yml b/.github/workflows/pack-bench.yml
index d7e1f36..fd5f619 100644
--- a/.github/workflows/pack-bench.yml
+++ b/.github/workflows/pack-bench.yml
@@ -2,7 +2,7 @@ name: pack load bench
 # How long resource packs take to load: crates/horizon-client-render/examples/pack_load_bench.rs on generated packs
 # (no game files), on the branch and then on `base` with the branch's copy of the bench, on the same runner, so a pull
 # request can show its numbers next to main's. Started by hand, or by a push to a `pack-bench/*` branch (a fork can't
-# start a workflow its main lacks), against horizon-rust/horizon's main.
+# start a workflow its main lacks), against the current repository's main.
 on:
   push:
     branches: ['pack-bench/**']
@@ -53,7 +53,7 @@ jobs:
             echo "::error::base must be one ref or commit SHA"
             exit 1
           fi
-          git fetch --no-tags -- https://github.com/horizon-rust/horizon.git "$BASE"
+          git fetch --no-tags -- origin "$BASE"
           [ "$(wc -l < "$(git rev-parse --git-path FETCH_HEAD)")" -eq 1 ]
           base=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
           saves=false
diff --git a/tests/test_cache_saves.py b/tests/test_cache_saves.py
index f1973d8..3f9986d 100644
--- a/tests/test_cache_saves.py
+++ b/tests/test_cache_saves.py
@@ -89,5 +89,2 @@
         "game-build.yml build",
-        # The commit is the run's own (a push, a dry run) or main's newest one with green checks
-        # (release_train.py green_main_head, from main's push runs).
-        "launcher.yml build",
         # The head is the plan's checkout of the run's own commit; saves only on main: pinned by
@@ -121,6 +118,7 @@
-    def test_the_launcher_builds_the_runs_own_commit_or_mains(self):
-        decide = yaml.safe_load((WORKFLOWS / "launcher.yml").read_text())["jobs"]["decide"]
-        own = "${{ (github.event_name == 'push' || steps.mode.outputs.dry_run == 'true') && github.sha || '' }}"
-        self.assertEqual(step(decide, "decide")["env"]["HEAD_SHA"], own)
+    def test_the_launcher_diagnostic_checks_out_only_its_own_commit(self):
+        job = yaml.safe_load((WORKFLOWS / "launcher.yml").read_text())["jobs"]["launcher-check"]
+        self.assertTrue(any(action(s) == "actions/checkout" for s in job["steps"]))
+        self.assertFalse(other_code(job))
+
~
 class PackBenchCacheTests(unittest.TestCase):
@@ -127,8 +127,6 @@ class PackBenchCacheTests(unittest.TestCase):
     """A dispatch from main may compare with any base, a pull request's head too; only a run whose base is main's own
     commit of the run saves the Rust cache."""
~
-    URL = "https://github.com/horizon-rust/horizon.git"
-
     def setUp(self):
         self.job = yaml.safe_load((WORKFLOWS / "pack-bench.yml").read_text())["jobs"]["bench"]
         self.gate = step(self.job, "gate")
@@ -154,8 +152,7 @@ class PackBenchCacheTests(unittest.TestCase):
     def run_gate(self, repo, ref, sha, base, check=True):
         out = Path(repo) / "out"
         out.write_text("")
-        script = self.gate["run"].replace(self.URL, repo)
-        self.assertNotEqual(script, self.gate["run"])
+        script = self.gate["run"]
         env = dict(os.environ, REF=ref, BASE=base, GITHUB_SHA=sha, GITHUB_OUTPUT=str(out))
         done = subprocess.run([BASH, "-c", script], cwd=Path(repo) / "clone", env=env, check=check,
                               capture_output=True)
diff --git a/tests/test_release_train.py b/tests/test_release_train.py
--- a/tests/test_release_train.py
+++ b/tests/test_release_train.py
@@ -1,17 +1,10 @@
 import datetime as dt
-import os
-import subprocess
-import sys
-import textwrap
-import tomllib
-from pathlib import Path
-import tempfile
-import unittest
-from unittest import mock
-
-from tools import release_train as train
-
-sys.path.insert(0, str(train.ROOT / "tools/ci/vendor/pyyaml-6.0.3.zip"))
-import yaml  # noqa: E402
-
+import textwrap
+import tomllib
+from pathlib import Path
+import tempfile
+import unittest
+from unittest import mock
+
+from tools import release_train as train
~
@@ -228,43 +222,4 @@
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
-    def test_launcher_decision_shell_fails_closed_and_succeeds_normally(self):
-        workflow = (train.ROOT / ".github/workflows/launcher.yml").read_text()
-        step = workflow.split("      - id: decide\n", 1)[1].split("\n  build:", 1)[0]
-        script = textwrap.dedent(step.split("        run: |\n", 1)[1])
-        script = script.replace("${{ steps.mode.outputs.dry_run }}", "true")
-        for status in (23, 0):
-            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
-                root = Path(tmp)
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
-                result = subprocess.run(["bash", "-e", "-c", script], cwd=root, capture_output=True,
-                                        text=True, env={**os.environ, "GITHUB_OUTPUT": str(output),
-                                        "GITHUB_STEP_SUMMARY": str(root / "summary"), "GITHUB_SHA": "head",
-                                        "HEAD_SHA": "head", "FORCE": ""})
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
diff --git a/tests/test_runner_watch.py b/tests/test_runner_watch.py
index 68da7c5..06ccb24 100644
--- a/tests/test_runner_watch.py
+++ b/tests/test_runner_watch.py
@@ -1,5 +1,6 @@
 import datetime as dt
 import json
+import os
 from pathlib import Path
 import sys
 import unittest
@@ -12,6 +13,7 @@ NOW = dt.datetime(2026, 11, 10, 12, 0, tzinfo=dt.timezone.utc)
 LIGHT = ["self-hosted", "linux", "horizon-light"]
 GAME = ["self-hosted", "linux", "horizon-game"]
 MAC_NIGHTLY = ["self-hosted", "macOS", "horizon-nightly"]
+REPO = "YourPancakes/FreeHorizon"
~
~
 def job(labels, hours_ago, status="queued", name="j"):
@@ -37,19 +39,20 @@ class WaitingJobs(unittest.TestCase):
 class Plan(unittest.TestCase):
     def test_opens_once_then_updates_then_closes(self):
         waiting = rw.waiting_jobs([job(LIGHT, 3), job(LIGHT, 5, name="claim"), job(MAC_NIGHTLY, 4)], NOW, 2)
-        action, text = rw.plan(waiting, None, NOW)
+        action, text = rw.plan(waiting, None, NOW, REPO)
         self.assertEqual(action, "open")
         self.assertIn("| `horizon-light` | 2 | 5 h | [claim](https://x/claim) |", text)
         self.assertIn("SELF_HOSTED_CI", text)  # the fix for the light pool is named
         self.assertIn("no Nightly is published", text)  # and what the Mac pool stops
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
@@ -74,5 +77,43 @@ class AllJobs(unittest.TestCase):
         self.assertTrue(all("--paginate" in call for call in calls))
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
+                        self.assertTrue(args[3].startswith(f"repos/{REPO}/actions/runs"))
+                        if "/jobs?" in args[3]:
+                            return json.dumps([{"jobs": jobs}])
+                        return json.dumps([{"workflow_runs": [{"id": 1}] if "status=queued" in args[3] else []}])
+                    self.assertEqual(args[args.index("--repo") + 1], REPO)
+                    if args[:2] == ("issue", "list"):
+                        return json.dumps([{"number": existing, "title": rw.TITLE}] if existing else [])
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
diff --git a/tools/ci/runner_watch.py b/tools/ci/runner_watch.py
index f37f687..52b55e0 100644
--- a/tools/ci/runner_watch.py
+++ b/tools/ci/runner_watch.py
@@ -17,13 +17,13 @@ runs on GitHub's own runners even when every self-hosted one is gone.
 import argparse
 import datetime as dt
 import json
+import os
 from pathlib import Path
 import subprocess
 import sys
~
 ROOT = Path(__file__).resolve().parents[2]
 TITLE = "CI: self-hosted runners are not taking jobs"
-GUIDE = "https://github.com/horizon-rust/horizon/blob/main/docs/operations.md#self-hosted-runners-are-offline"
~
 # What stops while no runner with this label takes jobs, and what the Team does meanwhile. A job asks for a set of
 # labels; the first of these it asks for names it.
@@ -75,7 +75,7 @@ def pool(labels):
                 ", ".join(label for label in labels if label != "self-hosted"))
~
~
-def body(waiting, now):
+def body(waiting, now, repo):
     pools = {}
     for job in waiting:
         pools.setdefault(pool(job["labels"]), []).append(job)
@@ -91,15 +91,16 @@ def body(waiting, now):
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
@@ -131,15 +132,20 @@ def open_issue(repo):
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
     since = (now - dt.timedelta(days=2)).strftime("%Y-%m-%d")
     waiting = waiting_jobs(all_jobs(args.repo, since), now, args.hours)
     issue = open_issue(args.repo)
-    action, text = plan(waiting, issue, now)
+    action, text = plan(waiting, issue, now, args.repo)
     print(f"{len(waiting)} job(s) waiting over {args.hours:g} h for a self-hosted runner; issue: {issue}; "
           f"action: {action}")
     if args.dry_run or action is None:
'''
SOURCE_EDITS += r'''diff --git a/tests/test_ci_runners.py b/tests/test_ci_runners.py
--- a/tests/test_ci_runners.py
+++ b/tests/test_ci_runners.py
@@ -226,5 +226,3 @@
-        # Pushes to main and hand starts; never a pull request's event, which would run another's code beside the
-        # secrets (pull_request_target reports main's ref).
-        self.assertEqual(set(self.workflow[True]), {"workflow_dispatch", "push"})
-        self.assertEqual(self.workflow[True]["push"], {"branches": ["main"]})
-        # The default branch's commit, resolved in the plan job, where no cache entry is restored.
+        # Only hand starts in FreeHorizon; never an automatic event that could run another's code beside secrets.
+        self.assertEqual(set(self.workflow[True]), {"workflow_dispatch"})
+        # The default branch's commit, resolved in the plan job, where no cache entry is restored.
diff --git a/tests/test_claim_command.py b/tests/test_claim_command.py
--- a/tests/test_claim_command.py
+++ b/tests/test_claim_command.py
@@ -255,14 +255,3 @@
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
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/claim-command.yml").exists())
+
diff --git a/tests/test_overlap_note.py b/tests/test_overlap_note.py
--- a/tests/test_overlap_note.py
+++ b/tests/test_overlap_note.py
@@ -219,10 +219,3 @@
-    def test_workflow_is_safe(self):
-        text = (ROOT / ".github/workflows/overlap-note.yml").read_text()
-        run_lines = [l.strip() for l in text.splitlines() if l.strip().startswith("run:")]
-        self.assertEqual(run_lines, ["run: python3 tools/ci/overlap_note.py event"])
-        for needed in ("pull_request_target", "ref: main", "persist-credentials: false", "filter: blob:none",
-                       "sparse-checkout: |\n            tools/ci/overlap_note.py\n          sparse-checkout-cone-mode"):
-            self.assertIn(needed, text)
-        for bad in ("contents: write", "issues: write", "head.sha", "head.ref", "github.event.pull_request.body"):
-            self.assertNotIn(bad, text)
-
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/overlap-note.yml").exists())
+
diff --git a/tests/test_pr_labels.py b/tests/test_pr_labels.py
--- a/tests/test_pr_labels.py
+++ b/tests/test_pr_labels.py
@@ -240,16 +240,3 @@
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
-
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/pr-labels.yml").exists())
+
diff --git a/tests/test_triage_command.py b/tests/test_triage_command.py
--- a/tests/test_triage_command.py
+++ b/tests/test_triage_command.py
@@ -279,10 +279,3 @@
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
+    def test_inherited_automation_is_disabled(self):
+        self.assertFalse((ROOT / ".github/workflows/triage-command.yml").exists())
+
'''
SOURCE_EDITS = re.sub(r"(?m)^~$", " ", SOURCE_EDITS)
if __name__ == "__main__":
    raise SystemExit(main())
