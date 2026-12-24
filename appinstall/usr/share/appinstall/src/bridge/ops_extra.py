"""Bridge operations for the Pulsar repos (3pp store) and the GNOME Shell extension manager."""
import ast
import json
import os
import re
import shutil
import subprocess
import urllib.parse
import urllib.request

from src.bridge.server import op
from src.bridge.ops_catalog import services
from src.utils import system as sysutil

# ---------------------------------------------------------------- Pulsar repos


def _adapter():
    return services()["info"].pulsar_adapter


@op("repos.catalog")
def op_repos_catalog(ctx, args):
    """The merged catalogue of every enabled repo, with install state per package."""
    ad = _adapter()
    pkgs = ad._fetch_catalog(force=bool(args.get("force"))) or []
    out = []
    for p in pkgs:
        pid = str(p.get("id", ""))
        out.append({
            "id": pid, "name": p.get("name", pid), "summary": p.get("summary") or p.get("description") or "",
            "type": str(p.get("type", "") or ""), "author": p.get("author") or "3pp",
            "version": p.get("version", ""), "icon": p.get("icon_url", ""),
            "installed": bool(ad.is_package_installed(pid)), "identifier": f"pulsar:{pid}",
        })
    return out


@op("repos.sources")
def op_repos_sources(ctx, args):
    return _adapter().list_sources()


@op("repos.add")
def op_repos_add(ctx, args):
    return _adapter().add_source((args.get("url") or "").strip(), args.get("name") or "")


@op("repos.remove")
def op_repos_remove(ctx, args):
    return {"removed": bool(_adapter().remove_source(args.get("id") or ""))}


@op("repos.enable")
def op_repos_enable(ctx, args):
    return {"changed": bool(_adapter().set_source_enabled(args.get("id") or "", bool(args.get("enabled"))))}


@op("repos.refresh")
def op_repos_refresh(ctx, args):
    return _adapter().refresh_sources(force=True)


# ---------------------------------------------------------------- GNOME extensions

GDBUS = ["gdbus", "call", "--session", "--dest", "org.gnome.Shell.Extensions",
         "--object-path", "/org/gnome/Shell/Extensions"]
EXT_DIRS = [(os.path.expanduser("~/.local/share/gnome-shell/extensions"), "user"),
            ("/usr/share/gnome-shell/extensions", "system"),
            ("/usr/local/share/gnome-shell/extensions", "system")]


def _gdbus(method, *params):
    return subprocess.run(GDBUS + ["--method", f"org.gnome.Shell.Extensions.{method}", *params], capture_output=True)


def _runtime():
    try:
        res = subprocess.run(GDBUS + ["--method", "org.gnome.Shell.Extensions.ListExtensions"],
                             capture_output=True, text=True, timeout=3)
        if res.returncode != 0:
            return {}
        out = {}
        pat = re.compile(r"'([^']+@[^']+)':\s*\{(.*?)\}(?=,\s*'|\)$)", re.DOTALL)
        for m in pat.finditer(res.stdout.strip()):
            block = m.group(2)
            sm = re.search(r"'state':\s*<(\d+)", block)
            em = re.search(r"'error':\s*<'([^']*)'>", block)
            out[m.group(1)] = {"state_num": int(sm.group(1)) if sm else None, "error": em.group(1) if em else ""}
        return out
    except Exception:  # noqa: BLE001
        return {}


def _enabled_list():
    res = subprocess.run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"], capture_output=True, text=True)
    if res.returncode != 0:
        return None
    try:
        arr = ast.literal_eval(res.stdout.strip())
        return arr if isinstance(arr, list) else None
    except Exception:  # noqa: BLE001
        return None


def _enabled_write(arr):
    subprocess.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", str(arr)], capture_output=True)


def _compile_schemas(uuid):
    for base, _t in EXT_DIRS[:2]:
        s_dir = os.path.join(base, uuid, "schemas")
        if os.path.isdir(s_dir):
            subprocess.run(["glib-compile-schemas", s_dir], capture_output=True)


@op("ext.list")
def op_ext_list(ctx, args):
    runtime = _runtime()
    enabled = set()
    if shutil.which("gnome-extensions"):
        try:
            res = subprocess.run(["gnome-extensions", "list", "--enabled"], capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                enabled = {l.strip() for l in res.stdout.splitlines() if l.strip()}
        except Exception:  # noqa: BLE001
            pass
    exts = {}
    for base, kind in EXT_DIRS:
        if not os.path.isdir(base):
            continue
        for entry in os.listdir(base):
            ext_dir = os.path.join(base, entry)
            meta_path = os.path.join(ext_dir, "metadata.json")
            if not os.path.isfile(meta_path):
                continue
            try:
                with open(meta_path, encoding="utf-8", errors="ignore") as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                continue
            uuid = meta.get("uuid", entry)
            if uuid in exts:
                continue
            rt = runtime.get(uuid, {})
            if rt.get("state_num") == 3 or rt.get("error"):
                state = "ERROR"
            elif uuid in enabled or rt.get("state_num") == 1:
                state = "ENABLED"
            else:
                state = "DISABLED"
            exts[uuid] = {
                "uuid": uuid, "name": meta.get("name", uuid), "description": meta.get("description", ""),
                "state": state, "error": rt.get("error", ""), "version": str(meta.get("version", "")),
                "type": kind, "has_prefs": os.path.exists(os.path.join(ext_dir, "prefs.js")) or
                os.path.exists(os.path.join(ext_dir, "prefs.ui")),
                "shell": meta.get("shell-version", []),
            }
    return sorted(exts.values(), key=lambda e: e["name"].lower())


@op("ext.enable")
def op_ext_enable(ctx, args):
    uuid, enabled = args.get("uuid") or "", bool(args.get("enabled"))
    if enabled:
        _compile_schemas(uuid)
        _gdbus("ReloadExtension", uuid)
        subprocess.run(["gnome-extensions", "enable", uuid], capture_output=True)
        _gdbus("EnableExtension", uuid)
        arr = _enabled_list()
        if arr is not None and uuid not in arr:
            _enabled_write(arr + [uuid])
    else:
        subprocess.run(["gnome-extensions", "disable", uuid], capture_output=True)
        _gdbus("DisableExtension", uuid)
        arr = _enabled_list()
        if arr is not None and uuid in arr:
            _enabled_write([x for x in arr if x != uuid])
    return {"uuid": uuid, "enabled": enabled}


@op("ext.uninstall")
def op_ext_uninstall(ctx, args):
    uuid = args.get("uuid") or ""
    user_dir = os.path.join(EXT_DIRS[0][0], uuid)
    _gdbus("DisableExtension", uuid)
    subprocess.run(["gnome-extensions", "disable", uuid], capture_output=True)
    _gdbus("UninstallExtension", uuid)
    subprocess.run(["gnome-extensions", "uninstall", uuid], capture_output=True)
    if os.path.isdir(user_dir):
        shutil.rmtree(user_dir, ignore_errors=True)
    arr = _enabled_list()
    if arr is not None and uuid in arr:
        _enabled_write([x for x in arr if x != uuid])
    return {"uuid": uuid}


@op("ext.prefs")
def op_ext_prefs(ctx, args):
    uuid = args.get("uuid") or ""
    _compile_schemas(uuid)
    res = subprocess.run(["gnome-extensions", "prefs", uuid], capture_output=True)
    if res.returncode != 0:
        _gdbus("LaunchExtensionPrefs", uuid)
    return {}


@op("ext.info")
def op_ext_info(ctx, args):
    res = subprocess.run(["gnome-extensions", "info", args.get("uuid") or ""], capture_output=True, text=True, timeout=5)
    return {"text": (res.stdout if res.returncode == 0 else res.stderr).strip()}


@op("ext.search")
def op_ext_search(ctx, args):
    """Browse extensions.gnome.org (same query as the GTK tab); icons are cached locally."""
    q = urllib.parse.quote(args.get("query") or "")
    sort = "&sort=downloads" if not args.get("query") else ""
    url = f"https://extensions.gnome.org/extension-query/?search={q}&n_per_page=20{sort}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AppInstall/1.0"}), timeout=10) as r:
        data = json.loads(r.read().decode())
    out = []
    local = {e["uuid"] for e in op_ext_list(ctx, {})}
    for ext in data.get("extensions", []):
        icon = ext.get("icon", "")
        icon_path = ""
        if icon and not icon.endswith("plugin.png"):
            full = f"https://extensions.gnome.org{icon}" if icon.startswith("/") else icon
            icon_path = sysutil.get_cached_icon(full, f"ego_{ext.get('pk', '0')}") or ""
        out.append({"uuid": ext.get("uuid", ""), "name": ext.get("name", ""), "description": ext.get("description", ""),
                    "creator": ext.get("creator", ""), "icon": icon_path, "installed": ext.get("uuid", "") in local,
                    "identifier": f"gnome-ext:{ext.get('uuid', '')}"})
    return out
