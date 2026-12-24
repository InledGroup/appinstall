"""Bridge operations that change or inspect the system: installed apps, install/uninstall, updates,
cleanup, antivirus. Long operations stream `progress` / `log` events and honour cancellation."""
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time

from gi.repository import GLib

from src.bridge.server import ASYNC, op
from src.bridge.ops_catalog import auto_update_enabled, services
from src.application import prompt_engine
from src.utils.constants import CURRENT_VERSION
from src.utils.system import HAS_BREW, BREW_PATH


def _finish_cb(ctx, ok_data=None):
    """on_complete(message, is_error, stderr) used by InstallService → request result."""
    def cb(message, is_error=False, stderr_output=""):
        if is_error:
            blocked = getattr(services()["install"], "blocked_prompt", None)
            ctx.done(False, {"stderr": str(stderr_output or ""), "blocked": blocked or "",
                             "can_terminal": prompt_engine.get_last_failure() is not None},
                     error=str(message))
        else:
            ctx.done(True, {"cancelled": ctx.token.was_terminated(), **(ok_data or {})})
    return cb


# ---------------------------------------------------------------- installed applications

DESKTOP_DIRS = ["/usr/share/applications", os.path.expanduser("~/.local/share/applications")]
_NAME = re.compile(r"^Name=(.*)$", re.MULTILINE)
_EXEC = re.compile(r"^Exec=(.*)$", re.MULTILINE)
_ICON = re.compile(r"^Icon=(.*)$", re.MULTILINE)


def _desktop_apps():
    out = []
    for desktop_dir in DESKTOP_DIRS:
        if not os.path.isdir(desktop_dir):
            continue
        for filename in os.listdir(desktop_dir):
            if not filename.endswith(".desktop"):
                continue
            try:
                with open(os.path.join(desktop_dir, filename), "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except OSError:
                continue
            app_id = filename[:-len(".desktop")]
            m = _NAME.search(content)
            display = m.group(1).strip() if m else app_id
            exec_val = (_EXEC.search(content).group(1).strip() if _EXEC.search(content) else "")
            icon = (_ICON.search(content).group(1).strip() if _ICON.search(content) else "")
            is_pwa = "X-AppInstall=PWA" in content or "--app=" in exec_val or "--application-mode=" in exec_val
            is_appimage = ("X-AppInstall=AppImage" in content or "appimage.png" in icon or
                           (f"/usr/bin/{app_id}" in exec_val and f"/usr/share/pixmaps/{app_id}" in icon))
            if is_pwa:
                out.append({"name": display, "id": app_id, "kind": "pwa", "icon": icon})
            elif is_appimage:
                out.append({"name": display, "id": app_id, "kind": "appimage", "icon": icon})
    return sorted(out, key=lambda a: a["name"].lower())


@op("installed.list")
def op_installed_list(ctx, args):
    """Streams batches of {name,id,kind,icon}; result is the total count."""
    sv = services()
    total = 0

    def push(batch):
        nonlocal total
        if batch:
            total += len(batch)
            ctx.item({"apps": batch})

    push(_desktop_apps())

    try:
        fp = sv["search"].flatpak_adapter
        if fp.is_available() and not ctx.token.is_cancelled():
            push(sorted(({"name": a, "id": a, "kind": "flatpak", "icon": ""} for a in fp.list_installed()),
                        key=lambda a: a["name"].lower()))
    except Exception:  # noqa: BLE001
        pass
    try:
        sn = sv["search"].snap_adapter
        if sn.is_available() and not ctx.token.is_cancelled():
            push(sorted(({"name": a, "id": a, "kind": "snap", "icon": ""} for a in sn.list_installed()),
                        key=lambda a: a["name"].lower()))
    except Exception:  # noqa: BLE001
        pass
    if HAS_BREW and not ctx.token.is_cancelled():
        try:
            names = []
            for kind in ("--formula", "--cask"):
                out = subprocess.check_output([BREW_PATH, "list", kind], timeout=10, stderr=subprocess.DEVNULL).decode()
                names += [l.strip() for l in out.splitlines() if l.strip()]
            push([{"name": n, "id": n, "kind": "brew", "icon": ""} for n in sorted(names)])
        except Exception:  # noqa: BLE001
            pass
    if not ctx.token.is_cancelled():
        foreign = set()
        is_pacman = shutil.which("pacman") is not None
        if is_pacman:
            try:
                foreign = set(sv["search"].aur_adapter.list_installed())
            except Exception:  # noqa: BLE001
                pass
        packages = sorted(sv["pm"].list_installed())
        for i in range(0, len(packages), 200):
            if ctx.token.is_cancelled():
                break
            push([{"name": p, "id": p, "kind": "aur" if (is_pacman and p in foreign) else "system", "icon": ""}
                  for p in packages[i:i + 200]])
    return {"total": total}


@op("uninstall")
def op_uninstall(ctx, args):
    sv = services()
    kind = args.get("kind") or "system"
    name = args.get("name") or ""
    if kind in ("gnome-ext", "gnome-extension", "pulsar"):
        # Same commands as the GTK details page: these go through the install service.
        if kind == "pulsar":
            cmd = sv["info"].pulsar_adapter.uninstall(name)
            tag = f"uninstall:pulsar:{name}"
        else:
            user_dir = os.path.expanduser(f"~/.local/share/gnome-shell/extensions/{name}")
            cmd = ["sh", "-c",
                   f"(gdbus call --session --dest org.gnome.Shell.Extensions --object-path /org/gnome/Shell/Extensions "
                   f"--method org.gnome.Shell.Extensions.UninstallExtension '{name}' || true) && "
                   f"(gnome-extensions uninstall '{name}' || true) && rm -rf '{user_dir}'"]
            tag = f"uninstall:gnome-ext:{name}"
        ctx.wants_questions = True
        sv["install"].run_installation(cmd, tag, lambda *a: None, _finish_cb(ctx), on_log=ctx.log, cancel_token=ctx.token)
        return ASYNC
    cmd = sv["uninstall"].get_uninstall_command(
        name, kind == "appimage", kind == "brew", kind == "pwa", BREW_PATH,
        is_flatpak=kind == "flatpak", is_snap=kind == "snap", is_aur=kind == "aur")
    ctx.wants_questions = True

    def on_complete(success, error):
        if ctx.token.was_terminated():
            ctx.done(True, {"cancelled": True})
        elif success:
            ctx.done(True, {})
        else:
            ctx.done(False, {"stderr": str(error or "")}, error=str(error or "uninstall failed"))

    sv["uninstall"].run_uninstall(cmd, on_progress=lambda *a: None, on_complete=on_complete,
                                  on_log=ctx.log, cancel_token=ctx.token)
    return ASYNC


# ---------------------------------------------------------------- install

@op("install")
def op_install(ctx, args):
    sv = services()
    identifier = args.get("identifier") or ""
    cmd = sv["install"].get_install_command(identifier)
    if not cmd:
        raise RuntimeError("unsupported_format")
    ctx.wants_questions = True
    sv["install"].run_installation(cmd, identifier, lambda *a: None, _finish_cb(ctx), on_log=ctx.log,
                                   cancel_token=ctx.token)
    return ASYNC


@op("install.appimage")
def op_install_appimage(ctx, args):
    sv = services()
    cmd = sv["install"].get_appimage_install_command(args["path"], args["name"], args.get("icon") or "")
    ctx.wants_questions = True
    sv["install"].run_installation(cmd, args["path"], lambda *a: None, _finish_cb(ctx), on_log=ctx.log,
                                   cancel_token=ctx.token)
    return ASYNC


@op("install.pwa")
def op_install_pwa(ctx, args):
    sv = services()
    cmd = sv["install"].get_pwa_install_command(args["name"], args["url"], args.get("icon") or "")
    ctx.wants_questions = True
    sv["install"].run_installation(cmd, "", lambda *a: None, _finish_cb(ctx), on_log=ctx.log, cancel_token=ctx.token)
    return ASYNC


@op("install.plugin")
def op_install_plugin(ctx, args):
    """(Re)install a Flatpak addon from the details page."""
    sv = services()
    app_id = args.get("id") or ""
    cmd = sv["install"].flatpak_adapter.install_addon(app_id)
    ctx.wants_questions = True
    sv["install"].run_plugin_installation(cmd, args.get("name") or app_id, lambda *a: None, _finish_cb(ctx),
                                          on_log=ctx.log, cancel_token=ctx.token)
    return ASYNC


@op("fix_deps")
def op_fix_deps(ctx, args):
    sv = services()
    ctx.wants_questions = True
    sv["install"].run_fix_deps(sv["pm"].fix_broken(), lambda *a: None, _finish_cb(ctx), on_log=ctx.log,
                               cancel_token=ctx.token)
    return ASYNC


def _upgrade_command(pm):
    cmd = pm.upgrade_system()
    if shutil.which("flatpak"):
        if cmd and len(cmd) >= 2 and cmd[0] == "pkexec":
            return ["pkexec", "sh", "-c", f"{shlex.join(cmd[1:])} && (flatpak update -y || true)"]
        if cmd:
            return ["sh", "-c", f"{shlex.join(cmd)} && (flatpak update -y || true)"]
    return cmd


@op("upgrade_system")
def op_upgrade_system(ctx, args):
    sv = services()
    ctx.wants_questions = True
    sv["install"].run_installation(_upgrade_command(sv["pm"]), "system_upgrade", lambda *a: None, _finish_cb(ctx),
                                   on_log=ctx.log, cancel_token=ctx.token)
    return ASYNC


@op("open_terminal")
def op_open_terminal(ctx, args):
    """Re-opens the last failed command in a terminal (same helper as the GTK window)."""
    from src.utils.terminal import open_last_failure_in_terminal
    return {"opened": bool(open_last_failure_in_terminal())}


# ---------------------------------------------------------------- updates

@op("updates.check")
def op_updates_check(ctx, args):
    import urllib.parse
    import urllib.request
    sv = services()
    ctx.progress(0.02)
    ctx.status("cache")
    try:
        upd = sv["pm"].update_cache()
        if upd:
            subprocess.run(upd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
    except Exception:  # noqa: BLE001
        pass
    ctx.progress(0.25)
    latest = sv["update"].get_latest_version()
    def _vkey(v):
        return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", str(v))]
    app_update = bool(latest and _vkey(latest) > _vkey(CURRENT_VERSION))
    pkgs = []
    try:
        if shutil.which("pacman"):
            try:
                out = subprocess.check_output(["pacman", "-Qu"], stderr=subprocess.DEVNULL, timeout=10).decode()
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 2:
                        pkgs.append({"name": parts[0], "from": parts[1], "to": parts[-1]})
            except subprocess.CalledProcessError:
                pass
        elif shutil.which("apt"):
            out = subprocess.check_output(["apt", "list", "--upgradable"], stderr=subprocess.DEVNULL, timeout=10).decode()
            pkgs = [{"name": l.split("/")[0]} for l in out.splitlines()
                    if l.strip() and "upgradable" in l and not l.startswith("Listing")]
        elif shutil.which("dnf"):
            res = subprocess.run(["dnf", "check-update", "-q"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
            if res.returncode in (0, 100):
                for line in res.stdout.decode().splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[0] != "Obtaining":
                        pkgs.append({"name": parts[0]})
    except Exception:  # noqa: BLE001
        pass
    ctx.progress(0.5)
    flatpaks = []
    if shutil.which("flatpak"):
        try:
            res = subprocess.run(["flatpak", "remote-ls", "--updates"], capture_output=True, text=True, timeout=10)
            if res.returncode == 0:
                flatpaks = [l.split()[0] for l in res.stdout.splitlines() if l.split()]
        except Exception:  # noqa: BLE001
            pass
    ctx.progress(0.65)
    pulsar = []
    try:
        from src.infrastructure.adapters.pulsar_store_adapter import _load_installed_db
        installed_db = _load_installed_db()
        if installed_db:
            adapter = sv["info"].pulsar_adapter
            catalog = adapter._get_catalog()
            for pkg_id, meta in installed_db.items():
                cat = adapter._find_pkg(catalog, pkg_id)
                if cat and cat.get("version"):
                    cur, new = str(meta.get("version", "")), str(cat.get("version", ""))
                    if cur and new and cur != new:
                        pulsar.append({"id": pkg_id, "name": cat.get("name", pkg_id), "from": cur, "to": new})
    except Exception:  # noqa: BLE001
        pass
    ctx.progress(0.8)
    exts = []
    try:
        base = os.path.expanduser("~/.local/share/gnome-shell/extensions")
        for entry in (os.listdir(base) if os.path.isdir(base) else []):
            meta_p = os.path.join(base, entry, "metadata.json")
            if not os.path.isfile(meta_p) or ctx.token.is_cancelled():
                continue
            try:
                with open(meta_p, encoding="utf-8", errors="ignore") as mf:
                    meta = json.load(mf)
                uuid, name, local_ver = meta.get("uuid", entry), meta.get("name", entry), str(meta.get("version", ""))
                url = f"https://extensions.gnome.org/extension-query/?search={urllib.parse.quote(uuid)}"
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AppInstall/1.0"}), timeout=4) as r:
                    data = json.loads(r.read().decode())
                for e in data.get("extensions", []):
                    if e.get("uuid") != uuid or not e.get("pk"):
                        continue
                    info_url = f"https://extensions.gnome.org/extension-info/?pk={e['pk']}"
                    with urllib.request.urlopen(urllib.request.Request(info_url, headers={"User-Agent": "AppInstall/1.0"}), timeout=4) as r2:
                        shell_map = json.loads(r2.read().decode()).get("shell_version_map", {})
                    if shell_map:
                        last = list(shell_map.values())[-1]
                        new_ver = str(last.get("version", "")) if isinstance(last, dict) else ""
                        if new_ver and local_ver and new_ver != local_ver:
                            exts.append({"uuid": uuid, "name": name, "from": local_ver, "to": new_ver})
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    ctx.progress(1.0)
    return {"app": {"latest": latest, "current": CURRENT_VERSION} if app_update else None,
            "system": pkgs, "flatpak": flatpaks, "pulsar": pulsar, "extensions": exts}


_auto_thread = None


@op("auto_update.set")
def op_auto_update_set(ctx, args):
    global _auto_thread
    state = bool(args.get("enabled"))
    path = os.path.expanduser("~/.config/appinstall/config.json")
    data = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    data["auto_update"] = state
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    if state and not (_auto_thread and _auto_thread.is_alive()):
        def _loop():
            try:
                from src.application.daemon_service import DaemonService
                DaemonService().run_loop(first_delay_seconds=10)
            except Exception:  # noqa: BLE001
                pass
        _auto_thread = threading.Thread(target=_loop, daemon=True)
        _auto_thread.start()
    return {"enabled": state}


# ---------------------------------------------------------------- cleanup

@op("cleanup.run")
def op_cleanup(ctx, args):
    """args: dirs[], orphans, cache, dry (analyse only)."""
    from src.application.cleanup_service import CleanupService
    svc = CleanupService(services()["pm"])
    dirs, orphans, cache = args.get("dirs") or [], bool(args.get("orphans")), bool(args.get("cache"))

    def on_complete(success, size, error):
        if success:
            ctx.done(True, {"size": int(size or 0)})
        else:
            ctx.done(False, error=error or "cleanup failed")

    fn = svc.run_analysis if args.get("dry") else svc.run_cleanup
    fn(dirs, orphans, cache, ctx.progress, on_complete)
    return ASYNC


# ---------------------------------------------------------------- antivirus

@op("antivirus.status")
def op_av_status(ctx, args):
    from src.application.antivirus_service import AntivirusService
    AntivirusService(services()["pm"]).check_clamav_status(
        lambda ok, version: ctx.done(True, {"installed": bool(ok), "version": version or ""}))
    return ASYNC


@op("antivirus.install")
def op_av_install(ctx, args):
    from src.application.antivirus_service import AntivirusService
    ctx.wants_questions = True

    def on_complete(ok, error):
        if ctx.token.was_terminated():
            ctx.done(True, {"cancelled": True})
        elif ok:
            ctx.done(True, {})
        else:
            ctx.done(False, error=error or "install failed")

    AntivirusService(services()["pm"]).install_clamav(lambda *a: ctx.progress(0.5), ctx.status, on_complete,
                                                      cancel_token=ctx.token)
    return ASYNC


@op("antivirus.update")
def op_av_update(ctx, args):
    from src.application.antivirus_service import AntivirusService
    def on_complete(ok, err=None):
        if ctx.token.was_terminated():
            ctx.done(True, {"cancelled": True})
        elif ok:
            ctx.done(True, {})
        else:
            ctx.done(False, {"stderr": err or ""}, error=err or "update failed")

    def on_log(line):
        ctx.log(line)
        m = re.search(r"(\d{1,3}(?:\.\d+)?)%", line)
        if m:
            ctx.progress(min(float(m.group(1)), 100.0) / 100.0)

    AntivirusService(services()["pm"]).update_definitions(
        lambda *a: None, on_complete, cancel_token=ctx.token, on_log=on_log)
    return ASYNC


@op("antivirus.scan")
def op_av_scan(ctx, args):
    from src.application.antivirus_service import AntivirusService
    paths = args.get("paths") or []
    infected = []
    tick = {"n": 0}

    def on_progress(*a):
        tick["n"] += 1
        ctx.progress(min(0.95, tick["n"] * 0.01))

    def on_result(text):
        for line in str(text).splitlines():
            ctx.log(line)
            if "FOUND" in line and ": " in line:
                infected.append(line.rsplit(":", 1)[0].replace("🦠 INFECTADO:", "").strip())

    def on_complete(ok, infected_count, scanned, stderr):
        if ok:
            ctx.done(True, {"infected": infected, "count": infected_count, "scanned": scanned})
        elif stderr == "cancelled" or ctx.token.was_terminated():
            ctx.done(False, error="cancelled")
        else:
            ctx.done(False, error=stderr or "scan failed")

    AntivirusService(services()["pm"]).run_scan(paths, bool(args.get("deep")), on_progress, on_result, on_complete,
                                                  cancel_token=ctx.token)
    return ASYNC


@op("antivirus.threats")
def op_av_threats(ctx, args):
    """Quarantine (move to ~/.local/share/appinstall/quarantine) or delete the files found."""
    action = args.get("action")
    done, failed = [], []
    qdir = os.path.expanduser("~/.local/share/appinstall/quarantine")
    for path in args.get("files") or []:
        try:
            if action == "delete":
                os.remove(path)
            else:
                os.makedirs(qdir, exist_ok=True)
                dest = os.path.join(qdir, f"{int(time.time())}_{os.path.basename(path)}")
                shutil.move(path, dest)
                os.chmod(dest, 0o000)
            done.append(path)
        except OSError as exc:
            failed.append({"path": path, "error": str(exc)})
    return {"done": done, "failed": failed}


# ---------------------------------------------------------------- local packages

_LOCAL_SUFFIXES = (".deb", ".rpm", ".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz", ".pkg.tar", ".pacman",
                   ".appimage", ".flatpakref", ".flatpak", ".snap")


def local_package_kind(path):
    """Kind of a downloadable package file, or '' when it is not one AppInstall installs."""
    low = path.lower()
    if low.endswith(".deb"):
        return "deb"
    if low.endswith(".rpm"):
        return "rpm"
    if low.endswith((".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz", ".pkg.tar", ".pacman")):
        return "pacman"
    if low.endswith(".appimage"):
        return "appimage"
    if low.endswith((".flatpakref", ".flatpak")):
        return "flatpak"
    if low.endswith(".snap"):
        return "snap"
    return ""


def _download_dirs():
    dirs = []
    try:
        out = subprocess.check_output(["xdg-user-dir", "DOWNLOAD"], timeout=3, stderr=subprocess.DEVNULL).decode().strip()
        if out:
            dirs.append(out)
    except Exception:  # noqa: BLE001
        pass
    home = os.path.expanduser("~")
    for name in ("Downloads", "Descargas", "Téléchargements", "Scaricati", "Transfers"):
        dirs.append(os.path.join(home, name))
    seen, res = set(), []
    for d in dirs:
        real = os.path.realpath(d)
        if real not in seen and os.path.isdir(real) and real != home:
            seen.add(real)
            res.append(real)
    return res


@op("local.scan")
def op_local_scan(ctx, args):
    """Package files found in the downloads folder (two levels deep), newest first."""
    extra = [d for d in (args.get("dirs") or []) if isinstance(d, str) and os.path.isdir(d)]
    found = []
    for base in _download_dirs() + extra:
        for root, dirs, files in os.walk(base):
            depth = root[len(base):].count(os.sep)
            if depth >= 2:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in files:
                kind = local_package_kind(fn)
                if not kind:
                    continue
                full = os.path.join(root, fn)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                found.append({"name": fn, "path": full, "kind": kind, "size": st.st_size, "mtime": int(st.st_mtime)})
    found.sort(key=lambda f: f["mtime"], reverse=True)
    return {"files": found[:200], "dirs": _download_dirs()}


@op("local.detect")
def op_local_detect(ctx, args):
    path = args.get("path") or ""
    return {"kind": local_package_kind(path), "exists": os.path.exists(path)}
