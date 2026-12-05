import threading
from gi.repository import Gtk, GLib, Pango

from src.infrastructure.services.localization import _
from src.infrastructure.adapters.pulsar_store_adapter import PulsarStoreAdapter
from src.utils.system import create_app_icon_widget


class PulsarStoreWidget(Gtk.Box):
    """Pulsar Store catalog browser with an App Store-style app list.

    Navigation is intentionally category-free: one list of apps, each row with
    the same pill action button ("Obtener" / "Instalado" / "Actualizar").
    """

    def __init__(self, main_window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.main_window = main_window
        self.adapter = PulsarStoreAdapter()
        self.all_packages = []
        self.search_query = ""

        self.setup_ui()
        self.load_catalog_async()

    def setup_ui(self):
        self.set_margin_top(16)
        self.set_margin_bottom(16)
        self.set_margin_start(20)
        self.set_margin_end(20)

        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_lbl = Gtk.Label(label=_("Pulsar Store"), xalign=0)
        title_lbl.add_css_class("store-section-title")
        sub_lbl = Gtk.Label(
            label=_("Aplicaciones, extensiones y skills del ecosistema Pulsar OS"),
            xalign=0,
        )
        sub_lbl.add_css_class("subtitle-label")
        title_box.append(title_lbl)
        title_box.append(sub_lbl)
        title_box.set_hexpand(True)
        header_box.append(title_box)

        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh_btn.set_tooltip_text(_("Actualizar catálogo"))
        refresh_btn.add_css_class("flat")
        refresh_btn.connect("clicked", lambda b: self.load_catalog_async(force=True))
        header_box.append(refresh_btn)

        self.append(header_box)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text(_("Buscar en Pulsar Store…"))
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.append(self.search_entry)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.list_box.set_margin_top(8)
        self.list_box.set_margin_bottom(16)
        scrolled.set_child(self.list_box)
        self.append(scrolled)

        self.spinner_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.spinner_box.set_valign(Gtk.Align.CENTER)
        self.spinner_box.set_halign(Gtk.Align.CENTER)
        self.spinner = Gtk.Spinner()
        self.spinner.set_size_request(32, 32)
        status_lbl = Gtk.Label(label=_("Cargando catálogo de Pulsar Store…"))
        status_lbl.add_css_class("subtitle-label")
        self.spinner_box.append(self.spinner)
        self.spinner_box.append(status_lbl)
        self.spinner_box.set_visible(False)
        self.append(self.spinner_box)

    def _on_search_changed(self, entry):
        self.search_query = entry.get_text().strip().lower()
        self.render_packages()

    def load_catalog_async(self, force=False):
        self.spinner_box.set_visible(True)
        self.spinner.start()
        self.list_box.set_visible(False)

        def worker():
            pkgs = self.adapter._fetch_catalog(force=force)
            GLib.idle_add(self._on_catalog_loaded, pkgs)

        threading.Thread(target=worker, daemon=True).start()

    def _on_catalog_loaded(self, pkgs):
        self.spinner.stop()
        self.spinner_box.set_visible(False)
        self.list_box.set_visible(True)
        self.all_packages = pkgs or []
        self.render_packages()

    def render_packages(self):
        child = self.list_box.get_first_child()
        while child:
            next_child = child.get_next_sibling()
            self.list_box.remove(child)
            child = next_child

        filtered = []
        for pkg in self.all_packages:
            name = str(pkg.get("name", ""))
            description = str(pkg.get("summary") or pkg.get("description") or "")
            pkg_id = str(pkg.get("id", ""))
            if self.search_query and not any(
                self.search_query in value.lower()
                for value in (name, description, pkg_id)
            ):
                continue
            filtered.append(pkg)

        if not filtered:
            empty = Gtk.Label(label=_("No se han encontrado aplicaciones."))
            empty.add_css_class("title-label")
            empty.set_margin_top(48)
            self.list_box.append(empty)
            return

        for index, pkg in enumerate(filtered):
            self.list_box.append(self.create_package_row(pkg))
            if index < len(filtered) - 1:
                divider = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                divider.add_css_class("store-divider")
                self.list_box.append(divider)

    def create_package_row(self, pkg):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        row.add_css_class("store-app-row")
        row.set_margin_top(4)
        row.set_margin_bottom(4)

        pkg_id = str(pkg.get("id", ""))
        icon_img = create_app_icon_widget(
            pkg.get("icon_url", ""),
            size=56,
            fallback="system-software-install-symbolic",
            package_id=f"pulsar_{pkg_id}",
        )
        icon_img.add_css_class("app-card-icon")
        row.append(icon_img)

        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        info_box.set_hexpand(True)
        info_box.set_valign(Gtk.Align.CENTER)

        name_lbl = Gtk.Label(label=pkg.get("name", pkg_id), xalign=0)
        name_lbl.add_css_class("app-card-title")
        name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info_box.append(name_lbl)

        summary = str(pkg.get("summary") or pkg.get("description") or "")
        desc_lbl = Gtk.Label(label=summary, xalign=0)
        desc_lbl.add_css_class("subtitle-label")
        desc_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        desc_lbl.set_lines(1)
        info_box.append(desc_lbl)

        metadata = pkg.get("author") or "Pulsar"
        version = pkg.get("version", "")
        meta_lbl = Gtk.Label(
            label=f"{metadata} · {version}" if version else str(metadata),
            xalign=0,
        )
        meta_lbl.add_css_class("subtitle-label")
        meta_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info_box.append(meta_lbl)

        row.append(info_box)

        is_installed = self.adapter.is_package_installed(pkg_id)
        if is_installed:
            install_btn = Gtk.Button(label=_("Instalado"))
            install_btn.add_css_class("app-card-button-secondary")
            install_btn.connect(
                "clicked",
                lambda b, p=pkg: self.main_window.show_package_details(
                    f"pulsar:{p.get('id')}", is_local=False
                ),
            )
        else:
            install_btn = Gtk.Button(label=_("Obtener"))
            install_btn.add_css_class("app-card-button")
            install_btn.connect("clicked", self._on_install_clicked, pkg)
        install_btn.set_valign(Gtk.Align.CENTER)
        row.append(install_btn)

        gesture = Gtk.GestureClick()
        gesture.connect(
            "released",
            lambda g, n, x, y, p=pkg: self.main_window.show_package_details(
                f"pulsar:{p.get('id')}", is_local=False
            ),
        )
        row.add_controller(gesture)

        return row

    def _on_install_clicked(self, button, pkg):
        pkg_id = pkg.get("id", "")
        self.main_window.file_path = f"pulsar:{pkg_id}"
        self.main_window.on_install_clicked(None)
