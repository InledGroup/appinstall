// AppInstall: native front-end for Pulsar OS. Talks to the Python backend (`start.py --bridge`) over JSON lines.
//
//   appinstall-gui                       open the store
//   appinstall-gui --page <id>           store | repos | extensions | installed | updates | cleanup | antivirus
//   appinstall-gui --search <text>       open the store with a search
//   appinstall-gui --open <identifier>   package page (flatpak:id, snap:name, aur:name, pulsar:id, gnome-ext:uuid, name)
//   appinstall-gui <file>                local package (.deb .rpm .pkg.tar.* .AppImage)
#include "context.hpp"
#include "icons.hpp"
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

#include <uikit/uikit.hpp>
#include <uikit/app_icons.hpp>

#include <filesystem>
#include <map>

using namespace uikit;

namespace {

struct Launch {
    std::string page = "store";
    std::string search, open, file, dialog, install;
};

Launch parseArgs(int argc, char** argv) {
    Launch l;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto next = [&]() -> std::string { return i + 1 < argc ? argv[++i] : std::string(); };
        if (a == "--page") l.page = next();
        else if (a == "--search") l.search = next();
        else if (a == "--open") l.open = next();
        else if (a == "--file") l.file = next();
        else if (a == "--dialog") l.dialog = next();    // pwa | appimage:<path> | priority | about | aur-source | vaur-notice | sources | pkgbuild
        else if (a == "--install") l.install = next();  // open the package and start installing it
        else if (!a.empty() && a[0] != '-') {
            if (std::filesystem::exists(a)) l.file = std::filesystem::absolute(a).string();
            else l.open = a;
        }
    }
    return l;
}

}  // namespace

int main(int argc, char** argv) {
    const Launch launch = parseArgs(argc, argv);
    App app("AppInstall", UIKIT_DESKTOP_ID);
    i18n::addDomain("appinstall-gui");
    auto& window = app.createWindow({.title = "AppInstall", .width = 1060, .height = 720, .minWidth = 760, .minHeight = 480,
                                     .autosaveName = "main"});
    window.setContent(VStack({Spacer(), HStack({Spacer(), ProgressSpinner(), Spacer()}), Spacer()}));

    ai::Backend backend(app);
    ai::Context ctx;
    ctx.app = &app;
    ctx.window = &window;
    ctx.backend = &backend;
    ai::Icons icons(ctx);
    ai::Operations ops(ctx);
    ctx.icons = &icons;
    ctx.ops = &ops;

    // Everything below is built once the backend says what the system offers.
    std::map<std::string, std::shared_ptr<ai::Page>> pages;
    std::shared_ptr<ai::Page> details;
    std::string current, previous;
    Sidebar sidebar(std::vector<SidebarItem>{});
    VStack holder({});
    Label titleLabel("AppInstall");
    Button backButton(Icon::ChevronLeft);
    std::shared_ptr<Element> content;
    bool backVisible = false;
    std::function<void()> refreshToolbar;  // the back button (and its capsule) exists only when it can be used

    auto titleFor = [](const std::string& id) -> std::string {
        static const std::map<std::string, std::string> titles = {
            {"store", i18n::tr("Search")}, {"repos", i18n::tr("Repos")}, {"extensions", i18n::tr("GNOME Extensions")},
            {"local", i18n::tr("Local packages")}, {"installed", i18n::tr("Installed apps")}, {"updates", i18n::tr("Updates")}, {"cleanup", i18n::tr("Cleanup")},
            {"antivirus", i18n::tr("Antivirus")}};
        auto it = titles.find(id);
        return it == titles.end() ? id : it->second;
    };

    auto setHolder = [&](const Element& e) {
        holder.clear();
        holder.add(e);
    };

    auto show = [&](const std::string& id) {
        auto it = pages.find(id);
        if (it == pages.end()) return;
        details.reset();
        current = id;
        previous.clear();
        setHolder(it->second->view());
        titleLabel.setText(titleFor(id));
        window.setTitle(titleFor(id) + " - AppInstall");
        backVisible = false;
        if (refreshToolbar) refreshToolbar();
        sidebar.selection(id);
        it->second->onShow();
    };
    ctx.navigate = show;

    ctx.openDetails = [&](const std::string& identifier, bool local) {
        if (!details) previous = current;
        details = ai::makeDetailsPage(ctx, identifier, local);
        setHolder(details->view());
        titleLabel.setText(identifier.rfind('/', 0) == 0 ? std::filesystem::path(identifier).filename().string() : identifier);
        backVisible = true;
        if (refreshToolbar) refreshToolbar();
    };
    backButton.onClick([&] { app.post([&] { show(previous.empty() ? "store" : previous); }); });

    backend.call("init", "{}", [&](bool ok, const ai::Json& d, const std::string& err) {
        if (ok) {
            ctx.info.version = d["version"].str();
            ctx.info.pm = d["pm"].str();
            ctx.info.flatpak = d["flatpak"].boolean();
            ctx.info.snap = d["snap"].boolean();
            ctx.info.aur = d["aur"].boolean();
            ctx.info.brew = d["brew"].boolean();
            ctx.info.gnome = d["gnome"].boolean();
            ctx.info.online = d["online"].boolean(true);
            ctx.info.autoUpdate = d["auto_update"].boolean(true);
            ctx.info.aurSource = d["aur_source"].str();
            if (ctx.info.aurSource.empty()) ctx.info.aurSource = "vaur";
            ctx.info.aurNotice = d["aur_notice"].boolean();
            for (const auto& p : d["priority"].array()) ctx.info.priority.push_back(p.str());
        } else {
            window.setContent(VStack({Spacer(), ui::unavailable(Icon::Info, uikit::i18n::tr("AppInstall could not start"),
                                                                 err == "backend_down" ? uikit::i18n::tr("The AppInstall service is not available. Reinstall the appinstall package.") : err),
                                      Spacer()}));
            return;
        }

        pages["store"] = ai::makeStorePage(ctx);
        pages["repos"] = ai::makeReposPage(ctx);
        if (ctx.info.gnome) pages["extensions"] = ai::makeExtensionsPage(ctx);
        pages["local"] = ai::makeLocalPage(ctx);
        pages["installed"] = ai::makeInstalledPage(ctx);
        pages["updates"] = ai::makeUpdatesPage(ctx);
        pages["cleanup"] = ai::makeCleanupPage(ctx);
        pages["antivirus"] = ai::makeAntivirusPage(ctx);

        // Each section gets a plain outlined blue glyph (no tile) that says what is inside it.
        auto sect = [](const char* id, Icon icon, const char* title, std::uint32_t, const char* symbolic = nullptr) {
            SidebarItem it(id, icon, title);
            if (symbolic)
                if (auto img = uikit::themedIconTinted(symbolic, 40, 0x0A84FF)) it.image = img;
            return it;
        };
        std::vector<SidebarItem> items;
        items.push_back(sect("store", Icon::Magnifier, "Search", 0x0A84FF));
        items.push_back(sect("repos", Icon::Library, "Repos", 0x5E5CE6));
        if (ctx.info.gnome)
            items.push_back(sect("extensions", Icon::Grid, "GNOME Extensions", 0xAF52DE, "application-x-addon-symbolic"));
        items.push_back(sect("local", Icon::Import, "Local packages", 0x0A84FF));
        items.push_back(SidebarItem::header(""));
        items.push_back(sect("installed", Icon::HardDrive, "Installed apps", 0x30B0C7));
        items.push_back(sect("updates", Icon::ArrowDownCircle, "Updates", 0x34C759));
        items.push_back(sect("cleanup", Icon::Trash, "Cleanup", 0xFF9F0A));
        items.push_back(sect("antivirus", Icon::Shield, "Antivirus", 0xFF3B30));
        sidebar.setItems(std::move(items));
        sidebar.onSelect([&](const std::string& id) { show(id); });

        // Menu
        auto menuBtn = Button(Icon::Ellipsis).style(ButtonStyle::Borderless).tooltip("Menu");
        auto menuAnchor = ui::Anchor(menuBtn);
        menuBtn.onClick([&ctx, menuAnchor] {
            auto weak = std::make_shared<std::weak_ptr<PopoverView>>();
            auto item = [&](Icon ic, const std::string& text, std::function<void()> fn) {
                return ui::ClickRow({ui::glyph(ic, 14), Label(text).lineLimit(1)}).onClick([weak, fn] {
                    if (auto p = weak->lock()) p->dismiss();
                    fn();
                });
            };
            std::vector<Element> rows;
            rows.push_back(item(Icon::Sparkles, "Search priority…", [&ctx] { ai::showPriorityDialog(ctx); }));
            if (ctx.info.aur) rows.push_back(item(Icon::Shield, "AUR source…", [&ctx] { ai::showAurSourceDialog(ctx); }));
            rows.push_back(item(Icon::ArrowDownCircle, "Check for AppInstall updates", [&ctx] {
                ctx.backend->call("version.check", "{}", [&ctx](bool ok, const ai::Json& d, const std::string&) {
                    ai::showUpdateDialog(ctx, ok && d["newer"].boolean(), d["latest"].str(), d["url"].str(), !ok || d["error"].boolean());
                });
            }));
            rows.push_back(item(Icon::Globe, "Create PWA…", [&ctx] { ai::showPwaDialog(ctx); }));
            rows.push_back(item(Icon::Info, "Report an issue", [&ctx] { ctx.openUrl("https://github.com/InledGroup/appinstall/issues"); }));
            rows.push_back(item(Icon::Info, "About AppInstall", [&ctx] { ai::showAboutDialog(ctx); }));
            auto pop = Popover(VStack(rows).spacing(0).width(250));
            *weak = pop.node();
            pop.show(menuAnchor);
        });
        ctx.anchorEl = menuBtn;
        refreshToolbar = [&window, &backButton, &backVisible, menuBtn] {
            if (backVisible) window.setToolbar(Toolbar({ToolbarGroup({backButton}), Spacer(), menuBtn}));
            else window.setToolbar(Toolbar({Spacer(), menuBtn}));
        };
        refreshToolbar();

        auto split = SplitView(sidebar, VStack({holder.flex(1), ops.view()}).spacing(0)).sidebarWidth(230).sidebarLimits(190, 320);
        window.setContent(split);

        window.onFilesDropped([&](const std::vector<std::string>& files) {
            if (!files.empty()) ctx.openDetails(files[0], true);
        });
        window.onKey([&](const KeyEvent& e) {
            if (e.primary() && e.key == Key::Q) return app.quit(), true;
            return false;
        });

        const std::string start = pages.count(launch.page) ? launch.page : "store";
        show(start);
        if (ctx.info.aur && ctx.info.aurNotice && launch.dialog.empty()) app.post([&ctx] { ai::showVaurNoticeDialog(ctx); });
        if (!launch.search.empty()) {
            show("store");
            std::static_pointer_cast<ai::StorePage>(pages["store"])->search(launch.search);
        }
        if (!launch.open.empty()) ctx.openDetails(launch.open, false);
        if (!launch.file.empty()) ctx.openDetails(launch.file, true);
        if (!launch.install.empty()) {
            ai::OperationSpec s;
            s.title = i18n::message("Installing {name}…", {{"name", launch.install}});
            s.op = "install";
            s.doneText = i18n::message("{name} was installed successfully.", {{"name", launch.install}});
            s.args = ai::Obj().s("identifier", launch.install).str();
            ops.start(std::move(s));
        }
        if (launch.dialog == "pwa") ai::showPwaDialog(ctx);
        else if (launch.dialog.rfind("appimage:", 0) == 0) ai::showAppImageDialog(ctx, launch.dialog.substr(9));
        else if (launch.dialog == "priority") ai::showPriorityDialog(ctx);
        else if (launch.dialog == "about") ai::showAboutDialog(ctx);
        else if (launch.dialog == "aur-source") ai::showAurSourceDialog(ctx);
        else if (launch.dialog == "vaur-notice") ai::showVaurNoticeDialog(ctx);
        else if (launch.dialog == "sources") ai::showSourcesDialog(ctx, [] {});
        else if (launch.dialog == "pkgbuild") ai::showPkgbuildDialog(ctx, "demo", "pkgname=demo\npkgver=1.0\nbuild() {\n  make\n}\n", [] {});
        else if (launch.dialog == "update") ai::showUpdateDialog(ctx, true, "22.28", "https://github.com/InledGroup/appinstall/releases", false);
    });

    return app.run();
}
