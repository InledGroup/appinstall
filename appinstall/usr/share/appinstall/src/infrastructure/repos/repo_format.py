"""Pulsar Repo Format v1: parsing, validation and normalisation.

This module knows nothing about the network. It turns a decoded ``index.json``
into typed objects (``Repo``, ``RepoPackage``, ``Release``, ``RepoAsset``) and
normalises them into the flat dicts the rest of AppInstall already understands.

See ``docs/PULSAR_REPO_SPEC.md`` for the format itself.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

SCHEMA_NAME = "pulsar-repo"
SCHEMA_VERSION = 1
DEFAULT_CHANNEL = "stable"

PACKAGE_TYPES = {
    "flatpak", "deb", "rpm", "arch", "appimage",
    "gnome-extension", "sayri-skill", "sayri-plugin", "archive",
}

# Spec type -> the type name the existing install logic uses.
LEGACY_TYPES = {
    "gnome-extension": "gnome_extension",
    "sayri-skill": "sayri_skill",
    "sayri-plugin": "sayri_plugin",
}

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+-]*$")
_REPO_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_SHA256_RE = re.compile(r"^[A-Fa-f0-9]{64}$")

_ARCH_ALIASES = {
    "amd64": "x86_64",
    "x64": "x86_64",
    "x86-64": "x86_64",
    "arm64": "aarch64",
    "armv8": "aarch64",
    "i686": "i386",
    "i586": "i386",
}


class RepoError(ValueError):
    """Raised when an index cannot be parsed or fails validation."""


# ── Helpers ─────────────────────────────────────────────────────────────────


def detect_arch() -> str:
    """Return the machine architecture in Pulsar repo spelling."""
    import platform

    machine = (platform.machine() or "").lower()
    return _ARCH_ALIASES.get(machine, machine or "all")


def human_size(size: Optional[int]) -> str:
    if not size or size <= 0:
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""


def sha256_file(path: str, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def version_key(version: str) -> Tuple[int, ...]:
    """Numeric-aware comparison key for the spec's version ordering."""
    parts: List[int] = []
    for segment in re.split(r"[.+-]", str(version or "0")):
        match = re.match(r"^(\d+)", segment)
        parts.append(int(match.group(1)) if match else 0)
    return tuple(parts)


def is_newer(candidate: str, current: str) -> bool:
    return version_key(candidate) > version_key(current)


def _resolve(base_url: str, value: str) -> str:
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme in ("http", "https"):
        return value
    if parsed.scheme in ("data", "file"):
        return value
    return urljoin(base_url, value)


def _require_str(data: dict, key: str, context: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RepoError(f"{context}: missing or invalid '{key}'")
    return value.strip()


# ── Data model ──────────────────────────────────────────────────────────────


@dataclass
class RepoAsset:
    url: str
    format: str = ""
    arch: str = "all"
    size: int = 0
    sha256: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "url": self.url,
            "format": self.format,
            "arch": self.arch,
            "size": self.size,
            "sha256": self.sha256,
        }


@dataclass
class Release:
    version: str
    channel: str = DEFAULT_CHANNEL
    date: str = ""
    notes: str = ""
    assets: List[RepoAsset] = field(default_factory=list)

    def asset_for(self, arch: str = "") -> Optional[RepoAsset]:
        if not self.assets:
            return None
        wanted = _ARCH_ALIASES.get((arch or "").lower(), (arch or "").lower())
        if wanted:
            for asset in self.assets:
                if asset.arch.lower() == wanted:
                    return asset
        for asset in self.assets:
            if asset.arch in ("all", ""):
                return asset
        return self.assets[0]


@dataclass
class RepoPackage:
    id: str
    name: str
    summary: str
    type: str
    releases: List[Release]
    description: str = ""
    developer: str = ""
    license: str = ""
    homepage: str = ""
    source: str = ""
    icon: str = ""
    screenshots: List[str] = field(default_factory=list)
    categories: List[str] = field(default_factory=list)
    featured: bool = False
    metadata: Dict[str, object] = field(default_factory=dict)
    repo_id: str = ""
    repo_name: str = ""

    # -- versions ----------------------------------------------------------
    def latest(self, channel: str = DEFAULT_CHANNEL) -> Optional[Release]:
        candidates = [r for r in self.releases if r.channel == channel]
        if not candidates:
            candidates = list(self.releases)
        if not candidates:
            return None
        return max(candidates, key=lambda r: version_key(r.version))

    def latest_version(self) -> str:
        release = self.latest()
        return release.version if release else ""

    def channels(self) -> List[str]:
        seen: List[str] = []
        for release in self.releases:
            if release.channel not in seen:
                seen.append(release.channel)
        return seen

    def asset(self, arch: str = "") -> Optional[RepoAsset]:
        release = self.latest()
        return release.asset_for(arch or detect_arch()) if release else None

    # -- installer view ----------------------------------------------------
    def flat_type(self) -> str:
        return LEGACY_TYPES.get(self.type, self.type)

    def to_catalog_item(self, arch: str = "") -> Dict[str, object]:
        """Normalise into the flat dict used by PulsarStoreAdapter."""
        arch = arch or detect_arch()
        release = self.latest()
        asset = release.asset_for(arch) if release else None

        metadata = dict(self.metadata or {})
        if release is not None and release.date:
            metadata.setdefault("release_date", release.date)
        if release is not None and release.notes:
            metadata.setdefault("release_notes", release.notes)

        security = metadata.get("security_report")
        if not isinstance(security, dict):
            security = {}

        formats: Dict[str, str] = {}
        if release is not None:
            for candidate in release.assets:
                formats[candidate.format or candidate.arch] = candidate.url
        if isinstance(metadata.get("formats"), dict):
            formats.update(metadata["formats"])

        item: Dict[str, object] = {
            "id": self.id,
            "name": self.name,
            "summary": self.summary,
            "description": self.description or self.summary,
            "type": self.flat_type(),
            "repo_type": self.type,
            "version": release.version if release else self.latest_version(),
            "channel": release.channel if release else DEFAULT_CHANNEL,
            "author": self.developer or self.repo_name or "Pulsar",
            "developer": self.developer,
            "license": self.license,
            "github_url": self.source or self.homepage,
            "homepage": self.homepage,
            "icon_url": self.icon,
            "demo_urls": list(self.screenshots),
            "download_url": asset.url if asset else "",
            "asset_format": asset.format if asset else "",
            "asset_arch": asset.arch if asset else "",
            "size": asset.size if asset else 0,
            "size_label": human_size(asset.size if asset else 0),
            "sha256": asset.sha256 if asset else "",
            "formats": formats,
            "assets": [
                {
                    "url": candidate.url,
                    "format": candidate.format,
                    "arch": candidate.arch,
                    "size": candidate.size,
                    "sha256": candidate.sha256,
                }
                for candidate in (release.assets if release else [])
            ],
            "metadata": metadata,
            "security_report": security,
            "featured": self.featured,
            "categories": list(self.categories),
            "repo": self.repo_id,
            "repo_name": self.repo_name,
            "qualified_id": f"{self.repo_id}:{self.id}" if self.repo_id else self.id,
        }
        raw = metadata.get("raw_content")
        item["skill_md"] = raw if isinstance(raw, str) else ""
        return item

    def to_manifest(self) -> Dict[str, object]:
        """Serialize back to spec form (used by tooling/tests)."""
        data: Dict[str, object] = {
            "id": self.id,
            "name": self.name,
            "summary": self.summary,
            "type": self.type,
            "releases": [
                {
                    "version": release.version,
                    "channel": release.channel,
                    "date": release.date,
                    "notes": release.notes,
                    "assets": [asset.to_dict() for asset in release.assets],
                }
                for release in self.releases
            ],
        }
        for key in ("description", "developer", "license", "homepage", "source", "icon"):
            value = getattr(self, key)
            if value:
                data[key] = value
        if self.screenshots:
            data["screenshots"] = list(self.screenshots)
        if self.categories:
            data["categories"] = list(self.categories)
        if self.featured:
            data["featured"] = True
        if self.metadata:
            data["metadata"] = dict(self.metadata)
        return data


@dataclass
class Repo:
    id: str
    name: str
    packages: List[RepoPackage] = field(default_factory=list)
    description: str = ""
    homepage: str = ""
    updated_at: str = ""
    url: str = ""
    legacy: bool = False

    def by_id(self, package_id: str) -> Optional[RepoPackage]:
        for package in self.packages:
            if package.id == package_id:
                return package
        return None

    def catalog(self, arch: str = "") -> List[Dict[str, object]]:
        return [package.to_catalog_item(arch) for package in self.packages]

    def to_dict(self) -> Dict[str, object]:
        return {
            "schema": SCHEMA_NAME,
            "version": SCHEMA_VERSION,
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "homepage": self.homepage,
            "updated_at": self.updated_at,
            "packages": [package.to_manifest() for package in self.packages],
        }


# ── Parsing ─────────────────────────────────────────────────────────────────


def _parse_asset(raw: dict, base_url: str, context: str) -> RepoAsset:
    if not isinstance(raw, dict):
        raise RepoError(f"{context}: asset must be an object")
    url = _resolve(base_url, _require_str(raw, "url", context))
    if not url.lower().startswith(("http://", "https://", "file://")):
        raise RepoError(f"{context}: asset url must be http(s) or file")

    sha = str(raw.get("sha256", "")).strip()
    if not sha:
        raise RepoError(f"{context}: missing sha256 (required in v1)")
    if not _SHA256_RE.match(sha):
        raise RepoError(f"{context}: sha256 must be 64 hex characters")

    try:
        size = int(raw.get("size") or 0)
    except (TypeError, ValueError):
        size = 0

    return RepoAsset(
        url=url,
        format=str(raw.get("format", "") or "").strip().lower(),
        arch=str(raw.get("arch", "all") or "all").strip(),
        size=max(0, size),
        sha256=sha.lower(),
    )


def _parse_release(raw: dict, base_url: str, context: str) -> Release:
    if not isinstance(raw, dict):
        raise RepoError(f"{context}: release must be an object")
    version = _require_str(raw, "version", context)
    assets_raw = raw.get("assets") or []
    if not isinstance(assets_raw, list):
        raise RepoError(f"{context}: 'assets' must be a list")
    assets = [
        _parse_asset(asset, base_url, f"{context} v{version}")
        for asset in assets_raw
    ]
    return Release(
        version=version,
        channel=str(raw.get("channel") or DEFAULT_CHANNEL).strip() or DEFAULT_CHANNEL,
        date=str(raw.get("date") or "").strip(),
        notes=str(raw.get("notes") or ""),
        assets=assets,
    )


def _parse_package(raw: dict, base_url: str, repo: Dict[str, str]) -> RepoPackage:
    context = f"package {(raw or {}).get('id', '?')}"
    if not isinstance(raw, dict):
        raise RepoError("package entry must be an object")

    package_id = _require_str(raw, "id", context)
    if not _ID_RE.match(package_id):
        raise RepoError(f"{context}: invalid id")

    name = _require_str(raw, "name", context)
    summary = str(raw.get("summary") or "").strip()
    if not summary:
        description = str(raw.get("description") or "").strip()
        summary = (description.split("\n")[0][:157] + "...") if len(description) > 160 else description
    if not summary:
        raise RepoError(f"{context}: missing summary")

    pkg_type = str(raw.get("type") or "").strip().lower()
    if pkg_type not in PACKAGE_TYPES:
        raise RepoError(f"{context}: unknown type '{pkg_type}'")

    releases_raw = raw.get("releases")
    if not isinstance(releases_raw, list) or not releases_raw:
        raise RepoError(f"{context}: at least one release is required")
    releases = [
        _parse_release(release, base_url, context) for release in releases_raw
    ]

    metadata = raw.get("metadata")
    metadata = dict(metadata) if isinstance(metadata, dict) else {}

    if not any(release.assets for release in releases):
        has_ref = bool(
            metadata.get("ref")
            or metadata.get("flatpakref_url")
            or metadata.get("raw_content")
        )
        if pkg_type != "flatpak" and not has_ref:
            raise RepoError(f"{context}: releases need at least one asset")

    def _url_field(key: str) -> str:
        return _resolve(base_url, str(raw.get(key) or "").strip())

    icon = _resolve(base_url, str(raw.get("icon") or "").strip())
    screenshots_raw = raw.get("screenshots") or []
    if isinstance(screenshots_raw, str):
        screenshots_raw = [screenshots_raw]
    screenshots = [
        _resolve(base_url, str(item).strip())
        for item in screenshots_raw
        if str(item).strip()
    ]
    categories_raw = raw.get("categories") or []
    if isinstance(categories_raw, str):
        categories_raw = [categories_raw]
    categories = [str(item).strip() for item in categories_raw if str(item).strip()]

    return RepoPackage(
        id=package_id,
        name=name,
        summary=summary,
        type=pkg_type,
        releases=releases,
        description=str(raw.get("description") or ""),
        developer=str(raw.get("developer") or raw.get("author") or "").strip(),
        license=str(raw.get("license") or "").strip(),
        homepage=_url_field("homepage"),
        source=_url_field("source") or _url_field("github_url"),
        icon=icon,
        screenshots=screenshots,
        categories=categories,
        featured=bool(raw.get("featured")),
        metadata=metadata,
        repo_id=repo["id"],
        repo_name=repo["name"],
    )


def parse_index(
    data: object,
    index_url: str = "",
    fallback_id: str = "repo",
    fallback_name: str = "Pulsar Repo",
) -> Repo:
    """Parse a decoded index.json. Accepts both v1 and the legacy flat catalog."""
    if not isinstance(data, dict):
        raise RepoError("index must be a JSON object")

    if data.get("schema") != SCHEMA_NAME:
        return _parse_legacy(data, index_url, fallback_id, fallback_name)

    version = data.get("version")
    if version != SCHEMA_VERSION:
        raise RepoError(f"unsupported repo version: {version!r}")

    repo_id = str(data.get("id") or fallback_id).strip()
    if not _REPO_ID_RE.match(repo_id):
        raise RepoError(f"invalid repo id: {repo_id!r}")

    repo = {
        "id": repo_id,
        "name": str(data.get("name") or fallback_name).strip() or fallback_name,
    }

    packages_raw = data.get("packages")
    if not isinstance(packages_raw, list):
        raise RepoError("'packages' must be a list")

    repos = Repo(
        id=repo["id"],
        name=repo["name"],
        description=str(data.get("description") or ""),
        homepage=_resolve(index_url, str(data.get("homepage") or "")),
        updated_at=str(data.get("updated_at") or ""),
        url=index_url,
    )

    seen = set()
    for raw in packages_raw:
        package = _parse_package(raw, index_url, repo)
        if package.id in seen:
            raise RepoError(f"duplicate package id: {package.id}")
        seen.add(package.id)
        repos.packages.append(package)
    return repos


def _parse_legacy(
    data: dict,
    index_url: str,
    fallback_id: str,
    fallback_name: str,
) -> Repo:
    """Normalise the pre-v1 flat catalog into a Repo."""
    packages_raw = data.get("packages") or data.get("items")
    if not isinstance(packages_raw, list):
        raise RepoError("legacy catalog has no 'packages' list")

    repo_id = fallback_id or "legacy"
    repo = {"id": repo_id, "name": fallback_name or repo_id}
    result = Repo(
        id=repo_id,
        name=repo["name"],
        description=str(data.get("announcement", {}).get("title", "") if isinstance(data.get("announcement"), dict) else ""),
        url=index_url,
        legacy=True,
    )

    type_map = {
        "gnome_extension": "gnome-extension",
        "sayri_skill": "sayri-skill",
        "sayri_plugin": "sayri-plugin",
        "gnome-extension": "gnome-extension",
        "sayri-skill": "sayri-skill",
        "sayri-plugin": "sayri-plugin",
    }

    for raw in packages_raw:
        if not isinstance(raw, dict):
            continue
        package_id = str(raw.get("id") or "").strip()
        if not package_id or not _ID_RE.match(package_id):
            continue
        legacy_type = str(raw.get("type") or "archive")
        pkg_type = type_map.get(legacy_type, legacy_type)
        if pkg_type not in PACKAGE_TYPES:
            pkg_type = "archive"

        metadata = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        metadata = dict(metadata)
        if raw.get("skill_md"):
            metadata.setdefault("raw_content", raw["skill_md"])
        if raw.get("security_report"):
            metadata.setdefault("security_report", raw["security_report"])

        assets: List[RepoAsset] = []
        download_url = _resolve(index_url, str(raw.get("download_url") or ""))
        if download_url:
            assets.append(RepoAsset(
                url=download_url,
                format=_guess_format(download_url),
                arch="all",
                sha256=str(raw.get("sha256") or ""),
            ))
        formats = raw.get("formats") if isinstance(raw.get("formats"), dict) else {}
        for fmt, url in formats.items():
            if not isinstance(url, str) or not url:
                continue
            resolved = _resolve(index_url, url)
            if any(asset.url == resolved for asset in assets):
                continue
            assets.append(RepoAsset(url=resolved, format=str(fmt), arch=str(fmt)))

        summary = str(raw.get("summary") or "").strip()
        if not summary:
            description = str(raw.get("description") or "").strip()
            summary = description[:157] + "..." if len(description) > 160 else description
        if not summary:
            summary = package_id

        screenshots = raw.get("demo_urls") or []
        if isinstance(screenshots, str):
            screenshots = [screenshots]
        screenshots = [_resolve(index_url, str(s)) for s in screenshots if s]

        result.packages.append(RepoPackage(
            id=package_id,
            name=str(raw.get("name") or package_id),
            summary=summary,
            type=pkg_type,
            releases=[Release(
                version=str(raw.get("version") or "0"),
                channel=str(raw.get("channel") or DEFAULT_CHANNEL),
                assets=assets,
            )],
            description=str(raw.get("description") or ""),
            developer=str(raw.get("author") or ""),
            homepage=_resolve(index_url, str(raw.get("github_url") or "")),
            source=_resolve(index_url, str(raw.get("github_url") or "")),
            icon=_resolve(index_url, str(raw.get("icon_url") or "")),
            screenshots=screenshots,
            categories=[],
            featured=bool(raw.get("featured")),
            metadata=metadata,
            repo_id=repo_id,
            repo_name=repo["name"],
        ))
    return result


def _guess_format(url: str) -> str:
    lower = url.lower().split("?")[0]
    for suffix, fmt in (
        (".pkg.tar.zst", "arch"),
        (".deb", "deb"),
        (".rpm", "rpm"),
        (".flatpakref", "flatpakref"),
        (".flatpak", "flatpak"),
        (".appimage", "appimage"),
        (".tar.gz", "tar.gz"),
        (".tgz", "tar.gz"),
        (".tar.xz", "tar.xz"),
        (".zip", "zip"),
    ):
        if lower.endswith(suffix):
            return fmt
    return ""


def validate_document(data: object) -> List[str]:
    """Return a list of human-readable problems; empty means valid."""
    try:
        parse_index(data)
    except RepoError as error:
        return [str(error)]
    return []


def repository_id_from_url(url: str) -> str:
    """Derive a stable-ish repo id candidate from an index URL host/path."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    stem = os.path.basename(parsed.path or "").rsplit(".", 1)[0]
    candidate = f"{host}-{stem}" if stem and stem != "index" else host
    candidate = re.sub(r"[^a-z0-9._-]+", "-", candidate.lower()).strip("-")
    candidate = candidate or "repo"
    if not candidate[0].isalnum():
        candidate = "r-" + candidate
    return candidate[:64]


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def iter_assets(repo: Repo) -> Iterable[Tuple[RepoPackage, Release, RepoAsset]]:
    for package in repo.packages:
        for release in package.releases:
            for asset in release.assets:
                yield package, release, asset
