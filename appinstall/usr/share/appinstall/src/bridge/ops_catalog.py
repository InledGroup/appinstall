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
from src.utils import aur_source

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
        "aur_source": aur_source.get_source(),
        "aur_notice": bool(sv["search"].aur_adapter.is_available()) and aur_source.notice_pending(),
        "online": bool(sysutil.has_internet(2.0)),
    }


@op("aur_source.set")
def op_aur_source_set(ctx, args):
    """Switch between VAUR (AI-verified AUR) and the classic AUR."""
    aur_source.set_source(args.get("source", ""))
    _search_cache.clear()  # results from the other source must not be served from the cache
    return {"aur_source": aur_source.get_source()}


@op("aur_notice.seen")
def op_aur_notice_seen(ctx, args):
    aur_source.mark_notice_seen()
    return {}


_search_cache = {}  # query -> (time, results); repeated searches answer at once
_SEARCH_TTL = 300


@op("search")
def op_search(ctx, args):
    """Searches every source at once and streams the rows as each source answers.

    Every batch is sent as an "item" event ({"batch": [...]}); the final result is only a summary, so the
    front-end never waits for the slowest source. The query is also tried with spaces replaced."""
    import time
    query = (args.get("query") or "").strip()
    sv = services()
    key = query.lower()
    hit = _search_cache.get(key)
    if hit and time.time() - hit[0] < _SEARCH_TTL:
        ctx.item({"batch": hit[1], "cached": True})
        return {"count": len(hit[1]), "cached": True}
    queries = [query]
    if " " in query:
        queries += [query.replace(" ", "-"), query.replace(" ", "")]
    seen, collected = set(), []

    def on_batch(source, rows):
        out = []
        for res in rows:
            k = (res.get("name"), res.get("source"))
            if k in seen:
                continue
            seen.add(k)
            res = dict(res)
            res["identifier"] = identifier_for(res.get("source", ""), res.get("name", ""))
            res["rank"] = sv["search"].priority_rank(res.get("source", "system"))
            out.append(res)
        if out and not ctx.token.is_cancelled():
            collected.extend(out)
            ctx.item({"batch": out})

    sv["search"].search_stream(queries, on_batch, is_cancelled=ctx.token.is_cancelled, lazy_icons=True)
    if not ctx.token.is_cancelled() and collected:
        _search_cache[key] = (time.time(), sorted(collected, key=lambda r: r["rank"]))
    return {"count": len(collected)}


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


# ---- reviews and ratings (real sources only) -------------------------------------------------------------
_REVIEWS_TTL = 3600
_REVIEWS_DIR = os.path.expanduser("~/.cache/appinstall/reviews")


def _http_json(url, data=None, timeout=20):
    import requests
    headers = {"User-Agent": "AppInstall/1.0"}
    if data is None:
        r = requests.get(url, headers=headers, timeout=timeout)
    else:
        r = requests.post(url, json=data, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _plain(html):
    import html as htmllib
    import re
    text = re.sub(r"<\s*br\s*/?>|</p>", "\n", str(html or ""), flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return htmllib.unescape(text).strip()


def _flatpak_reviews(app_id):
    """ODRS (odrs.gnome.org), the review service GNOME Software and Flathub clients use."""
    out = {"source": "ODRS (odrs.gnome.org)", "rating": None, "count": 0, "histogram": [0] * 5, "reviews": []}
    try:
        st = _http_json("https://odrs.gnome.org/1.0/reviews/api/ratings/" + urllib.parse.quote(app_id))
        hist = [int(st.get("star%d" % i, 0) or 0) for i in range(1, 6)]
        total = sum(hist)
        if total:
            out["rating"] = round(sum((i + 1) * n for i, n in enumerate(hist)) / total, 2)
            out["count"] = total
            out["histogram"] = hist
    except Exception:  # noqa: BLE001
        pass
    data = _http_json("https://odrs.gnome.org/1.0/reviews/api/fetch", {
        "app_id": app_id, "user_hash": "0" * 40, "locale": "en_US", "distro": "unknown", "version": "unknown",
        "limit": 12})
    for r in data if isinstance(data, list) else []:
        text = (r.get("description") or "").strip()
        out["reviews"].append({
            "author": r.get("user_display") or "",
            "date": time_fmt(r.get("date_created")),
            "rating": round((r.get("rating") or 0) / 20.0, 1),
            "title": r.get("summary") or "",
            "text": text,
        })
    return out


def time_fmt(ts):
    import datetime
    try:
        return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return ""


def _ego_reviews(uuid):
    """extensions.gnome.org: every review of the extension; the rating is the average of the stars given with them."""
    info = _http_json("https://extensions.gnome.org/extension-info/?uuid=" + urllib.parse.quote(uuid))
    pk = info.get("pk")
    if not pk:
        raise RuntimeError("unknown extension")
    comments = _http_json("https://extensions.gnome.org/comments/all/?pk=%s&all=true" % pk, timeout=40)
    hist = [0] * 5
    for c in comments:
        r = int(c.get("rating") or 0)
        if 1 <= r <= 5:
            hist[r - 1] += 1
    total = sum(hist)
    out = {"source": "extensions.gnome.org", "rating": round(sum((i + 1) * n for i, n in enumerate(hist)) / total, 2) if total else None,
           "count": total, "histogram": hist, "reviews": []}
    for c in comments:
        text = _plain(c.get("comment"))
        if not text:
            continue
        out["reviews"].append({
            "author": (c.get("author") or {}).get("username", ""),
            "date": ((c.get("date") or {}).get("timestamp") or "")[:10],
            "rating": float(c.get("rating") or 0),
            "title": "",
            "text": text,
        })
        if len(out["reviews"]) >= 12:
            break
    return out


@op("reviews")
def op_reviews(ctx, args):
    """Real ratings and reviews. Flatpak: ODRS. GNOME extensions: extensions.gnome.org. Other sources have no
    public review service, so they answer supported=false (the front-end shows nothing instead of inventing data)."""
    import time
    source = args.get("source") or ""
    if source == "flatpak":
        ident = args.get("app_id") or ""
        fetch = _flatpak_reviews
    elif source in ("gnome-ext", "gnome-extension"):
        ident = args.get("uuid") or ""
        fetch = _ego_reviews
    else:
        return {"supported": False}
    if not ident:
        return {"supported": False}
    path = os.path.join(_REVIEWS_DIR, "%s_%s.json" % (source, "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in ident)))
    try:
        if time.time() - os.path.getmtime(path) < _REVIEWS_TTL:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    except Exception:  # noqa: BLE001
        pass
    data = fetch(ident)
    data["supported"] = True
    try:
        os.makedirs(_REVIEWS_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    return data
