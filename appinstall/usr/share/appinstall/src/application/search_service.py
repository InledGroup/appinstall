import os
import sys
import json
import concurrent.futures
from typing import List, Dict
from src.domain.ports import PackageManager
from src.infrastructure.adapters.flatpak_adapter import FlatpakAdapter
from src.infrastructure.adapters.snap_adapter import SnapAdapter
from src.infrastructure.adapters.aur_adapter import AurAdapter
from src.infrastructure.adapters.brew_adapter import BrewAdapter
from src.infrastructure.adapters.pulsar_store_adapter import PulsarStoreAdapter

CONFIG_PATH = os.path.expanduser("~/.config/appinstall/config.json")

class SearchService:
    def __init__(self, system_pm: PackageManager):
        self.system_pm = system_pm
        self.flatpak_adapter = FlatpakAdapter()
        self.snap_adapter = SnapAdapter()
        self.aur_adapter = AurAdapter()
        self.brew_adapter = BrewAdapter()
        self.pulsar_adapter = PulsarStoreAdapter()
        self.priority_order = self.load_priority_order()

    def load_priority_order(self) -> List[str]:
        default_order = ["pulsar", "system", "flatpak", "snap", "aur", "brew"]
        if not os.path.exists(CONFIG_PATH):
            return default_order
        try:
            with open(CONFIG_PATH, 'r') as f:
                data = json.load(f)
                return data.get("search_priority", default_order)
        except:
            return default_order

    def save_priority_order(self, order: List[str]):
        self.priority_order = order
        try:
            os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
            data = {}
            if os.path.exists(CONFIG_PATH):
                try:
                    with open(CONFIG_PATH, 'r') as f:
                        data = json.load(f)
                except Exception:
                    data = {}
            data["search_priority"] = order
            with open(CONFIG_PATH, 'w') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"Error saving priority configuration: {e}")

    def _tasks(self, query: str):
        """(source, callable) for every source that can answer on this system."""
        tasks = []
        if self.pulsar_adapter.is_available():
            tasks.append(("pulsar", lambda: self.pulsar_adapter.search(query)))
        tasks.append(("system", lambda: self.system_pm.search(query)))
        if self.flatpak_adapter.is_available():
            tasks.append(("flatpak", lambda: self.flatpak_adapter.search(query)))
        if self.snap_adapter.is_available():
            tasks.append(("snap", lambda: self.snap_adapter.search(query)))
        if self.aur_adapter.is_available():
            tasks.append(("aur", lambda: self.aur_adapter.search(query)))
        if self.brew_adapter.is_available():
            tasks.append(("brew", lambda: self.brew_adapter.search(query)))
        from src.utils.system import is_gnome_desktop
        if is_gnome_desktop():
            tasks.append(("gnome-extension", lambda: self._search_gnome_extensions(query)))
        return tasks

    def priority_rank(self, source: str) -> int:
        if source in ['apt', 'dnf', 'pacman']:
            source = 'system'
        try:
            return self.priority_order.index(source)
        except ValueError:
            return len(self.priority_order)

    def search_stream(self, queries, on_batch, is_cancelled=None, lazy_icons=False):
        """Runs every source for every query at once and calls on_batch(source, results) as each one finishes.

        With lazy_icons the results carry icon URLs instead of downloaded files (the caller fetches them
        later, one by one, as the rows appear). Stops delivering as soon as is_cancelled() is true."""
        from src.utils import system as sysutil
        jobs = []
        for q in queries:
            if q and len(q) >= 3:
                jobs.extend(self._tasks(q))
        if not jobs:
            return

        def run(fn):
            sysutil.set_lazy_icons(lazy_icons)
            try:
                return fn()
            finally:
                sysutil.set_lazy_icons(False)

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs))
        try:
            future_to_source = {executor.submit(run, fn): source for source, fn in jobs}
            for future in concurrent.futures.as_completed(future_to_source):
                if is_cancelled is not None and is_cancelled():
                    break
                source = future_to_source[future]
                try:
                    source_results = future.result()
                except Exception as e:
                    print(f"Error in search task for source '{source}': {e}", file=sys.stderr)
                    continue
                if source_results:
                    # Limitar resultados por fuente para mantener la UI limpia (máx. 10 por fuente)
                    on_batch(source, source_results[:10])
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def search(self, query: str) -> List[Dict[str, str]]:
        """Busca paquetes de forma concurrente en todas las fuentes disponibles."""
        if not query or len(query) < 3:
            return []
        results = []
        self.search_stream([query], lambda source, res: results.extend(res))
        results.sort(key=lambda res: self.priority_rank(res.get('source', 'system')))
        return results

    def _search_gnome_extensions(self, query: str) -> List[Dict[str, str]]:
        import urllib.request
        import urllib.parse
        from src.utils.system import get_cached_icon
        
        results = []
        try:
            url = f"https://extensions.gnome.org/extension-query/?search={urllib.parse.quote(query)}&n_per_page=8"
            req = urllib.request.Request(url, headers={"User-Agent": "AppInstall/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())
                for ext in data.get("extensions", []):
                    uuid = ext.get("uuid", "")
                    icon_rel = ext.get("icon", "")
                    icon_path = ""
                    if icon_rel and not icon_rel.endswith("plugin.png"):
                        full_icon_url = f"https://extensions.gnome.org{icon_rel}" if icon_rel.startswith("/") else icon_rel
                        icon_path = get_cached_icon(full_icon_url, f"ego_{ext.get('pk', '0')}")
                    
                    results.append({
                        "name": uuid,
                        "display_name": ext.get("name", uuid),
                        "desc": ext.get("description", ""),
                        "source": "gnome-extension",
                        "icon": icon_path if icon_path else "application-x-addon-symbolic",
                        "ego_pk": ext.get("pk"),
                        "uuid": uuid,
                        "version": ext.get("version", "")
                    })
        except Exception as e:
            print(f"Error querying GNOME extensions in SearchService: {e}")
        return results

    def get_pulsar_store_highlights(self, limit=6) -> List[Dict[str, str]]:
        catalog = self.pulsar_adapter._get_catalog()
        highlights = []
        for pkg in catalog[:limit]:
            pkg_id = pkg.get("id", "")
            icon_url = pkg.get("icon_url", "")
            from src.utils.system import get_cached_icon
            icon_path = get_cached_icon(icon_url, f"pulsar_{pkg_id}") if icon_url else ""
            highlights.append({
                "name": pkg_id,
                "display_name": pkg.get("name", pkg_id),
                "desc": pkg.get("summary") or pkg.get("description", ""),
                "source": "pulsar",
                "icon": icon_path if icon_path else "system-software-install-symbolic",
                "version": pkg.get("version", "1.0"),
                "type": pkg.get("type", "")
            })
        return highlights

    def get_gnome_extensions_highlights(self, limit=6) -> List[Dict[str, str]]:
        import urllib.request
        from src.utils.system import get_cached_icon
        results = []
        try:
            url = f"https://extensions.gnome.org/extension-query/?sort=downloads&n_per_page={limit}"
            req = urllib.request.Request(url, headers={"User-Agent": "AppInstall/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())
                for ext in data.get("extensions", []):
                    uuid = ext.get("uuid", "")
                    icon_rel = ext.get("icon", "")
                    icon_path = ""
                    if icon_rel and not icon_rel.endswith("plugin.png"):
                        full_icon_url = f"https://extensions.gnome.org{icon_rel}" if icon_rel.startswith("/") else icon_rel
                        icon_path = get_cached_icon(full_icon_url, f"ego_{ext.get('pk', '0')}")
                    results.append({
                        "name": uuid,
                        "display_name": ext.get("name", uuid),
                        "desc": ext.get("description", ""),
                        "source": "gnome-extension",
                        "icon": icon_path if icon_path else "application-x-addon-symbolic",
                        "ego_pk": ext.get("pk"),
                        "uuid": uuid
                    })
        except Exception as e:
            print(f"Error fetching GNOME extensions highlights: {e}")
        return results

    def get_popular_apps(self, limit=12) -> List[Dict[str, str]]:
        if self.flatpak_adapter.is_available():
            return self.flatpak_adapter.get_popular(limit)
        return []

    def get_trending_apps(self, limit=12) -> List[Dict[str, str]]:
        if self.flatpak_adapter.is_available():
            return self.flatpak_adapter.get_trending(limit)
        return []
