import os
import re
import hashlib
import threading
from gi.repository import Gtk, Adw, GLib, Gdk, Pango
from src.infrastructure.services.localization import _

def _insert_formatted_line(buffer: Gtk.TextBuffer, text: str):
    if not text:
        return
    # Tokenize by bold **...**, inline code `...`, and italics *...*
    pattern = re.compile(r'(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)')
    parts = pattern.split(text)
    for part in parts:
        if not part:
            continue
        end_iter = buffer.get_end_iter()
        if part.startswith('**') and part.endswith('**') and len(part) >= 4:
            buffer.insert_with_tags_by_name(end_iter, part[2:-2], "bold")
        elif part.startswith('`') and part.endswith('`') and len(part) >= 2:
            buffer.insert_with_tags_by_name(end_iter, part[1:-1], "code")
        elif part.startswith('*') and part.endswith('*') and len(part) >= 2:
            buffer.insert_with_tags_by_name(end_iter, part[1:-1], "italic")
        else:
            buffer.insert(end_iter, part)

def set_markdown_buffer(buffer: Gtk.TextBuffer, md_text: str):
    """Parses Markdown text and renders it with styled Gtk.TextBuffer tags."""
    buffer.set_text("")
    if not md_text:
        return

    tag_table = buffer.get_tag_table()
    if not tag_table.lookup("h1"):
        buffer.create_tag("h1", weight=Pango.Weight.BOLD, scale=1.25)
    if not tag_table.lookup("h2"):
        buffer.create_tag("h2", weight=Pango.Weight.BOLD, scale=1.12)
    if not tag_table.lookup("bold"):
        buffer.create_tag("bold", weight=Pango.Weight.BOLD)
    if not tag_table.lookup("italic"):
        buffer.create_tag("italic", style=Pango.Style.ITALIC)
    if not tag_table.lookup("code"):
        buffer.create_tag("code", family="monospace")
    if not tag_table.lookup("code_block"):
        buffer.create_tag("code_block", family="monospace", left_margin=16, right_margin=16)

    lines = md_text.splitlines()
    in_code_block = False
    
    for i, line in enumerate(lines):
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            continue

        if in_code_block:
            end_iter = buffer.get_end_iter()
            buffer.insert_with_tags_by_name(end_iter, line, "code_block")
        elif line.startswith("# "):
            end_iter = buffer.get_end_iter()
            buffer.insert_with_tags_by_name(end_iter, line[2:].strip(), "h1")
        elif line.startswith("## ") or line.startswith("### "):
            header_text = re.sub(r'^#{2,6}\s*', '', line).strip()
            end_iter = buffer.get_end_iter()
            buffer.insert_with_tags_by_name(end_iter, header_text, "h2")
        elif line.strip().startswith("- ") or line.strip().startswith("* "):
            bullet_text = "• " + line.strip()[2:]
            _insert_formatted_line(buffer, bullet_text)
        else:
            _insert_formatted_line(buffer, line)
            
        if i < len(lines) - 1:
            end_iter = buffer.get_end_iter()
            buffer.insert(end_iter, "\n")

def get_deterministic_reviews(app_id, app_name):
    # Deterministic rating between 4.1 and 4.9
    h = int(hashlib.md5(app_id.encode('utf-8')).hexdigest(), 16)
    rating = 4.0 + (h % 10) / 10.0
    if rating > 5.0: rating = 5.0
    elif rating < 3.5: rating = 4.2
    
    # Review templates in Spanish
    comments = [
        ("Jaime G.", 5, "Excelente rendimiento y diseño. Esencial en mi día a día."),
        ("María S.", 4, "Funciona muy bien en Linux. Muy estable y recomendada."),
        ("Carlos R.", 5, "Instalación limpia y rápida. Sin problemas."),
        ("Ana M.", 4, "Muy buena aplicación, cumple perfectamente con su función."),
        ("Lucas B.", 5, "De las mejores aplicaciones que he probado últimamente. Imprescindible."),
        ("Laura T.", 4, "Interfaz limpia y muy intuitiva. Me encanta.")
    ]
    
    reviews = []
    num_comments = len(comments)
    for idx in range(3):
        comment_idx = (h + idx) % num_comments
        reviewer, stars, text = comments[comment_idx]
        reviews.append({
            'author': reviewer,
            'rating': stars,
            'text': text
        })
        
    ratings_count = 100 + (h % 9400)
    return rating, ratings_count, reviews


def clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = re.sub(r'<li>\s*', '• ', raw_html)
    text = re.sub(r'</p>|<br\s*/?>', '\n\n', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"').replace('&apos;', "'")
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()

class PackageDetailsWidget(Gtk.Box):
    def __init__(self, parent_window, info, on_install_callback, on_uninstall_callback, back_callback):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.parent_window = parent_window
        self.on_install_callback = on_install_callback
        self.on_uninstall_callback = on_uninstall_callback
        import gi
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf

        valid_screenshots = []
        for path in info.get('cached_screenshots', []):
            if path and os.path.exists(path):
                try:
                    pix = GdkPixbuf.Pixbuf.new_from_file(path)
                    if pix and pix.get_width() >= 32 and pix.get_height() >= 16:
                        valid_screenshots.append(path)
                except Exception:
                    valid_screenshots.append(path)
        self.cached_screenshots = valid_screenshots
        self.add_css_class("main-window")
        
        # Scrolled window directly as content
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_propagate_natural_height(True)
        self.append(scrolled)
        
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        main_box.set_margin_top(20)
        main_box.set_margin_bottom(20)
        main_box.set_margin_start(20)
        main_box.set_margin_end(20)
        scrolled.set_child(main_box)

        # 1. Header Card (Icon + Title + Version + Developer on Left, Button on Right)
        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        header_box.set_hexpand(True)
        
        info_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        info_box.set_hexpand(True)
        header_box.append(info_box)
        
        # Icon (supports local files, SVG, GIF, PNG, cached icons, and symbolic names)
        from src.utils.system import create_app_icon_widget
        icon_path = info.get('icon', '')
        icon_image = create_app_icon_widget(icon_path, size=96, fallback="system-software-install-symbolic", package_id=info.get('name', 'app'))
        icon_image.set_halign(Gtk.Align.START)
        icon_image.set_valign(Gtk.Align.CENTER)
        info_box.append(icon_image)

        
        # Text block
        text_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        text_vbox.set_valign(Gtk.Align.CENTER)
        info_box.append(text_vbox)
        
        title_label = Gtk.Label(label=info.get('name', ''), xalign=0)
        title_label.add_css_class("title-label")
        title_label.set_wrap(True)
        title_label.set_max_width_chars(30)
        text_vbox.append(title_label)
        
        version_label = Gtk.Label(label=info.get('version', ''), xalign=0)
        version_label.add_css_class("subtitle-label")
        text_vbox.append(version_label)
        
        developer = info.get('developer', '')
        if developer:
            dev_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            dev_box.set_halign(Gtk.Align.START)
            
            dev_label = Gtk.Label(label=developer, xalign=0)
            dev_label.add_css_class("subtitle-label")
            dev_box.append(dev_label)
            
            if info.get('verified'):
                verified_icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
                verified_icon.set_tooltip_text(_("Autor verificado"))
                verified_icon.add_css_class("verified-icon")
                dev_box.append(verified_icon)
                
            text_vbox.append(dev_box)
            
        if info.get('source') in ['gnome-ext', 'gnome-extension', 'gnome_extension'] or info.get('uuid'):
            is_comp = info.get('is_shell_compatible', True)
            c_badge_text = info.get('shell_compat_badge', 'GNOME 50')
            c_tooltip = info.get('shell_compat_tooltip', '')
            
            badge_h = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            badge_h.set_halign(Gtk.Align.START)
            
            c_tag = Gtk.Label(label=c_badge_text)
            c_tag.add_css_class("badge")
            c_tag.add_css_class("badge-success" if is_comp else "badge-warning")
            if c_tooltip:
                c_tag.set_tooltip_text(c_tooltip)
            badge_h.append(c_tag)
            
            msg_lbl = Gtk.Label(label=_("Compatible con tu versión de GNOME") if is_comp else _("Versión no verificada para tu GNOME"), xalign=0)
            msg_lbl.add_css_class("subtitle-label")
            badge_h.append(msg_lbl)
            
            text_vbox.append(badge_h)

        # Button box (Right-aligned)
        btn_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        btn_box.set_valign(Gtk.Align.CENTER)
        
        self.is_installed = info.get('is_installed', False)
        if self.is_installed:
            self.install_btn = Gtk.Button(label=_("Desinstalar"))
            self.install_btn.add_css_class("destructive-action")
            self.install_btn.connect("clicked", self.on_uninstall_clicked)
        else:
            self.install_btn = Gtk.Button(label=_("Obtener"))
            self.install_btn.add_css_class("suggested-action")
            self.install_btn.connect("clicked", self.on_install_clicked)
            
        self.install_btn.add_css_class("app-card-button")
        btn_box.append(self.install_btn)
        header_box.append(btn_box)
        
        main_box.append(header_box)

        # 1.5 Metadata Row Container (homogeneous layout spanning full width)
        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        meta_row.add_css_class("meta-row-container")
        meta_row.set_hexpand(True)
        meta_row.set_homogeneous(True)
        meta_row.set_halign(Gtk.Align.FILL)
        
        def add_meta_col(content, label_text):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            col.add_css_class("meta-column")
            col.set_valign(Gtk.Align.CENTER)
            col.set_halign(Gtk.Align.CENTER)
            
            val_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            val_box.add_css_class("meta-value-box")
            val_box.set_halign(Gtk.Align.CENTER)
            val_box.set_valign(Gtk.Align.CENTER)
            
            if isinstance(content, Gtk.Widget):
                val_box.append(content)
            elif isinstance(content, str):
                lbl = Gtk.Label(label=content)
                lbl.add_css_class("meta-value-text")
                val_box.append(lbl)
                
            col.append(val_box)
            
            label_sub = Gtk.Label(label=label_text)
            label_sub.add_css_class("meta-column-label")
            label_sub.set_wrap(True)
            label_sub.set_justify(Gtk.Justification.CENTER)
            col.append(label_sub)
            
            meta_row.append(col)
            
        source = info.get('source', '')
        size_val = info.get('size', '')
        
        # 1. Formato
        if source == 'pulsar' and info.get('pulsar_type'):
            source_format = str(info['pulsar_type']).upper()
        else:
            source_format = source.upper() if source else _("NATIVO")
        format_lbl = Gtk.Label(label=source_format)
        format_lbl.add_css_class("meta-value-text")
        add_meta_col(format_lbl, _("Formato"))
        
        # 2. Compatibilidad GNOME Shell (para extensiones)
        if source in ['gnome-ext', 'gnome-extension', 'gnome_extension'] or info.get('uuid'):
            is_comp = info.get('is_shell_compatible', True)
            compat_badge = info.get('shell_compat_badge', 'GNOME 50')
            compat_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            compat_box.set_halign(Gtk.Align.CENTER)
            compat_box.set_valign(Gtk.Align.CENTER)
            c_ico = Gtk.Image.new_from_icon_name("emblem-ok-symbolic" if is_comp else "dialog-warning-symbolic")
            c_ico.set_pixel_size(18)
            c_ico.add_css_class("verified-icon" if is_comp else "badge-warning")
            compat_box.append(c_ico)
            c_lbl = Gtk.Label(label=compat_badge)
            c_lbl.add_css_class("meta-value-text")
            if not is_comp:
                c_lbl.add_css_class("badge-warning")
            compat_box.append(c_lbl)
            if info.get('shell_compat_tooltip'):
                compat_box.set_tooltip_text(info.get('shell_compat_tooltip'))
            add_meta_col(compat_box, _("Compatibilidad"))
        
        # 3. Descargas (GNOME Extension downloads / App installs)
        dls = info.get('downloads')
        if dls:
            try:
                dls_int = int(dls)
                dls_formatted = f"{dls_int:,}".replace(",", ".")
            except Exception:
                dls_formatted = str(dls)
            dls_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            dls_box.set_halign(Gtk.Align.CENTER)
            dls_box.set_valign(Gtk.Align.CENTER)
            dls_icon = Gtk.Image.new_from_icon_name("folder-download-symbolic")
            dls_icon.set_pixel_size(18)
            dls_box.append(dls_icon)
            dls_lbl = Gtk.Label(label=dls_formatted)
            dls_lbl.add_css_class("meta-value-text")
            dls_box.append(dls_lbl)
            add_meta_col(dls_box, _("Descargas"))

        # 4. Puntuación de Seguridad OpenCode (Pulsar Store / Auditoría)
        sec_score = info.get('security_score')
        if sec_score and sec_score != 'N/A':
            sec_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            sec_box.set_halign(Gtk.Align.CENTER)
            sec_box.set_valign(Gtk.Align.CENTER)
            sec_icon = Gtk.Image.new_from_icon_name("security-high-symbolic")
            sec_icon.set_pixel_size(18)
            sec_box.append(sec_icon)
            sec_lbl = Gtk.Label(label=f"{sec_score}/100")
            sec_lbl.add_css_class("meta-value-text")
            sec_box.append(sec_lbl)
            add_meta_col(sec_box, _("Seguridad"))

        # 5. Tamaño
        if size_val and size_val != 'N/A':
            size_lbl = Gtk.Label(label=size_val)
            size_lbl.add_css_class("meta-value-text")
            add_meta_col(size_lbl, _("Tamaño"))
            
        # 6. Desarrollador
        dev_name = info.get('developer', '')
        if dev_name and dev_name != 'N/A' and not (source in ['gnome-ext', 'gnome-extension', 'gnome_extension']):
            if len(dev_name) > 15:
                dev_name = dev_name[:15] + "..."
            dev_lbl = Gtk.Label(label=dev_name)
            dev_lbl.add_css_class("meta-value-text")
            add_meta_col(dev_lbl, _("Desarrollador"))
            
        # 7. Verificado
        if info.get('verified') and not (source in ['gnome-ext', 'gnome-extension', 'gnome_extension']):
            img_ver = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
            img_ver.set_pixel_size(20)
            img_ver.set_halign(Gtk.Align.CENTER)
            img_ver.set_valign(Gtk.Align.CENTER)
            img_ver.add_css_class("verified-icon")
            add_meta_col(img_ver, _("Verificado"))
            
        if meta_row.get_first_child():
            main_box.append(meta_row)

        # 2. Screenshots / Demo Image Section (Supports PNG, JPG, SVG, GIF, WebP)
        if self.cached_screenshots:
            screenshots_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            screenshots_card.add_css_class("card")
            
            screenshots_title = Gtk.Label(label=_("Capturas de pantalla y demo"), xalign=0)
            screenshots_title.add_css_class("title-label")
            screenshots_card.append(screenshots_title)
            
            scrolled_shots = Gtk.ScrolledWindow()
            scrolled_shots.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
            scrolled_shots.set_min_content_height(340)
            
            shots_hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            shots_hbox.set_halign(Gtk.Align.START)
            scrolled_shots.set_child(shots_hbox)

            for path in self.cached_screenshots:
                if os.path.exists(path):
                    widget = None
                    try:
                        pic = Gtk.Picture.new_for_filename(path)
                        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
                        pic.set_can_shrink(True)
                        pic.set_size_request(560, 315)
                        pic.set_halign(Gtk.Align.START)
                        pic.add_css_class("screenshot-image")
                        widget = pic
                    except Exception:
                        try:
                            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 560, 315, True)
                            tex = Gdk.Texture.new_for_pixbuf(pix)
                            img = Gtk.Image.new_from_paintable(tex)
                            img.set_size_request(560, 315)
                            img.set_halign(Gtk.Align.START)
                            img.add_css_class("screenshot-image")
                            widget = img
                        except Exception:
                            pass
                    
                    if widget:
                        click_gesture = Gtk.GestureClick()
                        click_gesture.connect("released", lambda gesture, n_press, x, y, p=path: self.on_screenshot_clicked(p))
                        widget.add_controller(click_gesture)
                        
                        img_box = Gtk.Box()
                        img_box.set_halign(Gtk.Align.START)
                        img_box.add_css_class("screenshot-container")
                        img_box.append(widget)
                        shots_hbox.append(img_box)
                    
            screenshots_card.append(scrolled_shots)
            main_box.append(screenshots_card)

        # 3. Description Card
        desc_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        desc_section.add_css_class("card")
        
        desc_title = Gtk.Label(label=_("Información"), xalign=0)
        desc_title.add_css_class("title-label")
        desc_section.append(desc_title)
        
        desc_text = Gtk.Label(label=clean_html(info.get('description', '')), xalign=0)
        desc_text.add_css_class("card-body-text")
        desc_text.set_wrap(True)
        desc_text.set_max_width_chars(60)
        desc_section.append(desc_text)
        
        main_box.append(desc_section)

        # 3.3 OpenCode Security Audit Report Section (Pulsar Store packages)
        sec_report = info.get('security_report', {}) or {}
        sec_summary = info.get('security_summary', '') or sec_report.get('summary', '')
        if sec_summary or (sec_report and sec_report.get('score')):
            audit_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            audit_card.add_css_class("card")
            
            # Header
            audit_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            audit_icon = Gtk.Image.new_from_icon_name("security-high-symbolic")
            audit_icon.set_pixel_size(24)
            audit_header.append(audit_icon)
            
            title_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            title_vbox.set_hexpand(True)
            audit_title = Gtk.Label(label=_("Informe de Auditoría OpenCode"), xalign=0)
            audit_title.add_css_class("title-label")
            title_vbox.append(audit_title)
            
            auditor_lbl = Gtk.Label(label=info.get('security_auditor') or sec_report.get('audited_by', 'OpenCode AI'), xalign=0)
            auditor_lbl.add_css_class("subtitle-label")
            title_vbox.append(auditor_lbl)
            audit_header.append(title_vbox)
            
            # Clean metadata summary (no loud colored badges)
            score_val = info.get('security_score') or sec_report.get('score', '')
            vt_det = info.get('virustotal_detections') if 'virustotal_detections' in info else sec_report.get('virustotal_detections', 0)
            summary_parts = []
            if score_val and score_val != 'N/A':
                summary_parts.append(f"{score_val}/100")
            if vt_det is not None:
                summary_parts.append(_("0 detecciones VT") if vt_det == 0 else _("{} detecciones VT").format(vt_det))
            if summary_parts:
                meta_lbl = Gtk.Label(label=" · ".join(summary_parts))
                meta_lbl.add_css_class("badge")
                meta_lbl.add_css_class("badge-generic")
                audit_header.append(meta_lbl)
            
            audit_card.append(audit_header)
            
            # Summary / Report formatted in Markdown
            if sec_summary:
                report_scroll = Gtk.ScrolledWindow()
                report_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                report_scroll.set_propagate_natural_height(True)
                report_scroll.set_min_content_height(220)
                report_scroll.set_max_content_height(600)
                
                report_view = Gtk.TextView()
                report_view.set_editable(False)
                report_view.set_cursor_visible(False)
                report_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
                report_view.add_css_class("readme-view")
                set_markdown_buffer(report_view.get_buffer(), sec_summary)
                report_scroll.set_child(report_view)
                audit_card.append(report_scroll)
                
            main_box.append(audit_card)

        # 3.5 README Section (for Pulsar Store packages, formatted with Markdown)
        readme_url = info.get('readme_url', '')
        if readme_url and info.get('source') == 'pulsar':
            readme_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            readme_card.add_css_class("card")
            
            readme_title = Gtk.Label(label=_("README"), xalign=0)
            readme_title.add_css_class("title-label")
            readme_card.append(readme_title)
            
            readme_scroll = Gtk.ScrolledWindow()
            readme_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            readme_scroll.set_min_content_height(200)
            readme_scroll.set_max_content_height(400)
            
            readme_view = Gtk.TextView()
            readme_view.set_editable(False)
            readme_view.set_cursor_visible(False)
            readme_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            readme_view.add_css_class("readme-view")
            readme_view.get_buffer().set_text(_("Cargando README..."))
            readme_scroll.set_child(readme_view)
            readme_card.append(readme_scroll)
            
            main_box.append(readme_card)
            
            # Fetch README in background thread and format as Markdown
            def _fetch_readme():
                try:
                    import requests
                    r = requests.get(readme_url, timeout=10)
                    if r.status_code == 200:
                        md = r.text
                        GLib.idle_add(set_markdown_buffer, readme_view.get_buffer(), md)
                except Exception as e:
                    GLib.idle_add(readme_view.get_buffer().set_text, f"Error loading README: {e}")
            
            threading.Thread(target=_fetch_readme, daemon=True).start()

        # 4. Technical Details Card
        details_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        details_card.add_css_class("card")
        
        details_title = Gtk.Label(label=_("Detalles técnicos"), xalign=0)
        details_title.add_css_class("title-label")
        details_card.append(details_title)
        
        details_grid = Gtk.Grid()
        details_grid.set_column_spacing(24)
        details_grid.set_row_spacing(10)
        
        # Package size
        k_size = Gtk.Label(label=_("Tamaño instalado"), xalign=1)
        k_size.add_css_class("details-key-label")
        v_size = Gtk.Label(label=info.get('size', 'N/A'), xalign=0)
        v_size.add_css_class("details-val-label")
        details_grid.attach(k_size, 0, 0, 1, 1)
        details_grid.attach(v_size, 1, 0, 1, 1)
        
        # Package format
        ext = "N/A"
        if 'ext' in info: ext = info['ext']
        if info.get('source') in ['flatpak', 'snap', 'aur', 'brew']:
            ext = info['source']
        k_fmt = Gtk.Label(label=_("Formato"), xalign=1)
        k_fmt.add_css_class("details-key-label")
        v_fmt = Gtk.Label(label=ext.upper(), xalign=0)
        v_fmt.add_css_class("details-val-label")
        details_grid.attach(k_fmt, 0, 1, 1, 1)
        details_grid.attach(v_fmt, 1, 1, 1, 1)

        # Dependencies
        deps = info.get('dependencies', [])
        if deps:
            if isinstance(deps, list):
                display_deps = ", ".join(deps[:15])
                if len(deps) > 15:
                    display_deps += f" ... y {len(deps) - 15} más"
            else:
                display_deps = str(deps)
        else:
            display_deps = _("Ninguna")
            
        k_deps = Gtk.Label(label=_("Dependencias"), xalign=1)
        k_deps.add_css_class("details-key-label")
        deps_label = Gtk.Label(label=display_deps, xalign=0)
        deps_label.add_css_class("details-val-label")
        deps_label.set_wrap(True)
        deps_label.set_max_width_chars(45)
        
        details_grid.attach(k_deps, 0, 2, 1, 1)
        details_grid.attach(deps_label, 1, 2, 1, 1)
        
        details_card.append(details_grid)
        main_box.append(details_card)

        # 5. PKGBUILD Section (only for AUR packages, shown before installing)
        pkgbuild = info.get('pkgbuild', '')
        if info.get('source') == 'aur' and pkgbuild:
            pkgbuild_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            pkgbuild_card.add_css_class("card")
            
            pkgbuild_title = Gtk.Label(label=_("PKGBUILD"), xalign=0)
            pkgbuild_title.add_css_class("title-label")
            pkgbuild_card.append(pkgbuild_title)
            
            pkgbuild_warn = Gtk.Label(label=_("Este paquete se compila desde el AUR. Revisa el PKGBUILD antes de instalarlo: cualquier archivo se ejecuta con tus permisos."), xalign=0)
            pkgbuild_warn.add_css_class("subtitle-label")
            pkgbuild_warn.set_wrap(True)
            pkgbuild_card.append(pkgbuild_warn)
            
            pkgbuild_scroll = Gtk.ScrolledWindow()
            pkgbuild_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            pkgbuild_scroll.set_min_content_height(200)
            pkgbuild_scroll.set_max_content_height(300)
            
            pkgbuild_view = Gtk.TextView()
            pkgbuild_view.set_editable(False)
            pkgbuild_view.set_cursor_visible(False)
            pkgbuild_view.set_wrap_mode(Gtk.WrapMode.NONE)
            pkgbuild_view.add_css_class("pkgbuild-view")
            pkgbuild_view.get_buffer().set_text(pkgbuild)
            pkgbuild_scroll.set_child(pkgbuild_view)
            pkgbuild_card.append(pkgbuild_scroll)

            # English: Send the PKGBUILD to Google AI Mode to have it reviewed
            # Español: Enviar el PKGBUILD a Google AI Mode para que lo analice
            pkgbuild_ai_btn = Gtk.Button(label=_("Analizar PKGBUILD con IA"))
            pkgbuild_ai_btn.add_css_class("suggested-action")
            pkgbuild_ai_btn.set_halign(Gtk.Align.START)
            pkgbuild_ai_btn.connect("clicked", lambda b, p=pkgbuild, n=info.get('name', ''): self.on_analyze_pkgbuild_clicked(n, p))
            pkgbuild_card.append(pkgbuild_ai_btn)
            
            main_box.append(pkgbuild_card)

        # 6. Flatpak Plugins / Addons Section
        self._append_flatpak_plugins(main_box, info.get('plugins') or [])

    def on_analyze_pkgbuild_clicked(self, package_name, pkgbuild):
        """Abre el PKGBUILD en Google AI Mode para analizarlo antes de instalar."""
        from src.utils.system import analyze_pkgbuild_with_ai

        if analyze_pkgbuild_with_ai(pkgbuild, package_name):
            message = _("PKGBUILD enviado a Google AI Mode")
        else:
            message = _("No se pudo abrir Google AI Mode en el navegador")

        try:
            self.parent_window.status_label.set_text(message)
        except Exception:
            pass

    def _append_flatpak_plugins(self, main_box, plugins):
        """Muestra la lista de plugins/extensiones disponibles para una app Flatpak."""
        if not plugins:
            return

        plugins_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        plugins_card.add_css_class("card")

        plugins_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        plugins_icon = Gtk.Image.new_from_icon_name("application-x-addon-symbolic")
        plugins_icon.set_pixel_size(24)
        plugins_header.append(plugins_icon)

        plugins_title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        plugins_title_box.set_hexpand(True)

        plugins_title = Gtk.Label(label=_("Plugins y extensiones"), xalign=0)
        plugins_title.add_css_class("title-label")
        plugins_title_box.append(plugins_title)

        plugins_count = Gtk.Label(label=_("{} disponibles para esta aplicación").format(len(plugins)), xalign=0)
        plugins_count.add_css_class("subtitle-label")
        plugins_title_box.append(plugins_count)

        plugins_header.append(plugins_title_box)
        plugins_card.append(plugins_header)

        from src.utils.system import create_app_icon_widget

        plugins_grid = Gtk.Grid()
        plugins_grid.set_column_spacing(16)
        plugins_grid.set_row_spacing(10)
        plugins_grid.set_column_homogeneous(True)

        for index, plugin in enumerate(plugins[:24]):
            if not isinstance(plugin, dict):
                continue

            row = index // 2
            col = index % 2

            plugin_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            plugin_box.set_hexpand(True)

            icon_widget = create_app_icon_widget(
                plugin.get('icon', ''),
                size=40,
                fallback="application-x-addon-symbolic",
                package_id=plugin.get('id', 'plugin'),
            )
            plugin_box.append(icon_widget)

            plugin_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            plugin_text.set_hexpand(True)

            plugin_name = Gtk.Label(label=plugin.get('name') or plugin.get('id', ''), xalign=0)
            plugin_name.set_ellipsize(Pango.EllipsizeMode.END)
            plugin_name.set_max_width_chars(30)
            plugin_text.append(plugin_name)

            summary = plugin.get('summary', '')
            if summary:
                plugin_summary = Gtk.Label(label=summary, xalign=0)
                plugin_summary.add_css_class("subtitle-label")
                plugin_summary.set_ellipsize(Pango.EllipsizeMode.END)
                plugin_summary.set_max_width_chars(40)
                plugin_summary.set_tooltip_text(summary)
                plugin_text.append(plugin_summary)

            plugin_box.append(plugin_text)

            # English: Button to install the plugin, or to reinstall it when
            # it is already installed on the system
            # Español: Botón para instalar el plugin, o para reinstalarlo
            # cuando ya está instalado en el sistema
            is_installed = bool(plugin.get('installed'))
            plugin_button = Gtk.Button()
            plugin_button.add_css_class("flat")
            plugin_button.set_valign(Gtk.Align.CENTER)
            plugin_button.set_tooltip_text(
                _("Reinstalar el plugin {}").format(plugin.get('name') or plugin.get('id', ''))
                if is_installed else
                _("Instalar el plugin {}").format(plugin.get('name') or plugin.get('id', ''))
            )
            if is_installed:
                plugin_button.set_icon_name("view-refresh-symbolic")
            else:
                plugin_button.set_icon_name("system-software-install-symbolic")
            plugin_button.connect(
                "clicked",
                lambda b, pid=plugin.get('id', ''), pname=plugin.get('name') or plugin.get('id', ''):
                    self.on_plugin_install_clicked(pid, pname)
            )
            plugin_box.append(plugin_button)

            plugins_grid.attach(plugin_box, col, row, 1, 1)

        plugins_card.append(plugins_grid)
        main_box.append(plugins_card)

    def on_plugin_install_clicked(self, app_id, name=""):
        """Instala o reinstala un plugin de Flatpak.

        English: Installs or reinstalls a Flatpak plugin. The work is done by
        the main window so the progress shows up in the bottom bar.
        Español: Instala o reinstala un plugin de Flatpak. Lo hace la ventana
        principal para que el progreso aparezca en la barra inferior.
        """
        if not app_id:
            return
        parent = getattr(self, 'parent_window', None)
        if parent is not None and hasattr(parent, 'install_flatpak_plugin'):
            parent.install_flatpak_plugin(app_id, name)
            return
        try:
            self.parent_window.status_label.set_text(_("Instalando plugin {}...").format(name or app_id))
        except Exception:
            pass

    def on_install_clicked(self, button):
        self.on_install_callback()

    def on_uninstall_clicked(self, button):
        self.on_uninstall_callback()

    def on_screenshot_clicked(self, path):
        if not self.cached_screenshots:
            return
            
        try:
            current_index = self.cached_screenshots.index(path)
        except ValueError:
            current_index = 0
            
        dialog = Gtk.Window(transient_for=self.get_root(), modal=True)
        dialog.set_title(_("Captura de pantalla"))
        dialog.set_default_size(960, 540)
        dialog.add_css_class("screenshot-viewer-window")
        
        # We will use an overlay
        overlay = Gtk.Overlay()
        overlay.set_hexpand(True)
        overlay.set_vexpand(True)
        
        # Image widget
        img = Gtk.Picture()
        img.set_content_fit(Gtk.ContentFit.CONTAIN)
        img.set_hexpand(True)
        img.set_vexpand(True)
        overlay.set_child(img)
        
        def update_image(index):
            nonlocal current_index
            current_index = index
            # Check bounds
            if current_index < 0:
                current_index = len(self.cached_screenshots) - 1
            elif current_index >= len(self.cached_screenshots):
                current_index = 0
                
            img.set_filename(self.cached_screenshots[current_index])
            
        update_image(current_index)
        
        # Navigation buttons overlay
        # Left button
        prev_btn = Gtk.Button()
        prev_btn.set_icon_name("go-previous-symbolic")
        prev_btn.add_css_class("screenshot-nav-btn")
        prev_btn.add_css_class("screenshot-nav-left")
        prev_btn.set_size_request(48, 48)
        prev_btn.set_halign(Gtk.Align.START)
        prev_btn.set_valign(Gtk.Align.CENTER)
        prev_btn.connect("clicked", lambda b: update_image(current_index - 1))
        overlay.add_overlay(prev_btn)
        
        # Right button
        next_btn = Gtk.Button()
        next_btn.set_icon_name("go-next-symbolic")
        next_btn.add_css_class("screenshot-nav-btn")
        next_btn.add_css_class("screenshot-nav-right")
        next_btn.set_size_request(48, 48)
        next_btn.set_halign(Gtk.Align.END)
        next_btn.set_valign(Gtk.Align.CENTER)
        next_btn.connect("clicked", lambda b: update_image(current_index + 1))
        overlay.add_overlay(next_btn)
        
        dialog.set_child(overlay)
        dialog.present()
