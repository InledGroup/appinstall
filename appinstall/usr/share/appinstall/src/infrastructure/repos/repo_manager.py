"""Source management, fetching and caching for Pulsar repos.

A *source* is a URL pointing at an ``index.json``. AppInstall ships with the
official Pulsar Store source and users can add any third-party repo (like
adding an F-Droid repository). Everything here is standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from src.infrastructure.repos.repo_format import (
    Repo,
    RepoAsset,
    RepoError,
    RepoPackage,
    is_newer,
    parse_index,
    repository_id_from_url,
    sha256_file,
)

OFFICIAL_SOURCE_ID = "pulsar-official"
OFFICIAL_URL = "https://3pp.inled.es/index.json"
OFFICIAL_MIRRORS = [
    "https://raw.githubusercontent.com/InledGroup/store/main/index.json",
    "https://raw.githubusercontent.com/InledGroup/store/main/schema/index.json",
    "https://store-os.inled.es/index.json",
]
CACHE_TTL_SECONDS = 60 * 60


def _os_label() -> str:
    """Name of the running system, so repos can count downloads per OS."""
    pretty = ""
    try:
        with open("/etc/os-release", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if line.startswith("PRETTY_NAME="):
                    pretty = line.split("=", 1)[1].strip().strip('"')
                    break
    except OSError:
        pretty = ""
    if pretty.lower().startswith("pulsar") or os.path.exists("/etc/pulsar-release"):
        return "Pulsar OS"
    if os.name == "nt":
        return "Windows"
    if sys.platform == "darwin":
        return "macOS"
    return pretty or "Linux"


def _user_agent() -> str:
    label = _os_label().encode("ascii", "ignore").decode("ascii")
    return f"AppInstall-PulsarRepo/1.0 ({label})"


USER_AGENT = _user_agent()


def _xdg(env: str, fallback: str) -> str:
    base = os.environ.get(env, "")
    return base if base else os.path.expanduser(fallback)


CONFIG_DIR = os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), "appinstall")
SOURCES_FILE = os.path.join(CONFIG_DIR, "repos.json")
CACHE_DIR = os.path.join(_xdg("XDG_CACHE_HOME", "~/.cache"), "appinstall", "repos")


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


@dataclass
class RepoSource:
    id: str
    name: str
    url: str
    enabled: bool = True
    official: bool = False
    mirrors: List[str] = field(default_factory=list)
    added_at: float = 0.0

    def to_dict(self) -> Dict[str, object]:
        data: Dict[str, object] = {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "enabled": bool(self.enabled),
        }
        if self.official:
            data["official"] = True
        if self.mirrors:
            data["mirrors"] = list(self.mirrors)
        if self.added_at:
            data["added_at"] = self.added_at
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "RepoSource":
        return cls(
            id=str(data.get("id") or repository_id_from_url(str(data.get("url", "")))),
            name=str(data.get("name") or data.get("id") or "Repo"),
            url=str(data.get("url") or ""),
            enabled=bool(data.get("enabled", True)),
            official=bool(data.get("official")),
            mirrors=[str(m) for m in (data.get("mirrors") or [])],
            added_at=float(data.get("added_at") or 0),
        )


def default_sources() -> List[RepoSource]:
    return [
        RepoSource(
            id=OFFICIAL_SOURCE_ID,
            name="Pulsar Store",
            url=OFFICIAL_URL,
            enabled=True,
            official=True,
            mirrors=list(OFFICIAL_MIRRORS),
        )
    ]


def _cache_key(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()


class RepoManager:
    """Owns the configured sources and their parsed indexes."""

    def __init__(
        self,
        sources_file: str = SOURCES_FILE,
        cache_dir: str = CACHE_DIR,
        ttl: int = CACHE_TTL_SECONDS,
    ) -> None:
        self.sources_file = sources_file
        self.cache_dir = cache_dir
        self.ttl = ttl
        self.last_errors: Dict[str, str] = {}
        self._lock = threading.RLock()
        self._repos: Dict[str, Repo] = {}
        self._sources: Optional[List[RepoSource]] = None

    # ── Sources ────────────────────────────────────────────────────────────

    @property
    def sources(self) -> List[RepoSource]:
        if self._sources is None:
            self._sources = self._load_sources()
        return self._sources

    def _load_sources(self) -> List[RepoSource]:
        sources = default_sources()
        if not os.path.exists(self.sources_file):
            return sources
        try:
            with open(self.sources_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            return sources

        stored = data.get("sources") if isinstance(data, dict) else data
        if not isinstance(stored, list):
            return sources

        by_id = {source.id: source for source in sources}
        for raw in stored:
            if not isinstance(raw, dict):
                continue
            source = RepoSource.from_dict(raw)
            if not source.url:
                continue
            # The official source is always present and always official.
            if source.id == OFFICIAL_SOURCE_ID or source.official:
                official = by_id[OFFICIAL_SOURCE_ID]
                official.enabled = source.enabled
                if source.url and source.url != OFFICIAL_URL:
                    official.mirrors = [source.url] + [
                        m for m in official.mirrors if m != source.url
                    ]
                continue
            by_id[source.id] = source
        return list(by_id.values())

    def _save(self) -> None:
        _ensure_dir(os.path.dirname(self.sources_file))
        payload = {
            "version": 1,
            "sources": [source.to_dict() for source in self.sources],
        }
        tmp = self.sources_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
        os.replace(tmp, self.sources_file)

    def list_sources(self) -> List[RepoSource]:
        return list(self.sources)

    def get_source(self, source_id: str) -> Optional[RepoSource]:
        for source in self.sources:
            if source.id == source_id:
                return source
        return None

    def add_source(
        self,
        url: str,
        name: str = "",
        source_id: str = "",
    ) -> RepoSource:
        url = (url or "").strip()
        if not url:
            raise RepoError("a repo URL is required")
        if "://" not in url:
            url = "https://" + url
        if not url.lower().startswith(("http://", "https://")):
            raise RepoError("only http(s) repo URLs are supported")
        # Accept a bare Pages URL and append the index file.
        if not url.lower().endswith(".json"):
            url = url.rstrip("/") + "/index.json"

        candidate = (source_id or name or repository_id_from_url(url)).strip()
        candidate = repository_id_from_url(candidate)
        if candidate == OFFICIAL_SOURCE_ID:
            raise RepoError("that id is reserved for the official source")

        existing = self.get_source(candidate)
        if existing:
            raise RepoError(f"a source with id '{candidate}' already exists")

        parsed = self._fetch_json(url)
        repo = parse_index(parsed, index_url=url, fallback_id=candidate)
        source = RepoSource(
            id=candidate,
            name=name or repo.name or candidate,
            url=url,
            enabled=True,
            added_at=time.time(),
        )
        self.sources.append(source)
        self._save()
        # Treat the just-fetched document as fresh cache.
        self._write_cache(url, parsed, None, None, repo)
        with self._lock:
            self._repos[source.id] = repo
        return source

    def remove_source(self, source_id: str) -> bool:
        source = self.get_source(source_id)
        if not source:
            return False
        if source.official:
            raise RepoError("the official source cannot be removed; disable it instead")
        self._sources = [s for s in self.sources if s.id != source_id]
        self._save()
        with self._lock:
            self._repos.pop(source_id, None)
        return True

    def set_enabled(self, source_id: str, enabled: bool) -> bool:
        source = self.get_source(source_id)
        if not source:
            return False
        source.enabled = bool(enabled)
        self._save()
        if not source.enabled:
            with self._lock:
                self._repos.pop(source_id, None)
        return True

    def refresh(self, force: bool = False) -> Dict[str, object]:
        """Fetch every enabled source. Returns a per-source summary."""
        summary: Dict[str, object] = {"sources": [], "packages": 0}
        self.last_errors = {}
        self._repos = {}
        for source in self.sources:
            if not source.enabled:
                continue
            try:
                repo = self._load_source(source, force=force)
                self._repos[source.id] = repo
                summary["sources"].append({
                    "id": source.id,
                    "name": repo.name or source.name,
                    "packages": len(repo.packages),
                    "ok": True,
                    "legacy": repo.legacy,
                })
                summary["packages"] += len(repo.packages)
            except Exception as error:
                self.last_errors[source.id] = str(error)
                summary["sources"].append({
                    "id": source.id,
                    "name": source.name,
                    "packages": 0,
                    "ok": False,
                    "error": str(error),
                })
        return summary

    # ── Fetching ───────────────────────────────────────────────────────────

    def _cache_paths(self, url: str):
        key = _cache_key(url)
        return (
            os.path.join(self.cache_dir, key + ".json"),
            os.path.join(self.cache_dir, key + ".meta.json"),
        )

    def _read_cache(self, url: str) -> Optional[dict]:
        data_path, meta_path = self._cache_paths(url)
        if not os.path.exists(data_path):
            return None
        try:
            with open(meta_path, "r", encoding="utf-8") as handle:
                meta = json.load(handle)
        except Exception:
            meta = {}
        try:
            with open(data_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            return None
        return {"data": data, "meta": meta}

    def _write_cache(
        self,
        url: str,
        data: dict,
        etag: Optional[str],
        last_modified: Optional[str],
        repo: Optional[Repo] = None,
    ) -> None:
        _ensure_dir(self.cache_dir)
        data_path, meta_path = self._cache_paths(url)
        tmp = data_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(tmp, data_path)
        meta = {
            "url": url,
            "fetched_at": time.time(),
            "etag": etag or "",
            "last_modified": last_modified or "",
            "packages": len(repo.packages) if repo else None,
        }
        with open(meta_path, "w", encoding="utf-8") as handle:
            json.dump(meta, handle, indent=2)

    def _fetch_json(self, url: str) -> dict:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                status = response.status
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise RepoError(f"HTTP {error.code} while fetching {url}") from error
        except Exception as error:
            raise RepoError(f"could not fetch {url}: {error}") from error
        if status != 200:
            raise RepoError(f"HTTP {status} while fetching {url}")
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as error:
            raise RepoError(f"invalid JSON at {url}: {error}") from error
        if not isinstance(data, dict):
            raise RepoError("index must be a JSON object")
        return data

    def _load_source(self, source: RepoSource, force: bool = False) -> Repo:
        urls = [source.url] + [m for m in source.mirrors if m != source.url]
        last_error: Optional[Exception] = None

        for index, url in enumerate(urls):
            cached = self._read_cache(url)
            fresh = False
            etag = last_modified = None
            if cached:
                fetched_at = float(cached["meta"].get("fetched_at") or 0)
                fresh = (time.time() - fetched_at) < self.ttl
                etag = cached["meta"].get("etag") or None
                last_modified = cached["meta"].get("last_modified") or None

            if cached and fresh and not force:
                try:
                    return parse_index(
                        cached["data"], index_url=url,
                        fallback_id=source.id, fallback_name=source.name,
                    )
                except RepoError:
                    pass

            try:
                request_headers = {"User-Agent": USER_AGENT}
                if cached and etag:
                    request_headers["If-None-Match"] = etag
                if cached and last_modified:
                    request_headers["If-Modified-Since"] = last_modified
                request = urllib.request.Request(url, headers=request_headers)
                try:
                    with urllib.request.urlopen(request, timeout=10) as response:
                        status = response.status
                        new_etag = response.headers.get("ETag")
                        new_last_modified = response.headers.get("Last-Modified")
                        raw = response.read() if status != 304 else b""
                except urllib.error.HTTPError as http_error:
                    if http_error.code == 304 and cached:
                        repo = parse_index(
                            cached["data"], index_url=url,
                            fallback_id=source.id, fallback_name=source.name,
                        )
                        cached["meta"]["fetched_at"] = time.time()
                        self._write_cache(url, cached["data"], etag, last_modified, repo)
                        return repo
                    raise

                if status == 304 and cached:
                    return parse_index(
                        cached["data"], index_url=url,
                        fallback_id=source.id, fallback_name=source.name,
                    )

                data = json.loads(raw.decode("utf-8"))
                repo = parse_index(
                    data, index_url=url,
                    fallback_id=source.id, fallback_name=source.name,
                )
                self._write_cache(url, data, new_etag, new_last_modified, repo)
                return repo
            except Exception as error:
                last_error = error
                # Stale cache beats a hard failure (offline browsing).
                if cached:
                    try:
                        return parse_index(
                            cached["data"], index_url=url,
                            fallback_id=source.id, fallback_name=source.name,
                        )
                    except RepoError:
                        pass
                continue

        raise RepoError(str(last_error) if last_error else "could not fetch index")

    # ── Catalog ────────────────────────────────────────────────────────────

    def get_repos(self, force: bool = False) -> List[Repo]:
        with self._lock:
            if self._repos and not force:
                return list(self._repos.values())
        self.refresh(force=force)
        with self._lock:
            return list(self._repos.values())

    def get_packages(self, force: bool = False) -> List[dict]:
        """Aggregate every enabled source into flat catalog items."""
        items: List[dict] = []
        seen: Dict[str, int] = {}
        for repo in self.get_repos(force=force):
            for item in repo.catalog():
                package_id = str(item["id"])
                seen[package_id] = seen.get(package_id, 0) + 1
                if seen[package_id] > 1:
                    item["sha256"] = item.get("sha256", "")
                    item["qualified_id"] = f"{repo.id}:{package_id}"
                items.append(item)
        return items

    def find_package(self, package_id: str) -> Optional[dict]:
        """Find a package by id, ``repo:id`` or display name."""
        packages = self.get_packages()
        for item in packages:
            if package_id in (item.get("id"), item.get("qualified_id")):
                return item
        lowered = package_id.lower()
        for item in packages:
            if str(item.get("name", "")).lower() == lowered:
                return item
        return None

    def find_package_obj(self, package_id: str) -> Optional[RepoPackage]:
        for repo in self.get_repos():
            found = repo.by_id(package_id)
            if found:
                return found
        return None

    def repo_info(self, source_id: str) -> Optional[dict]:
        source = self.get_source(source_id)
        if not source:
            return None
        repo = None
        with self._lock:
            repo = self._repos.get(source_id)
        if repo is None:
            try:
                repo = self._load_source(source)
            except Exception:
                repo = None
        return {
            "id": source.id,
            "name": repo.name if repo else source.name,
            "url": source.url,
            "enabled": source.enabled,
            "official": source.official,
            "packages": len(repo.packages) if repo else 0,
            "legacy": repo.legacy if repo else False,
            "description": repo.description if repo else "",
            "updated_at": repo.updated_at if repo else "",
            "error": self.last_errors.get(source.id, ""),
        }

    # ── Downloads ──────────────────────────────────────────────────────────

    def download_asset(
        self,
        item: dict,
        dest_dir: str = "",
        verify: bool = True,
    ) -> str:
        """Download a catalog item's asset and verify its SHA-256.

        Returns the local path. Raises ``RepoError`` on checksum mismatch.
        """
        url = str(item.get("download_url") or "")
        if not url:
            raise RepoError("this package has no downloadable asset")
        expected = str(item.get("sha256") or "").lower()

        target_dir = dest_dir or tempfile.mkdtemp(prefix="appinstall-")
        _ensure_dir(target_dir)
        name = os.path.basename(url.split("?")[0]) or str(item.get("id", "package"))
        target = os.path.join(target_dir, name)

        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response, open(target, "wb") as out:
            shutil.copyfileobj(response, out)

        if verify:
            if not expected:
                os.remove(target)
                raise RepoError("package has no sha256; refusing to install")
            actual = sha256_file(target)
            if actual != expected:
                os.remove(target)
                raise RepoError(
                    f"sha256 mismatch for {item.get('id')}: expected {expected}, got {actual}"
                )
        return target

    def updates_for(self, installed: Dict[str, str]) -> List[dict]:
        """Compare installed versions with the catalog."""
        packages = self.get_packages()
        by_id = {str(item.get("id")): item for item in packages}
        updates = []
        for package_id, current in installed.items():
            item = by_id.get(package_id)
            if not item:
                continue
            latest = str(item.get("version") or "")
            if latest and is_newer(latest, str(current or "0")):
                updates.append({
                    "id": package_id,
                    "name": item.get("name", package_id),
                    "installed_version": current,
                    "latest_version": latest,
                    "item": item,
                })
        return updates


_default_manager: Optional[RepoManager] = None


def get_repo_manager() -> RepoManager:
    global _default_manager
    if _default_manager is None:
        _default_manager = RepoManager()
    return _default_manager


def reset_repo_manager() -> None:
    global _default_manager
    _default_manager = None
