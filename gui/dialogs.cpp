// Secondary windows: PWA creator, AppImage setup, search priority, sources, PKGBUILD review, about, updates.
#include "icons.hpp"
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

#include <filesystem>

using namespace uikit;

namespace ai {

namespace {

Window& openWindow(Context& c, const std::string& title, int w, int h) {
    return c.app->createWindow({.title = title, .width = w, .height = h, .minWidth = 360, .minHeight = 220});
}

std::string stem(const std::string& path) {
    std::string s = std::filesystem::path(path).stem().string();
    return s;
}

}  // namespace

// ---- PWA -----------------------------------------------------------------------------------------------

void showPwaDialog(Context& ctx, const std::string& initialUrl) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("Create PWA"), 520, 440);
    Window* w = &win;
    auto url = TextField("https://example.com");
    auto name = TextField("App name");
    auto status = Label("Enter a web address and I will fetch its name and icon.").secondary().font(TextStyle::Caption).lineLimit(2);
    auto iconPath = std::make_shared<std::string>();
    auto preview = std::make_shared<Element>(ui::tile(Icon::Globe, theme().colors.teal, 56));
    auto previewBox = VStack({*preview}).frame(56, 56);
    auto create = Button("Create PWA").style(ButtonStyle::Prominent).disabled();
    auto fetch = Button(Icon::Repeat, "Fetch name and icon");
    auto setIcon = [previewBox, iconPath](const std::string& p) mutable {
        *iconPath = p;
        previewBox.clear();
        previewBox.add(ui::fileTile(p, "PWA", 56));
    };
    auto doFetch = std::make_shared<std::function<void()>>();
    *doFetch = [c, url, name, status, fetch, create, setIcon]() mutable {
        const std::string u = ui::trim(url->text());
        if (u.empty()) return;
        status.setText("Fetching…");
        fetch.setDisabled(true);
        c->backend->call("pwa.fetch", Obj().s("url", u).str(), [name, status, fetch, create, setIcon](bool ok, const Json& d, const std::string& err) mutable {
            fetch.setDisabled(false);
            if (!ok) { status.setText(err); return; }
            name.setText(d["title"].str());
            if (!d["icon"].str().empty()) setIcon(d["icon"].str());
            status.setText("Ready. You can adjust the name before creating it.");
            create.setDisabled(false);
        });
    };
    fetch.onClick([doFetch] { (*doFetch)(); });
    url.onSubmit([fetch](const std::string&) mutable {});
    if (!initialUrl.empty()) {
        url.setText(initialUrl);
        c->app->post([doFetch] { (*doFetch)(); });
    }
    auto chooseIcon = Button(Icon::Photo, "Choose icon…").onClick([c, setIcon]() mutable {
        c->app->openFiles({FileFilter{uikit::i18n::tr("Images"), "png;svg;jpg;jpeg"}}, false, [setIcon](std::vector<std::string> f) mutable { if (!f.empty()) setIcon(f[0]); }, c->window);
    });
    name.onChange([create](const std::string& t) mutable { create.setDisabled(ui::trim(t).empty()); });
    create.onClick([c, url, name, iconPath, w] {
        OperationSpec s;
        s.title = uikit::i18n::message("Creating PWA {name}…", {{"name", name->text()}});
        s.op = "install.pwa";
        s.doneText = uikit::i18n::message("{name} was installed successfully.", {{"name", name->text()}});
        std::string u = ui::trim(url->text());
        if (u.rfind("http", 0) != 0) u = "https://" + u;
        s.args = Obj().s("name", ui::trim(name->text())).s("url", u).s("icon", *iconPath).str();
        s.onFinish = [c](bool ok, const Json&) { if (ok) c->requestInstalledRefresh(); };
        c->ops->start(std::move(s));
        w->close();
    });
    auto cancel = Button("Cancel").onClick([w] { w->close(); });
    win.setContent(VStack({Label("Create a PWA").font(TextStyle::Title3).weight(FontWeight::Semibold),
                           Label("Turn a website into an app with its own window and icon.").secondary(),
                           ui::section("", {FormRow("Address", url), FormRow("Name", name)}),
                           HStack({previewBox, VStack({HStack({fetch, chooseIcon}).spacing(8), status}).spacing(6)}).spacing(12).align(Alignment::Center),
                           Spacer(), HStack({Spacer(), cancel, create}).spacing(8)}).spacing(12).padding(18));
}

// ---- AppImage -------------------------------------------------------------------------------------------

void showAppImageDialog(Context& ctx, const std::string& path, std::function<void()> after) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("Install AppImage"), 480, 340);
    Window* w = &win;
    auto name = TextField("App name").text(stem(path));
    auto iconPath = std::make_shared<std::string>();
    auto previewBox = VStack({ui::tile(Icon::Document, theme().colors.brown, 56)}).frame(56, 56);
    auto setIcon = [previewBox, iconPath](const std::string& p) mutable {
        *iconPath = p;
        previewBox.clear();
        previewBox.add(ui::fileTile(p, "AppImage", 56));
    };
    auto chooseIcon = Button(Icon::Photo, "Choose icon…").onClick([c, setIcon]() mutable {
        c->app->openFiles({FileFilter{uikit::i18n::tr("Images"), "png;svg;jpg;jpeg;ico"}}, false, [setIcon](std::vector<std::string> f) mutable { if (!f.empty()) setIcon(f[0]); }, c->window);
    });
    auto install = Button("Install").style(ButtonStyle::Prominent);
    install.onClick([c, name, iconPath, path, w, after] {
        const std::string n = ui::trim(name->text());
        if (n.empty()) return;
        OperationSpec s;
        s.title = uikit::i18n::message("Installing {name}…", {{"name", n}});
        s.op = "install.appimage";
        s.doneText = uikit::i18n::message("{name} was installed successfully.", {{"name", n}});
        s.args = Obj().s("path", path).s("name", n).s("icon", *iconPath).str();
        s.onFinish = [c, after](bool ok, const Json&) { if (ok) { c->requestInstalledRefresh(); if (after) after(); } };
        c->ops->start(std::move(s));
        w->close();
    });
    auto cancel = Button("Cancel").onClick([w] { w->close(); });
    win.setContent(VStack({Label("Install an AppImage").font(TextStyle::Title3).weight(FontWeight::Semibold),
                           Label(std::filesystem::path(path).filename().string()).verbatim().secondary(),
                           ui::section("", {FormRow("Name", name)}),
                           HStack({previewBox, chooseIcon}).spacing(12).align(Alignment::Center),
                           Spacer(), HStack({Spacer(), cancel, install}).spacing(8)}).spacing(12).padding(18));
}

// ---- Search priority ----------------------------------------------------------------------------------------

void showPriorityDialog(Context& ctx) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("Search priority"), 420, 440);
    Window* w = &win;
    auto order = std::make_shared<std::vector<std::string>>(ctx.info.priority);
    auto list = std::make_shared<VStack>(VStack({}).spacing(0));
    auto rebuild = std::make_shared<std::function<void()>>();
    *rebuild = [order, list, rebuild] {
        list->clear();
        std::vector<Element> rows;
        for (size_t i = 0; i < order->size(); ++i) {
            auto up = Button(Icon::ChevronUp).style(ButtonStyle::Borderless).disabled(i == 0).onClick([order, rebuild, i] { std::swap((*order)[i], (*order)[i - 1]); (*rebuild)(); });
            auto down = Button(Icon::ChevronDown).style(ButtonStyle::Borderless).disabled(i + 1 == order->size()).onClick([order, rebuild, i] { std::swap((*order)[i], (*order)[i + 1]); (*rebuild)(); });
            rows.push_back(FormRow(HStack({Label(std::to_string(i + 1) + ".").verbatim().secondary(), Label(sourceLabel((*order)[i])).verbatim().fillWidth(), up, down}).spacing(8).align(Alignment::Center)));
        }
        list->add(ui::section("", rows));
    };
    (*rebuild)();
    auto save = Button("Save").style(ButtonStyle::Prominent).onClick([c, order, w] {
        c->backend->call("search_priority.set", Obj().list("order", *order).str(), [](bool, const Json&, const std::string&) {});
        c->info.priority = *order;
        w->close();
    });
    auto cancel = Button("Cancel").onClick([w] { w->close(); });
    win.setContent(VStack({Label("Search priority").font(TextStyle::Title3).weight(FontWeight::Semibold),
                           Label("Choose which source appears first in search results.").secondary(),
                           *list, Spacer(), HStack({Spacer(), cancel, save}).spacing(8)}).spacing(12).padding(18));
}

// ---- AUR source (VAUR / classic AUR) ----------------------------------------------------------------------------

namespace {
void setAurSource(Context* c, bool vaur) {
    c->info.aurSource = vaur ? "vaur" : "aur";
    c->backend->call("aur_source.set", Obj().s("source", c->info.aurSource).str(), [](bool, const Json&, const std::string&) {});
}
}  // namespace

void showAurSourceDialog(Context& ctx) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("AUR source"), 460, 360);
    Window* w = &win;
    auto toggle = Toggle("", ctx.info.aurSource != "aur").onChange([c](bool on) { setAurSource(c, on); });
    auto about = Button(Icon::ArrowUpRight, "About VAUR").onClick([c] { c->openUrl("https://vaur.butterfly.so"); });
    auto close = Button("Close").onClick([w] { w->close(); });
    win.setContent(VStack({Label("AUR source").font(TextStyle::Title3).weight(FontWeight::Semibold),
                           Label("Choose where AppInstall gets Arch User Repository packages.").secondary(),
                           ui::section("", {FormRow("Use VAUR", toggle, uikit::i18n::tr("The AUR with every package reviewed by AI. Turn it off to use the classic AUR."))}),
                           Label("AI review lowers the risk but does not guarantee a package is safe. Always read the PKGBUILD before installing.")
                               .secondary().font(TextStyle::Caption).lineLimit(4),
                           HStack({about}), Spacer(), HStack({Spacer(), close})}).spacing(12).padding(18));
}

void showVaurNoticeDialog(Context& ctx) {
    Context* c = &ctx;
    c->backend->call("aur_notice.seen", "{}", [](bool, const Json&, const std::string&) {});
    c->info.aurNotice = false;
    auto& win = openWindow(ctx, uikit::i18n::tr("AppInstall now uses VAUR"), 460, 330);
    Window* w = &win;
    auto ok = Button("OK").style(ButtonStyle::Prominent).onClick([w] { w->close(); });
    auto classic = Button("Use the classic AUR").onClick([c, w] { setAurSource(c, false); w->close(); });
    win.setContent(VStack({Label("AppInstall now uses VAUR").font(TextStyle::Title3).weight(FontWeight::Semibold),
                           Label("From this update, AppInstall gets AUR packages from VAUR instead of the classic AUR. VAUR is the AUR with every package reviewed by AI before it is published.")
                               .secondary().lineLimit(6),
                           Label("You can switch back to the classic AUR at any time from the menu (…) › AUR source.").secondary().lineLimit(4),
                           Spacer(), HStack({Spacer(), classic, ok}).spacing(8)}).spacing(12).padding(20));
}

// ---- About -------------------------------------------------------------------------------------------------

void showAboutDialog(Context& ctx) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("About AppInstall"), 380, 360);
    Window* w = &win;
    auto close = Button("Close").onClick([w] { w->close(); });
    auto github = Button(Icon::ArrowUpRight, "GitHub").onClick([c] { c->openUrl("https://github.com/InledGroup/appinstall"); });
    auto issue = Button("Report an issue").onClick([c] { c->openUrl("https://github.com/InledGroup/appinstall/issues"); });
    win.setContent(VStack({ui::appTile("es.inled.AppInstall", 84), Label("AppInstall").font(TextStyle::Title2).weight(FontWeight::Semibold),
                           Label(ctx.info.version).verbatim().secondary(),
                           Label("Install apps from system repositories, Flatpak, Snap, AUR, Homebrew, GNOME extensions and Pulsar repos.")
                               .secondary().textAlign(TextAlign::Center).lineLimit(4),
                           HStack({github, issue}).spacing(8), Spacer(), HStack({Spacer(), close})})
                       .spacing(10).align(Alignment::Center).padding(20));
}

// ---- Repo sources ---------------------------------------------------------------------------------------------

void showSourcesDialog(Context& ctx, std::function<void()> changed) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("Repo sources"), 560, 480);
    Window* w = &win;
    auto list = std::make_shared<VStack>(VStack({}).spacing(8));
    auto status = std::make_shared<Label>(Label("").secondary().font(TextStyle::Caption).lineLimit(2));
    auto reload = std::make_shared<std::function<void()>>();
    *reload = [c, list, status, reload, changed] {
        c->backend->call("repos.sources", "{}", [c, list, status, reload, changed](bool ok, const Json& d, const std::string& err) {
            list->clear();
            if (!ok) { status->setText(err); return; }
            std::vector<Element> rows;
            for (const auto& s : d.array()) {
                const std::string id = s["id"].str();
                const bool official = s["official"].boolean();
                std::string sub = s["url"].str() + " · " + uikit::i18n::message("{n} packages", {{"n", std::to_string(static_cast<int>(s["packages"].number()))}});
                if (!s["error"].str().empty()) sub += " · " + s["error"].str();
                std::vector<Element> items = {VStack({Label(s["name"].str()).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                                       Label(sub).verbatim().secondary().font(TextStyle::Caption).lineLimit(2)}).spacing(1).fillWidth()};
                if (!official) {
                    items.push_back(Button(Icon::Trash).style(ButtonStyle::Borderless).tooltip("Remove").onClick([c, id, reload, changed] {
                        c->backend->call("repos.remove", Obj().s("id", id).str(), [reload, changed](bool, const Json&, const std::string&) { (*reload)(); changed(); });
                    }));
                }
                items.push_back(Toggle("", s["enabled"].boolean()).onChange([c, id, changed](bool on) {
                    c->backend->call("repos.enable", Obj().s("id", id).b("enabled", on).str(), [changed](bool, const Json&, const std::string&) { changed(); });
                }));
                rows.push_back(FormRow(HStack(items).spacing(8).align(Alignment::Center)));
            }
            list->add(ui::section("", rows));
        });
    };
    (*reload)();
    auto url = TextField("https://example.com/index.json");
    auto add = Button(Icon::Plus, "Add").style(ButtonStyle::Prominent).onClick([c, url, status, reload, changed] {
        const std::string u = ui::trim(url->text());
        if (u.empty()) return;
        status->setText("Adding repo…");
        c->backend->call("repos.add", Obj().s("url", u).str(), [url, status, reload, changed](bool ok, const Json&, const std::string& err) {
            status->setText(ok ? uikit::i18n::tr("Repo added.") : err);
            if (ok) { url->setText(""); (*reload)(); changed(); }
        });
    });
    auto refresh = Button(Icon::Repeat, "Refresh all").onClick([c, status, changed] {
        status->setText("Refreshing…");
        c->backend->call("repos.refresh", "{}", [status, changed](bool ok, const Json&, const std::string& err) {
            status->setText(ok ? uikit::i18n::tr("Catalogues refreshed.") : err);
            changed();
        });
    });
    auto close = Button("Close").onClick([w] { w->close(); });
    win.setContent(VStack({Label("Repo sources").font(TextStyle::Title3).weight(FontWeight::Semibold),
                           Label("Add or remove repositories of apps, extensions and plugins.").secondary(),
                           ScrollView(*list).flex(1), HStack({url.fillWidth(), add}).spacing(8), *status,
                           HStack({refresh, Spacer(), close}).spacing(8)}).spacing(10).padding(18));
}

// ---- PKGBUILD review --------------------------------------------------------------------------------------------

void showPkgbuildDialog(Context& ctx, const std::string& name, const std::string& pkgbuild, std::function<void()> install) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("Review PKGBUILD"), 700, 560);
    Window* w = &win;
    std::string text = pkgbuild.size() > 60000 ? pkgbuild.substr(0, 60000) + "\n…" : pkgbuild;
    auto ai = Button(Icon::Sparkles, "Analyse with AI").onClick([c, name, pkgbuild] {
        c->backend->call("ai.pkgbuild", Obj().s("name", name).s("pkgbuild", pkgbuild).str(), [](bool, const Json&, const std::string&) {});
    });
    auto cancel = Button("Cancel").onClick([w] { w->close(); });
    std::vector<Element> buttons = {ai, Spacer(), cancel};
    if (install) buttons.push_back(Button("Install anyway").style(ButtonStyle::Prominent).onClick([w, install] { w->close(); install(); }));
    win.setContent(VStack({Label("Review the PKGBUILD").font(TextStyle::Title3).weight(FontWeight::Semibold),
                           Label("Anything in a PKGBUILD runs with your permissions. Read it before you continue.").secondary(),
                           ScrollView(VStack({Label(text).verbatim().font(TextStyle::Caption).lineLimit(0)}).padding(10)).flex(1),
                           HStack(buttons).spacing(8)}).spacing(10).padding(18));
}

// ---- Update available ---------------------------------------------------------------------------------------------

void showUpdateDialog(Context& ctx, bool newer, const std::string& latest, const std::string& url, bool error) {
    Context* c = &ctx;
    auto& win = openWindow(ctx, uikit::i18n::tr("AppInstall updates"), 420, 240);
    Window* w = &win;
    std::string title = error ? uikit::i18n::tr("Could not check for updates") : newer ? uikit::i18n::tr("A new version is available") : uikit::i18n::tr("You are up to date");
    std::string text = error ? uikit::i18n::tr("Check your internet connection and try again.")
                             : newer ? uikit::i18n::message("Version {latest} is available. You have {current}.", {{"latest", latest}, {"current", ctx.info.version}})
                                     : uikit::i18n::message("You have the latest version: {current}", {{"current", ctx.info.version}});
    std::vector<Element> buttons = {Spacer(), Button("Close").onClick([w] { w->close(); })};
    if (newer && !url.empty()) buttons.push_back(Button("View release").style(ButtonStyle::Prominent).onClick([c, w, url] { c->openUrl(url); w->close(); }));
    win.setContent(VStack({Label(title).font(TextStyle::Title3).weight(FontWeight::Semibold), Label(text).verbatim().secondary().lineLimit(4),
                           Spacer(), HStack(buttons).spacing(8)}).spacing(12).padding(18));
}

}  // namespace ai
