"""Bridge operations: discovery (search, recommendations, package details, icons, small helpers)."""
import json
import os
import shutil
import subprocess
import urllib.parse

from src.bridge.server import op
from src.application.install_service import InstallService
from src.application.package_info_service import PackageInfoService
from src.application.recommendations_service import RecommendationsService
from src.application.search_service import SearchService
from src.application.update_check_service import UpdateCheckService
from src.application.uninstall_service import UninstallService
from src.infrastructure.adapters.factory import get_package_manager
from src.utils.constants import CURRENT_VERSION
from src.utils import system as sysutil

_services = {}


def services():
    """Created once, on first use (building them probes package managers, so it is not done at import)."""
    if not _services:
        pm = get_package_manager()
        _services.update(
            pm=pm,
            install=InstallService(pm),
            uninstall=UninstallService(pm),
            info=PackageInfoService(pm),
            search=SearchService(pm),
            update=UpdateCheckService(),
            recs=RecommendationsService(),
        )
    return _services


def pm_kind(pm):
    return {"PacmanAdapter": "pacman", "DnfAdapter": "dnf", "AptAdapter": "apt"}.get(type(pm).__name__, "system")


SCHEME_PREFIXES = {
    "gnome-extension": "gnome-ext:", "gnome-ext": "gnome-ext:", "brew": "brew:", "flatpak": "flatpak:",
    "snap": "snap:", "aur": "aur:", "pulsar": "pulsar:",
}


def identifier_for(source, name):
    """Install/detail identifier of a search or recommendation result (same rules as the GTK window)."""
    return SCHEME_PREFIXES.get(source, "") + name


def auto_update_enabled():
    for path in (os.path.expanduser("~/.config/appinstall/config.json"), "/etc/appinstall/config.json"):
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if "auto_update" in data:
                    return bool(data["auto_update"])
        except Exception:  # noqa: BLE001
            pass
    return True


@op("init")
def op_init(ctx, args):
    sv = services()
    return {
        "version": CURRENT_VERSION,
        "pm": pm_kind(sv["pm"]),
        "flatpak": bool(sv["search"].flatpak_adapter.is_available()),
        "snap": bool(sv["search"].snap_adapter.is_available()),
        "aur": bool(sv["search"].aur_adapter.is_available()),
        "brew": bool(sv["search"].brew_adapter.is_available()),
        "gnome": bool(sysutil.is_gnome_desktop()),
        "priority": sv["search"].priority_order,
        "auto_update": auto_update_enabled(),
        "online": bool(sysutil.has_internet(2.0)),
    }


@op("search")
def op_search(ctx, args):
    """Search every source; like the GTK window it also tries the query with spaces replaced."""
    query = (args.get("query") or "").strip()
    sv = services()
    queries = [query]
    if " " in query:
        queries += [query.replace(" ", "-"), query.replace(" ", "")]
    seen, results = set(), []
    for q in queries:
        if ctx.token.is_cancelled():
            break
        for res in sv["search"].search(q) or []:
            key = (res.get("name"), res.get("source"))
            if key in seen:
                continue
            seen.add(key)
            res = dict(res)
            res["identifier"] = identifier_for(res.get("source", ""), res.get("name", ""))
            results.append(res)
    return results


@op("recommendations")
def op_recommendations(ctx, args):
    sv = services()
    sections = [s for s in sv["recs"].load_sections()
                if "pulsar" not in str(s.get("title", "")).lower() and "extra" not in str(s.get("title", "")).lower()]
    try:
        repo_pkgs = sv["info"].pulsar_adapter._get_catalog()
        if repo_pkgs:
            apps = []
            for p in repo_pkgs[:16]:
                p_id = p.get("id", "")
                apps.append({"name": p_id, "display_name": p.get("name", p_id),
                             "desc": p.get("summary") or p.get("description") or "", "source": "pulsar",
                             "type": str(p.get("type", "") or ""), "icon": p.get("icon_url", "")})
            sections.insert(0, {"title": "Repos 3pp", "desc": "", "apps": apps, "key": "repos3pp"})
    except Exception:  # noqa: BLE001
        pass
    for s in sections:
        for a in s.get("apps", []):
            a["identifier"] = identifier_for(a.get("source", ""), a.get("name", ""))
    return sections


def _is_installed(info, identifier, sv):
    """Whether the package described by `info` is installed (same checks as the GTK window)."""
    source = info.get("source", "")
    name = info.get("name", "")
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if source == "flatpak":
            fid = info.get("app_id") or (identifier.replace("flatpak:", "", 1) if identifier.startswith("flatpak:") else name)
            return subprocess.run(["flatpak", "info", fid], **quiet).returncode == 0
        if source == "snap":
            return subprocess.run(["snap", "list", name], **quiet).returncode == 0
        if source == "aur":
            return subprocess.run(["pacman", "-Qi", name], **quiet).returncode == 0
        if source == "brew":
            return bool(shutil.which("brew")) and subprocess.run(["brew", "list", name], **quiet).returncode == 0
        if source == "pulsar":
            pid = info.get("pulsar_id") or (identifier.replace("pulsar:", "", 1) if identifier.startswith("pulsar:") else name)
            return bool(sv["info"].pulsar_adapter.is_package_installed(pid))
        if source in ("gnome-ext", "gnome-extension"):
            uuid = info.get("uuid") or identifier.replace("gnome-ext:", "", 1).replace("gnome-extension:", "", 1) or name
            for base in (os.path.expanduser("~/.local/share/gnome-shell/extensions"), "/usr/share/gnome-shell/extensions"):
                if os.path.exists(os.path.join(base, uuid, "metadata.json")):
                    return True
            return False
        if shutil.which("pacman"):
            return subprocess.run(["pacman", "-Qi", name], **quiet).returncode == 0
        if shutil.which("dpkg-query"):
            res = subprocess.run(["dpkg-query", "-W", "-f=${Status}", name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            return b"install ok installed" in res.stdout
        if shutil.which("rpm"):
            return subprocess.run(["rpm", "-q", name], **quiet).returncode == 0
    except Exception:  # noqa: BLE001
        pass
    return False


@op("info")
def op_info(ctx, args):
    sv = services()
    identifier = args.get("identifier") or ""
    is_local = bool(args.get("local"))
    info = sv["info"].get_info(identifier, is_local=is_local)
    if not info:
        raise RuntimeError("no_info")
    info = dict(info)
    info["ext"] = os.path.splitext(identifier)[1].lstrip(".") if is_local else "repo"
    info["is_installed"] = _is_installed(info, identifier, sv)
    info["identifier"] = identifier
    info["local"] = is_local
    info["is_appimage"] = is_local and identifier.lower().endswith(".appimage")
    info["is_aur"] = identifier.startswith("aur:")
    return info


@op("icon")
def op_icon(ctx, args):
    """Local file for an icon given as URL / path / theme name (downloaded once and cached)."""
    icon = args.get("icon") or ""
    pid = args.get("id") or "app"
    if icon.startswith(("http://", "https://")):
        return {"path": sysutil.get_cached_icon(icon, pid) or ""}
    if icon.startswith("/") and os.path.exists(icon):
        return {"path": icon}
    return {"path": "", "name": icon}


@op("screenshot")
def op_screenshot(ctx, args):
    return {"path": sysutil.get_cached_screenshot(args.get("url") or "", args.get("prefix") or "shot") or ""}


@op("aur.pkgbuild")
def op_aur_pkgbuild(ctx, args):
    return {"pkgbuild": services()["install"].aur_adapter.get_pkgbuild(args.get("name") or "") or ""}


@op("ai.search")
def op_ai_search(ctx, args):
    """Open the query in Google AI Mode (same prompt as the GTK window)."""
    from src.infrastructure.services.localization import _
    prompt = _("Encuentra una aplicación de escritorio para Linux que cubra esta necesidad. "
               "Dime el nombre exacto del paquete, si está disponible en Flatpak, AUR, Snap o en los "
               "repositorios oficiales, y el comando exacto para instalarla.")
    return {"opened": bool(sysutil.open_google_ai_mode(args.get("query") or "", prompt_prefix=prompt))}


@op("ai.pkgbuild")
def op_ai_pkgbuild(ctx, args):
    return {"opened": bool(sysutil.analyze_pkgbuild_with_ai(args.get("pkgbuild") or "", args.get("name") or ""))}


@op("open_url")
def op_open_url(ctx, args):
    return {"opened": bool(sysutil.safe_open_url(args.get("url") or ""))}


@op("search_priority.set")
def op_priority_set(ctx, args):
    order = [s for s in (args.get("order") or []) if isinstance(s, str)]
    services()["search"].save_priority_order(order)
    return {"order": order}


@op("pwa.fetch")
def op_pwa_fetch(ctx, args):
    """Page title and favicon of a URL (same sources as the GTK PWA dialog)."""
    import re
    import requests
    url = (args.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    title = ""
    try:
        r = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200:
            m = re.search("<title>(.*?)</title>", r.text, re.IGNORECASE | re.DOTALL)
            if m:
                title = m.group(1).strip()
    except Exception:  # noqa: BLE001
        pass
    domain = urllib.parse.urlparse(url).netloc
    if not title:
        title = domain.replace("www.", "")
    icon = ""
    try:
        path = os.path.join(os.path.expanduser("~/.cache/appinstall"), f"pwa_{domain}.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ir = requests.get(f"https://www.google.com/s2/favicons?domain={domain}&sz=128", timeout=10)
        if ir.status_code == 200:
            with open(path, "wb") as f:
                f.write(ir.content)
            icon = path
    except Exception:  # noqa: BLE001
        pass
    return {"url": url, "title": title, "icon": icon}


@op("version.check")
def op_version_check(ctx, args):
    res = services()["update"].check_for_updates()
    if not res:
        return {"error": True, "current": CURRENT_VERSION}
    newer, latest, url = res
    return {"newer": bool(newer), "latest": latest, "url": url, "current": CURRENT_VERSION}


@op("readme")
def op_readme(ctx, args):
    import requests
    r = requests.get(args.get("url") or "", timeout=10)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return {"text": r.text}
