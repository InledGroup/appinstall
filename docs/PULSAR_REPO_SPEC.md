# Pulsar Repo Format v1

A **Pulsar repo** is a static, plain-HTTP directory that any client (AppInstall,
`pkm`, the website) can read. There is no server API and no database: a repo is
one JSON index plus the files it points to. GitHub Pages, GitLab Pages, S3,
Cloudflare Pages or a plain nginx directory all work.

The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

## 1. Layout

```
<repo-root>/
  index.json                  # generated; the only file clients need
  icons/<package>.png         # optional
  screenshots/<package>-1.png # optional
  packages/<file>             # payloads (optional; may point elsewhere)
```

Clients fetch `index.json`. Every relative URL in the index is resolved against
the URL of `index.json`.

A repo MAY be hosted on GitHub Releases or any CDN as long as the asset URLs
are reachable over HTTPS and are immutable.

## 2. Index

```json
{
  "schema": "pulsar-repo",
  "version": 1,
  "id": "pulsar-official",
  "name": "Pulsar Store",
  "description": "Apps, extensions and skills for Pulsar OS",
  "homepage": "https://store-os.inled.es",
  "updated_at": "2026-12-05T10:00:00Z",
  "packages": [ ... ]
}
```

| Field | Required | Notes |
| --- | --- | --- |
| `schema` | yes | Exactly `"pulsar-repo"`. |
| `version` | yes | Integer `1` for this revision. |
| `id` | yes | Stable slug: `[a-z0-9][a-z0-9._-]*`. Never reuse. |
| `name` | yes | Human name shown in the sources list. |
| `description` | no | One line. |
| `homepage` | no | Repo website. |
| `updated_at` | no | ISO-8601 UTC. |
| `packages` | yes | Array of package objects. Empty is valid. |

Clients MUST reject the file if `schema`/`version` are unknown, and MUST ignore
unknown fields so v1 clients keep working with v1.x repos.

## 3. Package

```json
{
  "id": "org.mozilla.firefox",
  "name": "Mozilla Firefox",
  "summary": "Fast, private web browser",
  "description": "Long description in Markdown.",
  "type": "flatpak",
  "developer": "Mozilla",
  "license": "MPL-2.0",
  "homepage": "https://www.mozilla.org/firefox/",
  "source": "https://github.com/mozilla-firefox/firefox",
  "icon": "icons/org.mozilla.firefox.png",
  "screenshots": ["screenshots/firefox-1.png"],
  "categories": ["internet", "productivity"],
  "featured": true,
  "metadata": {"flatpakref_url": "https://dl.flathub.org/repo/appstream/org.mozilla.firefox.flatpakref"},
  "releases": [ ... ]
}
```

| Field | Required | Notes |
| --- | --- | --- |
| `id` | yes | Unique inside the repo. `[A-Za-z0-9][A-Za-z0-9._@+-]*`. |
| `name` | yes | Display name. |
| `summary` | yes | One line, <= 160 chars. |
| `description` | no | Markdown. |
| `type` | yes | See types below. |
| `developer` | no | Author/vendor. |
| `license` | no | SPDX id. |
| `homepage`, `source` | no | HTTPS URLs. |
| `icon` | no | Relative path or absolute HTTPS URL. |
| `screenshots` | no | Relative paths or HTTPS URLs. |
| `categories` | no | Free-form labels used by the website only. |
| `featured` | no | Website curation flag. |
| `metadata` | no | Type-specific hints (see below). |
| `releases` | yes | At least one, newest first is recommended. |

### Types

| `type` | Payload | Installed with |
| --- | --- | --- |
| `flatpak` | optional asset, or `metadata.flatpakref_url` / `metadata.ref` | `flatpak install` |
| `deb` | `.deb` asset | `dpkg -i` / `apt-get install -f` |
| `rpm` | `.rpm` asset | `rpm -i` |
| `arch` | `.pkg.tar.zst` asset | `pacman -U` |
| `appimage` | `.AppImage` asset | copied to `/usr/bin` |
| `gnome-extension` | extension zip asset, or `metadata.uuid` | GNOME Shell installer |
| `sayri-skill` | `.zip` asset, or `metadata.raw_content` | extracted into `~/.config/sayri/skills` |
| `sayri-plugin` | `.zip` asset | extracted into `~/.config/sayri/plugins` |
| `archive` | `.zip`/`.tar.*` asset | extracted into `~/.local/share/<id>` |

`metadata` is always optional and is never executed. Known keys:
`ref`, `flatpakref_url`, `uuid`, `shell_versions`, `raw_content`, `sandbox_level`,
`security_report`, `formats`.

## 4. Release

```json
{
  "version": "135.0",
  "channel": "stable",
  "date": "2026-01-01",
  "notes": "What changed.",
  "assets": [
    {
      "url": "packages/firefox-135.0-x86_64.deb",
      "format": "deb",
      "arch": "x86_64",
      "size": 81234567,
      "sha256": "9f2c...64 hex chars..."
    }
  ]
}
```

| Field | Required | Notes |
| --- | --- | --- |
| `version` | yes | Compared with a dot/number-aware comparator; never assume semver. |
| `channel` | no | `stable` (default), `beta`, `nightly`. |
| `date` | no | `YYYY-MM-DD`. |
| `notes` | no | Markdown changelog. |
| `assets` | yes* | *May be empty only for `flatpak` with a ref. |

Asset rules:

* `url` — relative to `index.json`, or absolute HTTPS.
* `format` — `deb`, `rpm`, `arch`, `flatpak`, `flatpakref`, `appimage`, `zip`,
  `tar.gz`, `tar.xz`, `tar.zst`, `tar.bz2`, `exe`, `dmg`.
* `arch` — `x86_64`, `aarch64`, `armv7`, `all` (default), or a distro tag.
* `size` — bytes. Used to show download size before installing.
* `sha256` — **MUST** be present and 64 lowercase/uppercase hex chars. Clients
  MUST verify it before executing or extracting anything and MUST abort on
  mismatch. There is no unsigned-download path in v1.

Clients pick the release with the highest version on the `stable` channel, then
the asset matching the machine architecture (`all` is a fallback). A client MAY
expose other channels.

## 5. Version comparison

Split on `.`, `-` and `+`; compare numeric segments numerically and text
segments lexicographically; a missing segment counts as `0`. This makes
`135.0` < `135.0.1` and `1.0.10` > `1.0.9`. Repos SHOULD use monotonically
increasing versions per channel.

## 6. Security model

* Repos are **untrusted**. Installing from a repo shows the package id, version,
  developer and source URL before anything is downloaded.
* Clients only ever do one of the well-defined install actions in the types
  table. A repo cannot supply shell commands, post-install scripts or a
  `PKGBUILD`.
* Every payload is downloaded to a temporary file, checked against `sha256`,
  and only then handed to the installer.
* Flatpak refs are resolved by Flatpak itself (GPG-signed from Flathub).
* Repos cannot see the installed package list unless the client chooses to send
  it; v1 clients do not.
* Users can add and remove sources at any time. The official source cannot be
  removed, only disabled.

## 7. Client configuration

AppInstall/`pkm` keep sources in
`$XDG_CONFIG_HOME/appinstall/repos.json` (default `~/.config/appinstall`):

```json
{
  "version": 1,
  "sources": [
    {"id": "pulsar-official", "name": "Pulsar Store",
     "url": "https://store-os.inled.es/index.json",
     "enabled": true, "official": true}
  ]
}
```

Catalog documents are cached in
`$XDG_CACHE_HOME/appinstall/repos/<sha1(url)>.json` with an `ETag`/`Last-Modified`
sidecar and a default TTL of 1 hour. A stale cache is used when the network
fails, so the store stays browsable offline.

Package ids are unique per repo. When two repos publish the same id the client
qualifies them as `<repo-id>:<package-id>`; the unqualified id resolves to the
official repo first.

## 8. Compatibility with the legacy catalog

Before v1 the store published `schema/index.json` with a flat `packages` array
(`id`, `name`, `description`, `version`, `download_url`, `icon_url`, ...).
Clients MAY accept a document with no `schema` and synthesize a single
`stable` release from `version` + `download_url` (+ `formats`). The official
store keeps serving this legacy document at `/schema/index.json` while also
publishing v1 at `/index.json`.

## 9. Minimal valid repo

```json
{
  "schema": "pulsar-repo",
  "version": 1,
  "id": "example",
  "name": "Example repo",
  "packages": []
}
```

## 10. Versioning this spec

Additive fields keep `version: 1`. Anything that changes how a client installs
or verifies a package bumps `version` and ships a migration note here.
