"""Icon resolution for the native front-end: one place that turns "what this thing is" into a PNG file.

Order: absolute path, URL (downloaded and cached), themed name in the icon themes / hicolor / pixmaps /
Flatpak exports, the .desktop entry that matches (Icon=), snap metadata, the package's own .desktop file,
the extension folder or extensions.gnome.org. Nothing found -> empty path and the front-end draws its own
monogram. SVGs are rasterised once into ~/.cache/appinstall/icons.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.parse
import urllib.request

from src.bridge.server import op
from src.utils import system as sysutil

CACHE = os.path.expanduser("~/.cache/appinstall/icons")
_lock = threading.Lock()
_theme_index = None
_desktop_index = None
_results = {}

HOME = os.path.expanduser("~")
ICON_ROOTS = [
    os.path.join(HOME, ".local/share/icons"), "/usr/share/icons", "/usr/local/share/icons",
    os.path.join(HOME, ".local/share/flatpak/exports/share/icons"), "/var/lib/flatpak/exports/share/icons",
    "/var/lib/snapd/desktop/icons",
]
APP_DIRS = [
    "/usr/share/applications", "/usr/local/share/applications", os.path.join(HOME, ".local/share/applications"),
    "/var/lib/flatpak/exports/share/applications", os.path.join(HOME, ".local/share/flatpak/exports/share/applications"),
    "/var/lib/snapd/desktop/applications",
]
EXTS = (".png", ".svg", ".xpm")


def _size_score(path):
    m = re.search(r"/(\d+)x\d+(?:@\d+x?)?/", path)
    if "/scalable/" in path or path.endswith(".svg"):
        return 512 if "/scalable/" in path else 400
    if m:
        s = int(m.group(1))
        return s if s >= 48 else s - 1000
    return 40  # pixmaps and loose files


def _build_theme_index():
    index = {}
    for root in ICON_ROOTS:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            if "/apps" not in dirpath + "/" and "/pixmaps" not in dirpath:
                # only application icons; flatpak export roots keep them under .../apps too
                if not dirpath.endswith("/apps"):
                    continue
            for f in files:
                stem, ext = os.path.splitext(f)
                if ext not in EXTS or stem.endswith("-symbolic"):
                    continue
                p = os.path.join(dirpath, f)
                sc = _size_score(p) + (5 if ext == ".png" else 0)
                cur = index.get(stem)
                if cur is None or sc > cur[0]:
                    index[stem] = (sc, p)
    pix = "/usr/share/pixmaps"
    if os.path.isdir(pix):
        for f in os.listdir(pix):
            stem, ext = os.path.splitext(f)
            if ext in EXTS and stem not in index:
                index[stem] = (30, os.path.join(pix, f))
    return {k: v[1] for k, v in index.items()}


def _theme():
    global _theme_index
    with _lock:
        if _theme_index is None:
            _theme_index = _build_theme_index()
        return _theme_index


def _parse_desktop(path):
    data = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            in_entry = False
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if in_entry and "=" in line:
                    k, v = line.split("=", 1)
                    if k in ("Icon", "Name", "Exec", "StartupWMClass", "NoDisplay") and k not in data:
                        data[k] = v.strip()
    except OSError:
        pass
    return data


def _build_desktop_index():
    idx = {}
    for d in APP_DIRS:
        for p in glob.glob(os.path.join(d, "*.desktop")):
            info = _parse_desktop(p)
            icon = info.get("Icon")
            if not icon:
                continue
            base = os.path.basename(p)[:-8]
            keys = {base.lower(), base.split(".")[-1].lower()}
            exe = info.get("Exec", "").split(" ")[0]
            if exe:
                keys.add(os.path.basename(exe).lower())
            if info.get("StartupWMClass"):
                keys.add(info["StartupWMClass"].lower())
            if info.get("Name"):
                keys.add(info["Name"].lower())
            for k in keys:
                idx.setdefault(k, icon)
    return idx


def _desktops():
    global _desktop_index
    with _lock:
        if _desktop_index is None:
            _desktop_index = _build_desktop_index()
        return _desktop_index


def _to_png(path):
    """The front-end loads rasters only: SVG/XPM are converted once."""
    if path.lower().endswith(".png"):
        return path
    try:
        os.makedirs(CACHE, exist_ok=True)
        out = os.path.join(CACHE, hashlib.sha1(path.encode()).hexdigest() + ".png")
        if os.path.exists(out):
            return out
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        pb = GdkPixbuf.Pixbuf.new_from_file_at_size(path, 128, 128)
        pb.savev(out, "png", [], [])
        return out
    except Exception:  # noqa: BLE001
        return ""


def _by_name(name):
    """Icon= value (themed name or path) -> PNG path."""
    if not name:
        return ""
    if os.path.isabs(name):
        return _to_png(name) if os.path.exists(name) else ""
    idx = _theme()
    for cand in (name, name.lower(), os.path.splitext(name)[0]):
        if cand in idx:
            return _to_png(idx[cand])
    return ""


def _variants(*names):
    out = []
    for n in names:
        if not n:
            continue
        n = str(n)
        for v in (n, n.lower(), n.lower().replace(" ", "-"), n.lower().replace(" ", "")):
            if v not in out:
                out.append(v)
        for pre in ("gnome-shell-extension-", "gnome-shell-extensions-"):
            if n.lower().startswith(pre):
                v = n.lower()[len(pre):]
                if v not in out:
                    out.append(v)
        if "@" in n:
            out.append(n.split("@")[0].lower())
    return out


def _package_desktop_icon(name):
    """Icon= of a desktop file shipped by the package (pacman -Ql / dpkg -L)."""
    cmd = None
    if shutil.which("pacman"):
        cmd = ["pacman", "-Ql", name]
    elif shutil.which("dpkg"):
        cmd = ["dpkg", "-L", name]
    if not cmd:
        return ""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
    except Exception:  # noqa: BLE001
        return ""
    for line in res.stdout.splitlines():
        p = line.split()[-1] if line.split() else ""
        if p.endswith(".desktop") and "/applications/" in p and os.path.exists(p):
            icon = _parse_desktop(p).get("Icon")
            if icon:
                return icon
    return ""


def _extension_icon(uuid, name):
    for base in (os.path.join(HOME, ".local/share/gnome-shell/extensions"), "/usr/share/gnome-shell/extensions"):
        d = os.path.join(base, uuid)
        if not os.path.isdir(d):
            continue
        for cand in ("icon.png", "icon.svg", "logo.png", "logo.svg", "icons/icon.png", "icons/icon.svg", "assets/icon.png",
                     "assets/icon.svg", "images/icon.png"):
            p = os.path.join(d, cand)
            if os.path.exists(p):
                return _to_png(p)
        try:
            with open(os.path.join(d, "metadata.json"), encoding="utf-8") as f:
                icon = json.load(f).get("icon")
            if icon:
                r = _by_name(icon) or (_to_png(os.path.join(d, icon)) if os.path.exists(os.path.join(d, icon)) else "")
                if r:
                    return r
        except (OSError, ValueError):
            pass
    # extensions.gnome.org (cached)
    try:
        os.makedirs(CACHE, exist_ok=True)
        marker = os.path.join(CACHE, "ego_" + hashlib.sha1(uuid.encode()).hexdigest() + ".txt")
        if os.path.exists(marker):
            p = open(marker).read().strip()
            return p if p and os.path.exists(p) else ""
        url = "https://extensions.gnome.org/extension-query/?search=" + urllib.parse.quote(uuid)
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AppInstall/1.0"}), timeout=5) as r:
            data = json.loads(r.read().decode())
        path = ""
        for e in data.get("extensions", []):
            icon = e.get("icon", "")
            if e.get("uuid") == uuid and icon and not icon.endswith("plugin.png"):
                full = "https://extensions.gnome.org" + icon if icon.startswith("/") else icon
                path = sysutil.get_cached_icon(full, "ego_" + str(e.get("pk", ""))) or ""
        open(marker, "w").write(path)
        return path
    except Exception:  # noqa: BLE001
        return ""


def resolve(kind, ident, name, hint, uuid):
    if hint.startswith(("http://", "https://")):
        p = sysutil.get_cached_icon(hint, ident or name or "icon") or ""
        if p:
            return p
        hint = ""
    if kind == "extension":
        return _extension_icon(uuid or ident, name)
    p = _by_name(hint)
    if p:
        return p
    names = _variants(ident, name)
    for n in names:
        p = _by_name(n)
        if p:
            return p
    didx = _desktops()
    for n in names:
        icon = didx.get(n)
        if icon:
            p = _by_name(icon)
            if p:
                return p
    if kind == "snap":
        for pat in (f"/snap/{ident}/current/meta/gui/icon.*", f"/snap/{ident}/current/meta/gui/{ident}.*", f"/snap/{ident}/current/meta/gui/*.png"):
            for f in glob.glob(pat):
                q = _to_png(f)
                if q:
                    return q
    if kind in ("system", "aur", "pulsar", "") and ident:
        icon = _package_desktop_icon(ident)
        p = _by_name(icon)
        if p:
            return p
    return ""


@op("icon.resolve")
def op_icon_resolve(ctx, args):
    key = json.dumps([args.get("kind"), args.get("id"), args.get("name"), args.get("icon"), args.get("uuid")])
    if key in _results:
        return {"path": _results[key]}
    path = resolve(args.get("kind") or "", args.get("id") or "", args.get("name") or "", args.get("icon") or "", args.get("uuid") or "")
    _results[key] = path
    return {"path": path}
