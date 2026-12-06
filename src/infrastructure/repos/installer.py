"""Native installer for Pulsar repo packages.

Invoked as::

    python3 -m src.infrastructure.repos.installer <base64-json-item>

The catalog item is passed on the command line (base64 of the flat dict) so no
temporary files or shell interpolation are involved. A repo can never supply a
command: every branch below is a fixed, audited action for its package type.

Exit codes: 0 success, 1 failure, 2 usage/parse error.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
# Allow direct execution: python3 .../repos/installer.py <payload>
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.infrastructure.repos.repo_format import RepoError, human_size
from src.infrastructure.repos.repo_manager import RepoManager


def _log(message: str = "") -> None:
    print(message, flush=True)


def _run(command, **kwargs) -> bool:
    _log("  $ " + " ".join(command))
    try:
        return subprocess.run(command, **kwargs).returncode == 0
    except FileNotFoundError:
        _log(f"  ! {command[0]} is not installed")
        return False


def _pkexec() -> list:
    if shutil.which("pkexec"):
        return ["pkexec"]
    if os.geteuid() == 0:
        return []
    _log("  ! pkexec is not available and we are not root")
    return []


def _download(item: dict, asset: dict = None) -> str:
    asset = asset or {}
    url = str(asset.get("url") or item.get("download_url") or "")
    if not url:
        raise RepoError("this package has no downloadable asset")
    size = int(asset.get("size") or item.get("size") or 0)
    _log(f"  ↓ {item.get('name', item.get('id'))} {item.get('version', '')}"
         + (f" ({human_size(size)})" if size else ""))
    manager = RepoManager()
    payload = dict(item)
    payload["download_url"] = url
    asset_sha = str(asset.get("sha256") or "")
    if not asset_sha and url == str(item.get("download_url") or ""):
        asset_sha = str(item.get("sha256") or "")
    payload["sha256"] = asset_sha
    path = manager.download_asset(payload, verify=bool(asset_sha))
    if asset_sha:
        _log(f"  ✓ sha256 verified: {path}")
    return path


def _pick_asset(item: dict, fmt: str) -> dict:
    for asset in item.get("assets") or []:
        if str(asset.get("format") or "") == fmt:
            return asset
    formats = item.get("formats") or {}
    if formats.get(fmt):
        fmt_url = formats[fmt]
        for asset in item.get("assets") or []:
            if str(asset.get("url") or "") == fmt_url:
                return asset
        return {"url": fmt_url, "format": fmt}
    return {}


def _install_flatpak(item: dict) -> int:
    metadata = item.get("metadata") or {}
    # Prefer a native package for this distro (the old store behaviour).
    if shutil.which("pacman"):
        asset = _pick_asset(item, "arch")
        if asset:
            return _install_arch(_download(item, asset))
    if shutil.which("dpkg"):
        asset = _pick_asset(item, "deb")
        if asset:
            return _install_deb(_download(item, asset))

    ref = str(metadata.get("ref") or "")
    ref_url = str(metadata.get("flatpakref_url") or "")
    target = ref_url or ref or str(item.get("id") or "")
    if not target:
        _log("  ! no flatpak ref")
        return 1
    if _run(["flatpak", "install", "-y", target]):
        return 0
    if ref_url and ref:
        return 0 if _run(["flatpak", "install", "-y", ref]) else 1
    return 1


def _install_deb(path: str) -> int:
    pk = _pkexec()
    if not pk:
        return 1
    if _run(pk + ["dpkg", "-i", path]):
        return 0
    _log("  · fixing dependencies")
    return 0 if _run(pk + ["apt-get", "install", "-f", "-y"]) else 1


def _install_rpm(path: str) -> int:
    pk = _pkexec()
    return 0 if pk and _run(pk + ["rpm", "-i", path]) else 1


def _install_arch(path: str) -> int:
    pk = _pkexec()
    if not pk:
        return 1
    if _run(pk + ["pacman", "-U", "--noconfirm", path]):
        return 0
    return 0 if _run(pk + ["pacman", "-U", "--nodeps", "--noconfirm", path]) else 1


def _install_appimage(item: dict, path: str) -> int:
    name = str(item.get("id") or os.path.basename(path))
    name = "".join(ch for ch in name if ch.isalnum() or ch in "._-") or "app"
    pk = _pkexec()
    if not pk:
        return 1
    target = f"/usr/bin/{name}.AppImage"
    if _run(pk + ["install", "-m", "755", path, target]):
        _log(f"  ✓ installed to {target}")
        return 0
    return 1


def _safe_extract(archive: str, destination: str) -> None:
    os.makedirs(destination, exist_ok=True)
    lower = archive.lower()
    if lower.endswith(".zip"):
        import zipfile

        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                resolved = os.path.realpath(os.path.join(destination, member.filename))
                if not resolved.startswith(os.path.realpath(destination) + os.sep):
                    raise RepoError(f"unsafe path in archive: {member.filename}")
            bundle.extractall(destination)
        return
    import tarfile

    with tarfile.open(archive) as bundle:
        try:
            bundle.extractall(destination, filter="data")
        except TypeError:
            bundle.extractall(destination)


def _install_archive(item: dict, path: str) -> int:
    destination = os.path.expanduser(f"~/.local/share/{item.get('id', 'package')}")
    _safe_extract(path, destination)
    _log(f"  ✓ extracted to {destination}")
    return 0


def _install_gnome_extension(item: dict, path: str) -> int:
    metadata = item.get("metadata") or {}
    uuid = str(metadata.get("uuid") or item.get("id") or "")
    if path:
        if not _run(["gnome-extensions", "install", "--force", path]):
            return 1
    elif uuid:
        if not _run([
            "gdbus", "call", "--session", "--dest", "org.gnome.Shell.Extensions",
            "--object-path", "/org/gnome/Shell/Extensions",
            "--method", "org.gnome.Shell.Extensions.InstallRemoteExtension", uuid,
        ]):
            return 1
    else:
        _log("  ! no extension zip and no uuid")
        return 1
    if uuid:
        schemas_dir = os.path.expanduser(f"~/.local/share/gnome-shell/extensions/{uuid}/schemas")
        if os.path.isdir(schemas_dir) and shutil.which("glib-compile-schemas"):
            _run(["glib-compile-schemas", schemas_dir])
        _run([
            "gdbus", "call", "--session", "--dest", "org.gnome.Shell.Extensions",
            "--object-path", "/org/gnome/Shell/Extensions",
            "--method", "org.gnome.Shell.Extensions.ReloadExtension", uuid,
        ])
        _run(["gnome-extensions", "enable", uuid])
        _run([
            "gdbus", "call", "--session", "--dest", "org.gnome.Shell.Extensions",
            "--object-path", "/org/gnome/Shell/Extensions",
            "--method", "org.gnome.Shell.Extensions.EnableExtension", uuid,
        ])
        if shutil.which("gsettings"):
            try:
                cur = subprocess.check_output(
                    ["gsettings", "get", "org.gnome.shell", "enabled-extensions"],
                    text=True,
                ).strip()
                if uuid not in cur:
                    import ast
                    lst = [] if cur in ("@as []", "[]", "") else ast.literal_eval(cur)
                    if uuid not in lst:
                        lst.append(uuid)
                        _run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", str(lst)])
            except Exception:
                pass
    _log("  ✓ extension installed and enabled")
    return 0


def _install_sayri(item: dict, path: str, kind: str) -> int:
    package_id = str(item.get("id") or "package")
    metadata = item.get("metadata") or {}
    base = "skills" if kind == "sayri-skill" else "plugins"
    destination = os.path.expanduser(f"~/.config/sayri/{base}/{package_id}")

    if path:
        _safe_extract(path, destination)
        _log(f"  ✓ extracted to {destination}")
        return 0

    raw = str(metadata.get("raw_content") or item.get("skill_md") or "")
    if raw:
        os.makedirs(destination, exist_ok=True)
        with open(os.path.join(destination, "SKILL.md"), "w", encoding="utf-8") as handle:
            handle.write(raw)
        _log(f"  ✓ wrote {destination}/SKILL.md")
        return 0

    os.makedirs(destination, exist_ok=True)
    _log(f"  ✓ created {destination}")
    return 0


def install_item(item: dict) -> int:
    package_type = str(item.get("repo_type") or item.get("type") or "")
    asset_format = str(item.get("asset_format") or "")
    path = ""

    if package_type == "flatpak":
        return _install_flatpak(item)

    if package_type in ("sayri-skill", "sayri-plugin"):
        # These can be content-only, so only download when an asset exists.
        if item.get("download_url"):
            path = _download(item)
        return _install_sayri(item, path, package_type)

    path = _download(item)

    if package_type == "deb" or asset_format == "deb":
        return _install_deb(path)
    if package_type == "rpm" or asset_format == "rpm":
        return _install_rpm(path)
    if package_type == "arch" or asset_format == "arch":
        return _install_arch(path)
    if package_type == "appimage" or asset_format == "appimage":
        return _install_appimage(item, path)
    if package_type == "gnome-extension":
        return _install_gnome_extension(item, path)
    if package_type == "archive" or asset_format in ("zip", "tar.gz", "tar.xz", "tar.zst"):
        return _install_archive(item, path)

    _log(f"  ! unsupported package type: {package_type or asset_format or '?'}")
    return 1


def main(argv: list) -> int:
    if len(argv) < 2:
        print("usage: installer <base64-json-item>", file=sys.stderr)
        return 2
    try:
        payload = base64.b64decode(argv[1].encode("ascii"))
        item = json.loads(payload.decode("utf-8"))
    except Exception as error:
        print(f"invalid package payload: {error}", file=sys.stderr)
        return 2

    print(f"  {item.get('name', item.get('id'))} {item.get('version', '')}"
          f"  ·  {item.get('repo_name', item.get('repo', 'repo'))}", flush=True)
    try:
        return install_item(item)
    except RepoError as error:
        print(f"  ! {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(f"  ! install failed: {error}", file=sys.stderr)
        return 1


def encode_item(item: dict) -> str:
    raw = json.dumps(item, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def installer_command(item: dict) -> list:
    return [sys.executable, os.path.abspath(__file__), encode_item(item)]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
