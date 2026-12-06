#!/usr/bin/env python3
"""Pulsar Store — App Store-style frontend rendered with PulsarUI.

Design notes
------------
The layout follows the macOS Tahoe App Store: a translucent source list on the
left with search and the account card at the bottom, and a large-title content
area with an editorial hero, then app rows with the same pill action buttons
the App Store uses ("Obtener", "Instalado", "Actualizar").

There are deliberately **no category filters**: navigation is Discover / Apps /
Updates / Installed / Sources, exactly the sections the App Store shows.

Every install goes through ``PulsarStoreAdapter.install`` -> the audited native
installer (sha256 verified, fixed action per package type).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

# Allow running as a script from the appinstall root.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    import pulsarui
    from pulsarui import (
        App, Button, Card, Divider, HStack, Icon,     Image, Label as _Label, Scroll,
        Shape, Sidebar, SidebarItem, Spacer, TextField, VStack, ZStack,
    )
except Exception as error:  # pragma: no cover - depends on the host
    raise SystemExit(
        "PulsarUI is required for the new App Store frontend.\n"
        f"Install the pulsar-ui package (python SDK + runtime). Details: {error}"
    )

from src.infrastructure.adapters.pulsar_store_adapter import PulsarStoreAdapter
from src.utils.system import find_cached_icon, get_cached_icon, get_cached_screenshot


class Label(_Label):
    """Label with the protocol's ``weight`` field (not exposed by the SDK)."""

    def __init__(self, text: str, weight: str = "", **kwargs):
        super().__init__(text, **kwargs)
        if weight:
            self.props["weight"] = weight

WORDMARK = "Pulsar Store"
TEXT_PRIMARY = "label"
TEXT_SECONDARY = "secondary"
ACCENT = "#0a84ff"

PAGE_TITLES = {
    "discover": "Descubrir",
    "apps": "Aplicaciones",
    "updates": "Actualizaciones",
    "installed": "Instaladas",
    "sources": "Fuentes",
}

TYPE_COLORS = {
    "flatpak": ("#4f8cff", "#8b5cf6"),
    "gnome_extension": ("#22c55e", "#0ea5e9"),
    "sayri_skill": ("#f59e0b", "#ef4444"),
    "sayri_plugin": ("#ec4899", "#8b5cf6"),
    "deb": ("#ef4444", "#f59e0b"),
    "rpm": ("#0ea5e9", "#6366f1"),
    "arch": ("#38bdf8", "#2563eb"),
    "appimage": ("#a3e635", "#16a34a"),
    "archive": ("#94a3b8", "#475569"),
}

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")


# ── Small UI helpers ────────────────────────────────────────────────────────


def _type_label(item: dict) -> str:
    labels = {
        "flatpak": "App",
        "gnome_extension": "Extensión",
        "sayri_skill": "Skill",
        "sayri_plugin": "Plugin",
        "deb": "App",
        "rpm": "App",
        "arch": "App",
        "appimage": "App",
        "archive": "Paquete",
    }
    return labels.get(str(item.get("type", "")), "App")


def _gradient_for(item: dict) -> tuple:
    ptype = str(item.get("type", "flatpak"))
    if ptype in TYPE_COLORS:
        return TYPE_COLORS[ptype]
    palette = [
        ("#6366f1", "#a855f7"), ("#0ea5e9", "#14b8a6"),
        ("#f97316", "#ef4444"), ("#10b981", "#84cc16"),
    ]
    key = sum(ord(ch) for ch in str(item.get("id", "")))
    return palette[key % len(palette)]


def app_icon(item: dict, size: int = 54) -> object:
    """Rounded app tile: the cached icon when possible, else a gradient initial."""
    package_id = str(item.get("id", ""))
    cached = find_cached_icon(f"pulsarui_{package_id}")
    if cached and cached.lower().endswith(IMAGE_EXTENSIONS) and os.path.exists(cached):
        return ZStack([
            Image(path=cached, width=size, height=size, radius=int(size * 0.22)),
        ], width=size, height=size)
    top, bottom = _gradient_for(item)
    initial = (str(item.get("name") or package_id or "?")[:1]).upper()
    return ZStack([
        Shape(kind="rounded", gradient=(top, bottom), width=size, height=size,
              radius=int(size * 0.22)),
        Label(initial, font="title2", color="#ffffff", weight="semibold"),
    ], width=size, height=size)


def pill_button(text: str, id: str, role: str = "default", disabled: bool = False) -> object:
    return Button(text, id=id, role=role, disabled=disabled, radius=18)


# ── App ─────────────────────────────────────────────────────────────────────


class PulsarStoreUI:
    def __init__(self, package_id: str = "", repo_url: str = "", install: bool = False) -> None:
        """``package_id``/``repo_url``/``install`` come from an ``appinstall://``
        link: the browser hands the link to AppInstall, which opens the store
        page for that package (and starts the install when asked to)."""
        self.deep_package = package_id.strip()
        self.deep_repo = repo_url.strip()
        self.deep_install = bool(install)
        self.deep_done = False
        self.adapter = PulsarStoreAdapter()
        self.app = App(WORDMARK, width=1180, height=780)
        self.lock = threading.RLock()
        self.catalog: List[dict] = []
        self.installed: Dict[str, bool] = {}
        self.updates: Dict[str, str] = {}
        self.sources: List[dict] = []
        self.by_id: Dict[str, dict] = {}
        self.screens: Dict[str, List[str]] = {}
        self.loaded = False
        self.loading = True
        self.error = ""
        self.notice = ""
        self.query = ""
        self.page = "discover"
        self.selected = ""
        self.show_add_source = False
        self.busy: Dict[str, str] = {}
        self._bound: set = set()

    # -- state -------------------------------------------------------------
    def item(self, package_id: str = "") -> Optional[dict]:
        return self.by_id.get(package_id or self.selected)

    def is_installed(self, package_id: str) -> bool:
        return bool(self.installed.get(package_id))

    def has_update(self, package_id: str) -> bool:
        return package_id in self.updates

    def visible_apps(self) -> List[dict]:
        query = self.query.strip().lower()
        items = self.catalog
        if query:
            def matches(item: dict) -> bool:
                haystack = " ".join(str(item.get(key, "")) for key in
                                    ("id", "name", "summary", "description", "author"))
                return query in haystack.lower()
            items = [item for item in items if matches(item)]
        return sorted(items, key=lambda item: str(item.get("name", "")).lower())

    # -- data --------------------------------------------------------------
    def load(self) -> None:
        items: List[dict] = []
        error = ""
        try:
            items = self.adapter._fetch_catalog(force=False)
        except Exception as exc:  # noqa: BLE001 - surfaced in the UI
            error = str(exc)

        installed: Dict[str, bool] = {}
        if items:
            def check(item: dict) -> tuple:
                package_id = str(item.get("id", ""))
                try:
                    return package_id, self.adapter.is_package_installed(package_id)
                except Exception:
                    return package_id, False

            with ThreadPoolExecutor(max_workers=6) as pool:
                for package_id, state in pool.map(check, items):
                    installed[package_id] = state

            def cache_icon(item: dict) -> None:
                try:
                    get_cached_icon(str(item.get("icon_url", "")),
                                    f"pulsarui_{item.get('id', '')}")
                except Exception:
                    pass

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(cache_icon, items))

        updates: Dict[str, str] = {}
        try:
            db = self.adapter._load_installed_db()
            for package_id, info in db.items():
                item = next((i for i in items if i.get("id") == package_id), None)
                if item:
                    current = str(info.get("version") or "0")
                    latest = str(item.get("version") or "")
                    if latest and latest != current:
                        updates[package_id] = current
        except Exception:
            pass

        try:
            sources = self.adapter.list_sources()
        except Exception:
            sources = []

        with self.lock:
            self.catalog = items
            self.by_id = {str(item.get("id", "")): item for item in items}
            self.installed = installed
            self.updates = updates
            self.sources = sources
            self.error = error
            self.loading = False
            self.loaded = True
        self.bind_actions()
        self.apply_deep_link()
        self.app.render(self.view)

    def apply_deep_link(self) -> None:
        """Open the package requested by an ``appinstall://`` link."""
        if self.deep_done:
            return
        self.deep_done = True
        if self.deep_repo:
            try:
                known = {str(source.get("url", "")) for source in self.sources}
                if self.deep_repo not in known:
                    self.adapter.add_source(self.deep_repo)
                    self.reload_sources()
                    items = self.adapter._fetch_catalog(force=True)
                    with self.lock:
                        self.catalog = items
                        self.by_id = {str(item.get("id", "")): item for item in items}
                    self.bind_actions()
            except Exception as error:  # noqa: BLE001 - se informa en la UI
                self.notice = f"No se pudo añadir la fuente: {error}"
        if not self.deep_package:
            return
        if self.deep_package in self.by_id:
            self.open_package(self.deep_package)
            if self.deep_install and not self.is_installed(self.deep_package):
                # Se lanza cuando la ventana ya está en marcha.
                threading.Timer(1.5, self.install_package, args=(self.deep_package,)).start()
        else:
            self.notice = f"El paquete {self.deep_package} no está en las fuentes configuradas."

    def reload_sources(self) -> None:
        with self.lock:
            self.sources = self.adapter.list_sources()

    def bind_actions(self) -> None:
        """Register one handler per dynamic row/button id (idempotent)."""
        for item in list(self.catalog):
            package_id = str(item.get("id", ""))
            for prefix, handler in (
                ("open", self.open_package),
                ("install", self.install_package),
                ("uninstall", self.uninstall_package),
                ("update", self.install_package),
                ("retry", self.install_package),
            ):
                key = f"{prefix}:{package_id}"
                if key in self._bound:
                    continue
                self._bound.add(key)
                self.app.on(key)(lambda _value, pid=package_id: handler(pid))
        for source in list(self.sources):
            source_id = str(source.get("id", ""))
            for prefix, handler in (
                ("src:toggle", self.toggle_source),
                ("src:remove", self.remove_source),
                ("src:refresh", self.refresh_source),
            ):
                key = f"{prefix}:{source_id}"
                if key in self._bound:
                    continue
                self._bound.add(key)
                self.app.on(key)(lambda _value, sid=source_id: handler(sid))

    # -- actions -----------------------------------------------------------
    def open_package(self, package_id: str) -> None:
        item = self.item(package_id)
        if not item:
            return
        self.selected = package_id
        self.page = "detail"
        self.notice = ""
        screenshots = [str(url) for url in (item.get("demo_urls") or []) if url]

        def cache() -> None:
            cached = []
            for index, url in enumerate(screenshots):
                try:
                    path = get_cached_screenshot(url, f"pulsarui_{package_id}_{index}")
                except Exception:
                    path = ""
                if path and os.path.exists(path):
                    cached.append(path)
            with self.lock:
                self.screens[package_id] = cached
            self.app.render(self.view)

        if screenshots and package_id not in self.screens:
            threading.Thread(target=cache, daemon=True).start()

    def install_package(self, package_id: str) -> None:
        item = self.item(package_id)
        if not item or package_id in self.busy:
            return
        self.notice = ""
        self.busy[package_id] = "Descargando y verificando…"

        def work() -> None:
            try:
                command = self.adapter.install(package_id)
                process = subprocess.run(command, capture_output=True, text=True)
                ok = process.returncode == 0
                message = "Instalado" if ok else (process.stderr.strip() or "No se pudo instalar")
            except Exception as error:  # noqa: BLE001
                ok, message = False, str(error)
            try:
                installed = self.adapter.is_package_installed(package_id)
            except Exception:
                installed = False
            with self.lock:
                self.busy.pop(package_id, None)
                self.installed[package_id] = installed if ok else self.installed.get(package_id, False)
                self.updates.pop(package_id, None)
                self.notice = message if ok else f"Error: {message}"
            self.app.render(self.view)

        threading.Thread(target=work, daemon=True).start()

    def uninstall_package(self, package_id: str) -> None:
        if package_id in self.busy:
            return

        def work() -> None:
            try:
                command = self.adapter.uninstall(package_id)
                process = subprocess.run(command, capture_output=True, text=True)
                ok = process.returncode == 0
            except Exception:
                ok = False
            with self.lock:
                self.installed[package_id] = False if ok else self.installed.get(package_id, False)
                self.notice = "Desinstalado" if ok else "No se pudo desinstalar"
            self.app.render(self.view)

        threading.Thread(target=work, daemon=True).start()

    def toggle_source(self, source_id: str) -> None:
        source = next((s for s in self.sources if s.get("id") == source_id), None)
        if not source:
            return
        self.adapter.set_source_enabled(source_id, not source.get("enabled", True))
        self.reload_sources()
        self.load()

    def remove_source(self, source_id: str) -> None:
        try:
            self.adapter.remove_source(source_id)
            self.notice = "Fuente eliminada"
        except Exception as error:  # noqa: BLE001
            self.notice = str(error)
        self.reload_sources()
        self.load()

    def refresh_source(self, source_id: str) -> None:
        self.adapter.refresh_sources(force=True)
        self.reload_sources()
        self.load()

    def add_source(self) -> None:
        url = (self._source_url or "").strip()
        if not url:
            return
        try:
            self.adapter.add_source(url)
            self.notice = "Fuente añadida"
            self._source_url = ""
            self.show_add_source = False
        except Exception as error:  # noqa: BLE001
            self.notice = f"Error: {error}"
        self.reload_sources()
        self.load()

    def set_query(self, value: str) -> None:
        self.query = str(value or "")
        if self.query and self.page != "apps":
            self.page = "apps"
            self.selected = ""

    _source_url = ""

    # -- view --------------------------------------------------------------
    def view(self):
        if not self.loaded:
            return VStack([
                Spacer(),
                HStack([Spacer(), Icon("sparkles", 34, ACCENT), Spacer()]),
                Label("Cargando Pulsar Store…", font="title3", align="center",
                      fill_width=True),
                Label("Leyendo las fuentes configuradas", font="footnote",
                      color=TEXT_SECONDARY, align="center", fill_width=True),
                Spacer(),
            ], padding=40, fill_width=True, fill_height=True)

        sidebar = VStack([
            HStack([
                Shape(kind="rounded", gradient=("#0a84ff", "#bf5af2"),
                      width=26, height=26, radius=8),
                Label(WORDMARK, font="headline", weight="semibold"),
                Spacer(),
            ], spacing=8, padding=(0, 4)),
            TextField(self.query, "Buscar", id="search", search=True),
            Sidebar(
                [
                    SidebarItem("Descubrir", "discover", "sparkles"),
                    SidebarItem("Aplicaciones", "apps", "grid"),
                    SidebarItem(
                        "Actualizaciones", "updates", "clock",
                        badge=str(len(self.updates)) if self.updates else "",
                    ),
                    SidebarItem("Instaladas", "installed", "checkmark"),
                    SidebarItem("", header=True),
                    SidebarItem("Fuentes", "sources", "hard-drive"),
                ],
                selection=self.page if self.page != "detail" else "apps",
                id="nav",
            ),
            Spacer(),
            Card([
                HStack([
                    Icon("person-circle", 26, TEXT_SECONDARY),
                    VStack([
                        Label("Cuenta de Pulsar", font="subheadline", weight="semibold"),
                        Label("Sincroniza tus apps", font="caption", color=TEXT_SECONDARY),
                    ], spacing=0),
                    Spacer(),
                ], spacing=8),
            ], material="none", inset=10, radius=12, fill_width=True),
        ], spacing=10, padding=(12, 12), fill_height=True, fill_width=True)

        return pulsarui.NavigationSplitView(
            sidebar=sidebar,
            detail=self.detail(),
            sidebar_width=232,
            glass=True,
        )

    def detail(self):
        if self.page == "detail":
            return self.package_page()
        if self.page == "apps":
            return self.apps_page()
        if self.page == "updates":
            return self.updates_page()
        if self.page == "installed":
            return self.installed_page()
        if self.page == "sources":
            return self.sources_page()
        return self.discover_page()

    # -- shared pieces ------------------------------------------------------
    def header(self, title: str, subtitle: str = "", back: bool = False):
        children = []
        if back:
            children.append(
                Button("Atrás", id="back", role="borderless", icon="chevron-left")
            )
        children.append(Label(title, font="largeTitle", weight="bold"))
        top = HStack(children, spacing=8)
        stack = [top]
        if subtitle:
            stack.append(Label(subtitle, font="body", color=TEXT_SECONDARY))
        return VStack(stack, spacing=2, padding=(18, 30, 6, 30), fill_width=True)

    def page_scroll(self, title: str, children: List[object], subtitle: str = "", back: bool = False):
        return Scroll([
            VStack([
                self.header(title, subtitle, back=back),
                VStack(children, spacing=22, padding=(6, 30, 30, 30), fill_width=True),
            ], spacing=0, fill_width=True),
        ], axes="vertical", fill_width=True, fill_height=True)

    def app_row(self, item: dict):
        package_id = str(item.get("id", ""))
        installed = self.is_installed(package_id)
        update = self.has_update(package_id)
        busy = self.busy.get(package_id)

        meta = f"{item.get('author') or 'Pulsar'} · {_type_label(item)}"
        subtitle = str(item.get("summary") or "")
        if update:
            meta = f"Versión {item.get('version')} · {meta}"

        if busy:
            action = Button(busy, id=f"install:{package_id}", disabled=True, radius=18)
        elif update:
            action = pill_button("Actualizar", f"update:{package_id}", role="prominent")
        elif installed:
            action = pill_button("Instalado", f"open:{package_id}", disabled=True)
        else:
            action = pill_button("Obtener", f"install:{package_id}")

        return HStack([
            HStack([
                app_icon(item, 56),
                VStack([
                    Label(str(item.get("name") or package_id), font="headline",
                          weight="semibold", lines=1),
                    Label(subtitle, font="subheadline", color=TEXT_SECONDARY, lines=2),
                    Label(meta, font="caption", color=TEXT_SECONDARY, lines=1),
                ], spacing=1, fill_width=True),
            ], spacing=14, fill_width=True),
            Spacer(),
            action,
        ], spacing=14, padding=(10, 4), fill_width=True)

    def app_list(self, items: List[dict]):
        rows: List[object] = []
        for index, item in enumerate(items):
            rows.append(self.app_row(item))
            if index < len(items) - 1:
                rows.append(Divider())
        return Card(rows, material="none", spacing=2, inset=8, radius=14,
                    fill_width=True)

    # -- pages --------------------------------------------------------------
    def discover_page(self):
        featured = next((item for item in self.catalog if item.get("featured")), None)
        if featured is None and self.catalog:
            featured = max(self.catalog, key=lambda i: str(i.get("name", "")))
        apps = self.visible_apps()

        blocks: List[object] = []
        if featured:
            blocks.append(self.hero(featured))
            blocks.append(self.editorial_cards())
        blocks.append(Label("Aplicaciones", font="title2", weight="bold"))
        blocks.append(self.app_list(apps[:12]))
        if len(apps) > 12:
            blocks.append(Button("Ver todas", id="see-all", role="borderless"))

        subtitle = "Apps, extensiones y skills de Pulsar OS. Todo verificado."
        return self.page_scroll("Descubrir", blocks, subtitle=subtitle)

    def hero(self, item: dict):
        top, bottom = _gradient_for(item)
        package_id = str(item.get("id", ""))
        return ZStack([
            Shape(kind="rounded", gradient=(top, bottom), fill_width=True,
                  fill_height=True, radius=22),
            VStack([
                Label("DESTACADO", font="caption", color="#ffffff", weight="bold"),
                Label(str(item.get("name") or package_id), font="largeTitle",
                      color="#ffffff", weight="bold", lines=2),
                Label(str(item.get("summary") or ""), font="body",
                      color="#ffffff", lines=3),
                Spacer(),
                HStack([
                    Button("Obtener" if not self.is_installed(package_id) else "Abrir",
                           id=f"install:{package_id}" if not self.is_installed(package_id)
                           else f"open:{package_id}",
                           role="default", radius=20),
                    Label(_type_label(item), font="footnote", color="#ffffff",
                          opacity=0.85),
                    Spacer(),
                ], spacing=12),
            ], spacing=10, padding=(26, 26), fill_width=True, fill_height=True),
        ], fill_width=True, min_height=230, radius=22)

    def editorial_cards(self):
        cards = []
        for index, (title, copy, colors) in enumerate([
            ("Hecho para Pulsar OS", "Integración nativa con Forma, Sayri y el centro de notificaciones.", ("#0a84ff", "#5e5ce6")),
            ("Instalación segura", "Cada paquete se verifica con SHA-256 antes de ejecutarse.", ("#ff9f0a", "#ff375f")),
        ]):
            top, bottom = colors
            cards.append(ZStack([
                Shape(kind="rounded", gradient=(top, bottom), fill_width=True,
                      fill_height=True, radius=18, opacity=0.16),
                VStack([
                    Label(title, font="headline", weight="semibold"),
                    Label(copy, font="subheadline", color=TEXT_SECONDARY, lines=3),
                    Spacer(),
                ], spacing=6, padding=(18, 18), fill_width=True, fill_height=True),
            ], fill_width=True, min_height=126, radius=18))
        return HStack(cards, spacing=16, fill_width=True)

    def apps_page(self):
        apps = self.visible_apps()
        subtitle = f"{len(apps)} apps" if apps else "Sin resultados"
        if self.query:
            subtitle = f"Resultados para “{self.query}” · {len(apps)}"
        blocks: List[object] = []
        if apps:
            blocks.append(self.app_list(apps))
        else:
            blocks.append(Label("No hay apps que coincidan.", font="title3",
                                color=TEXT_SECONDARY))
        return self.page_scroll("Aplicaciones", blocks, subtitle=subtitle)

    def updates_page(self):
        pending = [item for item in self.catalog if self.has_update(str(item.get("id", "")))]
        blocks: List[object] = []
        if pending:
            blocks.append(HStack([
                Label(f"{len(pending)} actualizaciones disponibles", font="body",
                      color=TEXT_SECONDARY),
                Spacer(),
                Button("Actualizar todo", id="update-all", role="prominent", radius=18),
            ], fill_width=True))
            blocks.append(self.app_list(pending))
        else:
            blocks += [
                VStack([
                    Icon("checkmark", 44, "#30d158"),
                    Label("Todo está al día", font="title2", weight="bold"),
                    Label("No hay actualizaciones pendientes para las apps instaladas.",
                          font="body", color=TEXT_SECONDARY, align="center"),
                ], spacing=8, padding=(40, 20)),
            ]
        return self.page_scroll("Actualizaciones", blocks)

    def installed_page(self):
        items = [item for item in self.visible_apps()
                 if self.is_installed(str(item.get("id", "")))]
        blocks: List[object] = []
        if items:
            blocks.append(self.app_list(items))
        else:
            blocks.append(Label("Aún no has instalado nada desde la tienda.",
                                font="body", color=TEXT_SECONDARY))
        return self.page_scroll("Instaladas", blocks,
                                subtitle=f"{len(items)} apps instaladas")

    def sources_page(self):
        rows: List[object] = []
        for source in self.sources:
            source_id = str(source.get("id", ""))
            enabled = bool(source.get("enabled", True))
            official = bool(source.get("official"))
            details = f"{source.get('url', '')} · {source.get('packages', 0)} paquetes"
            controls = HStack([
                Button("Desactivar" if enabled else "Activar",
                       id=f"src:toggle:{source_id}", role="borderless", radius=16),
                Button("Actualizar", id=f"src:refresh:{source_id}",
                       role="borderless", radius=16, disabled=not enabled),
            ], spacing=4)
            if not official:
                controls = HStack([
                    controls,
                    Button("Eliminar", id=f"src:remove:{source_id}",
                           role="destructive", radius=16),
                ], spacing=4)
            rows.append(HStack([
                VStack([
                    HStack([
                        Label(str(source.get("name") or source_id), font="headline",
                              weight="semibold"),
                        Label("OFICIAL" if official else "TERCERO", font="caption",
                              color=ACCENT if official else TEXT_SECONDARY),
                        Label("" if enabled else "DESACTIVADA", font="caption",
                              color="#ff9f0a"),
                    ], spacing=8),
                    Label(details, font="caption", color=TEXT_SECONDARY, lines=2),
                    Label(str(source.get("error") or ""), font="caption",
                          color="#ff453a", lines=2)
                    if source.get("error") else Spacer(min=0),
                ], spacing=2, fill_width=True),
                controls,
            ], spacing=12, padding=(10, 4), fill_width=True))
            rows.append(Divider())

        add_controls = HStack([
            TextField(self._source_url, "https://ejemplo.github.io/mi-repo/index.json",
                      id="src:url", fill_width=True),
            Button("Añadir", id="src:add", role="prominent", radius=16),
        ], spacing=8, fill_width=True)

        blocks: List[object] = [
            Label("Añade cualquier repo estático que siga el formato Pulsar Repo v1.",
                  font="body", color=TEXT_SECONDARY),
            Card(rows or [Label("Sin fuentes configuradas.", color=TEXT_SECONDARY)],
                 material="none", spacing=2, inset=8, radius=14, fill_width=True),
            Label("Añadir fuente", font="title3", weight="semibold"),
            add_controls,
            Label("El repo oficial no se puede eliminar, solo desactivar. Los repos "
                  "de terceros no pueden ejecutar scripts: solo se descargan archivos "
                  "con SHA-256 verificado.", font="footnote", color=TEXT_SECONDARY,
                  lines=3),
        ]
        return self.page_scroll("Fuentes", blocks,
                                subtitle=f"{len(self.sources)} fuentes configuradas")

    def package_page(self):
        item = self.item()
        if not item:
            return self.page_scroll("App no encontrada", [], back=True)
        package_id = str(item.get("id", ""))
        installed = self.is_installed(package_id)
        update = self.has_update(package_id)
        busy = self.busy.get(package_id)

        if busy:
            action = Button(busy, id=f"install:{package_id}", disabled=True, radius=20)
        elif update:
            action = pill_button("Actualizar", f"update:{package_id}", "prominent")
        elif installed:
            action = pill_button("Instalado", f"open:{package_id}", disabled=True)
        else:
            action = pill_button("Obtener", f"install:{package_id}", "prominent")

        head = HStack([
            app_icon(item, 88),
            VStack([
                Label(str(item.get("name") or package_id), font="title1",
                      weight="bold", lines=2),
                Label(str(item.get("author") or "Pulsar"), font="body", color=ACCENT),
                Label(str(item.get("summary") or ""), font="subheadline",
                      color=TEXT_SECONDARY, lines=3),
            ], spacing=3, fill_width=True),
            VStack([
                action,
                Label(f"{item.get('size_label') or ''}", font="caption",
                      color=TEXT_SECONDARY)
                if item.get("size_label") else Spacer(min=0),
            ], spacing=6),
        ], spacing=20, fill_width=True)

        blocks: List[object] = [head]

        shots = self.screens.get(package_id, [])
        if shots:
            blocks.append(Scroll([
                HStack([
                    Image(path=path, width=330, height=200, radius=12)
                    for path in shots[:4]
                ], spacing=12)
            ], axes="horizontal", fill_width=True))
        elif item.get("demo_urls"):
            blocks.append(Label("Cargando capturas…", font="footnote",
                                color=TEXT_SECONDARY))

        blocks.append(Label("Descripción", font="title3", weight="semibold"))
        blocks.append(Label(str(item.get("description") or item.get("summary") or ""),
                            font="body", lines=20))

        meta_rows = [
            ("Versión", str(item.get("version") or "—")),
            ("Canal", str(item.get("channel") or "stable")),
            ("Tamaño", str(item.get("size_label") or "—")),
            ("Tipo", _type_label(item)),
            ("Fuente", str(item.get("repo_name") or item.get("repo") or "Pulsar Store")),
            ("Licencia", str(item.get("license") or "—")),
        ]
        if item.get("sha256"):
            meta_rows.append(("SHA-256", str(item["sha256"])[:16] + "…"))
        meta_rows.append(("Desarrollador", str(item.get("author") or "—")))
        blocks.append(VStack([
            HStack([
                Label(label, font="subheadline", color=TEXT_SECONDARY, width=110),
                Label(value, font="subheadline", lines=1),
                Spacer(),
            ], spacing=12)
            for label, value in meta_rows
        ], spacing=6))

        if installed:
            blocks.append(Button("Desinstalar", id=f"uninstall:{package_id}",
                                 role="destructive", radius=18))
        elif self.notice:
            blocks.append(Label(self.notice, font="footnote", color=TEXT_SECONDARY,
                                lines=3))

        return self.page_scroll(str(item.get("name") or package_id), blocks, back=True)

    # -- run ---------------------------------------------------------------
    def run(self) -> int:
        self.app.on("nav")(self._on_nav)
        self.app.on("search")(self._on_search)
        self.app.on("back")(self._on_back)
        self.app.on("src:url")(self._on_source_url)
        self.app.on("src:add")(lambda _value: self.add_source())
        self.app.on("see-all")(lambda _value: self._set_page("apps"))
        self.app.on("update-all")(lambda _value: self._update_all())

        threading.Thread(target=self.load, daemon=True).start()
        return self.app.run(self.view)

    def _on_nav(self, value) -> None:
        page = str(value or "")
        if page:
            self.page = page
            self.selected = ""
            self.notice = ""

    def _on_search(self, value) -> None:
        self.set_query(str(value or ""))

    def _on_back(self, _value) -> None:
        self.page = "apps"
        self.selected = ""

    def _on_source_url(self, value) -> None:
        self._source_url = str(value or "")

    def _set_page(self, page: str) -> None:
        self.page = page
        self.selected = ""

    def _update_all(self) -> None:
        for item in self.catalog:
            package_id = str(item.get("id", ""))
            if self.has_update(package_id):
                self.install_package(package_id)


def _flag(argv: list, name: str, default: str = "") -> str:
    """Read ``--name value`` from an argument list."""
    if name in argv:
        index = argv.index(name)
        if index + 1 < len(argv):
            return str(argv[index + 1])
    return default


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    package_id = _flag(argv, "--package") or _flag(argv, "--id")
    repo_url = _flag(argv, "--repo") or _flag(argv, "--source")
    install = "--install" in argv
    try:
        return PulsarStoreUI(package_id=package_id, repo_url=repo_url, install=install).run()
    except Exception as error:  # noqa: BLE001 - CLI reports it
        print(f"Pulsar Store failed to start: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
