// Local packages: files already downloaded (deb, rpm, pacman, AppImage, flatpak, snap) and web apps (PWA).
#include "icons.hpp"
#include "jsonw.hpp"
#include "page.hpp"

#include <cstdio>
#include <ctime>
#include <filesystem>

using namespace uikit;

namespace ai {

namespace {

std::string humanSize(double bytes) {
    const char* units[] = {"B", "KB", "MB", "GB"};
    int u = 0;
    while (bytes >= 1024.0 && u < 3) { bytes /= 1024.0; ++u; }
    char buf[32];
    std::snprintf(buf, sizeof buf, u == 0 ? "%.0f %s" : "%.1f %s", bytes, units[u]);
    return buf;
}

std::string humanDate(long t) {
    char buf[48];
    const std::time_t tt = static_cast<std::time_t>(t);
    std::tm tm{};
    localtime_r(&tt, &tm);
    std::strftime(buf, sizeof buf, "%x", &tm);
    return buf;
}

std::string kindLabel(const std::string& k) {
    if (k == "deb") return "DEB";
    if (k == "rpm") return "RPM";
    if (k == "pacman") return "Pacman";
    if (k == "appimage") return "AppImage";
    if (k == "flatpak") return "Flatpak";
    if (k == "snap") return "Snap";
    return k;
}

// kind used by the icon resolver for the generic fallback of each file type
std::string iconKind(const std::string& k) {
    if (k == "flatpak" || k == "snap" || k == "appimage") return k;
    return "system";
}

class LocalPageImpl : public Page {
public:
    explicit LocalPageImpl(Context& ctx) : c(ctx) {
        auto select = Button(Icon::Folder, "Select file…").style(ButtonStyle::Prominent).onClick([this] {
            c.app->openFiles({FileFilter{uikit::i18n::tr("Packages"), "deb;rpm;zst;xz;gz;pacman;appimage;AppImage;flatpakref;flatpak;snap"}}, false,
                             [this](std::vector<std::string> files) {
                                 if (!files.empty()) c.openDetails(files[0], true);
                             }, c.window);
        });
        auto refresh = Button(Icon::Repeat, "Refresh").onClick([this] { scan(); });
        auto pick = ui::section("Install a package file",
                                {FormRow(VStack({Label("Install .deb, .rpm, .pkg.tar.zst, AppImage, Flatpak or Snap files. You can also drop a file on this window.")
                                                     .secondary().lineLimit(0),
                                                 HStack({select, Spacer()}).spacing(8)}).spacing(8))});

        url = TextField("https://example.com");
        url.onSubmit([this](const std::string&) { createPwa(); });
        auto pwaBtn = Button(Icon::Globe, "Create PWA…").style(ButtonStyle::Prominent).onClick([this] { createPwa(); });
        auto pwa = ui::section("Web apps (PWA)",
                               {FormRow(VStack({Label("Turn a website into an app with its own window and icon.").secondary().lineLimit(0),
                                                HStack({url.flex(1), pwaBtn}).spacing(8).align(Alignment::Center)}).spacing(8))});

        downloads = VStack({}).spacing(8);
        header = HStack({Label("Downloaded packages").font(TextStyle::Headline), Spacer(), refresh}).align(Alignment::Center);
        root = ui::page({pick, pwa, header, downloads}, nullptr);
    }

    Element view() override { return root; }
    void onShow() override { scan(); }

private:
    void createPwa() {
        std::string u = ui::trim(url->text());
        showPwaDialog(c, u);
    }

    void scan() {
        downloads.clear();
        downloads.add(loadingState(uikit::i18n::tr("Looking for downloaded packages…")));
        const long gen = ++m_gen;
        c.backend->call("local.scan", "{}", [this, gen](bool ok, const Json& d, const std::string&) {
            if (gen != m_gen) return;
            downloads.clear();
            if (!ok || d["files"].array().empty()) {
                downloads.add(emptyState(Icon::Import, uikit::i18n::tr("No downloaded packages"),
                                         uikit::i18n::tr("Package files in your Downloads folder will show up here.")));
                return;
            }
            std::vector<Element> rows;
            for (const auto& f : d["files"].array()) {
                const std::string name = f["name"].str(), path = f["path"].str(), kind = f["kind"].str();
                auto row = ui::ClickRow({c.icons->make("", path, name, 36, iconKind(kind)),
                                         VStack({Label(name).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                                 Label(kindLabel(kind) + " · " + humanSize(f["size"].number()) + " · " + humanDate(static_cast<long>(f["mtime"].number())))
                                                     .verbatim().secondary().font(TextStyle::Caption).lineLimit(1)}).spacing(1).fillWidth()});
                row.chevron();
                row.onClick([this, path] { c.openDetails(path, true); });
                rows.push_back(row);
            }
            downloads.add(ui::section("", rows));
        });
    }

    Context& c;
    TextField url{TextField("")};
    VStack downloads{{}};
    HStack header{{}};
    Element root;
    long m_gen = 0;
};

}  // namespace

std::shared_ptr<Page> makeLocalPage(Context& ctx) { return std::make_shared<LocalPageImpl>(ctx); }

}  // namespace ai
