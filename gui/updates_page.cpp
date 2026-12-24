// Updates: system packages, Flatpak, Pulsar repos, GNOME extensions and AppInstall itself.
#include "icons.hpp"
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

using namespace uikit;

namespace ai {

namespace {

class UpdatesPageImpl : public Page {
public:
    explicit UpdatesPageImpl(Context& ctx) : c(ctx) {
        status = Label("Checking for updates…").font(TextStyle::Title3).weight(FontWeight::Semibold);
        checkBtn = Button(Icon::Repeat, "Check again").onClick([this] { check(); });
        upgradeBtn = Button(Icon::ArrowDownCircle, "Update all").style(ButtonStyle::Prominent).onClick([this] { upgradeAll(); });
        upgradeBtn.setDisabled(true);
        autoToggle = Toggle("", c.info.autoUpdate).onChange([this](bool on) {
            c.backend->call("auto_update.set", Obj().b("enabled", on).str(), [](bool, const Json&, const std::string&) {});
        });
        spinner = ProgressSpinner();
        list = VStack({}).spacing(16);
        auto head = HStack({spinner, status, Spacer(), checkBtn, upgradeBtn}).spacing(10).align(Alignment::Center);
        auto autoRow = ui::section("", {FormRow("Update automatically", autoToggle, uikit::i18n::tr("Check for updates in the background and install them."))});
        root = ui::page({head, autoRow, list}, nullptr);
        c.requestUpdatesRefresh = [this] { m_dirty = true; };
    }

    Element view() override { return root; }

    void onShow() override {
        if (!m_checked || m_dirty) check();
    }

private:
    void check() {
        if (m_call && !m_call->finished()) return;
        m_checked = true;
        m_dirty = false;
        spinner.setHidden(false);
        status.setText("Checking for updates…");
        upgradeBtn.setDisabled(true);
        checkBtn.setDisabled(true);
        list.clear();
        Handlers h;
        h.done = [this](bool ok, const Json& d, const std::string& err) {
            spinner.setHidden(true);
            checkBtn.setDisabled(false);
            if (!ok) {
                status.setText("Could not check for updates");
                list.add(emptyState(Icon::Info, uikit::i18n::tr("Update check failed"), err == "backend_down" ? uikit::i18n::tr("The AppInstall service is not running.") : err));
                return;
            }
            show(d);
        };
        m_call = c.backend->call("updates.check", "{}", std::move(h));
    }

    Element row(const Element& icon, const std::string& name, const std::string& desc, const Element& trailing = Element()) {
        std::vector<Element> items = {icon, VStack({Label(name).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                                    Label(desc).verbatim().secondary().font(TextStyle::Caption).lineLimit(2)}).spacing(1).fillWidth()};
        if (trailing.widget()) items.push_back(trailing);
        return FormRow(HStack(items).spacing(10).align(Alignment::Center));
    }

    void show(const Json& d) {
        std::vector<Element> rows;
        int total = 0;
        if (!d["app"].isNull()) {
            ++total;
            auto btn = Button("View release").onClick([this] {
                c.backend->call("version.check", "{}", [this](bool ok, const Json& r, const std::string&) {
                    if (ok && !r["url"].str().empty()) c.openUrl(r["url"].str());
                });
            });
            rows.push_back(row(ui::appTile("es.inled.AppInstall", 30), "AppInstall",
                               uikit::i18n::message("New version available: {latest} (current: {current})", {{"latest", d["app"]["latest"].str()}, {"current", d["app"]["current"].str()}}), btn));
        }
        for (const auto& p : d["pulsar"].array()) {
            ++total;
            const std::string id = p["id"].str();
            auto btn = Button("Update").onClick([this, id] { install("pulsar:" + id, id); });
            rows.push_back(row(c.icons->make("", id, p["name"].str(), 30, "pulsar"), p["name"].str(),
                               "Pulsar: " + p["from"].str() + " → " + p["to"].str(), btn));
        }
        for (const auto& e : d["extensions"].array()) {
            ++total;
            const std::string uuid = e["uuid"].str();
            auto btn = Button("Update").onClick([this, uuid] { install("gnome-ext:" + uuid, uuid); });
            rows.push_back(row(c.icons->make("", uuid, e["name"].str(), 30, "extension", uuid), e["name"].str(),
                               uikit::i18n::message("GNOME extension: {from} → {to}", {{"from", e["from"].str()}, {"to", e["to"].str()}}), btn));
        }
        for (const auto& f : d["flatpak"].array()) {
            ++total;
            rows.push_back(row(c.icons->make("", f.str(), f.str(), 30, "flatpak"), f.str(), "Flathub"));
        }
        for (const auto& p : d["system"].array()) {
            ++total;
            std::string desc = uikit::i18n::tr("System repositories");
            if (!p["from"].str().empty()) desc = p["from"].str() + " → " + p["to"].str();
            rows.push_back(row(c.icons->make("", p["name"].str(), p["name"].str(), 30, "system"), p["name"].str(), desc));
        }
        if (total == 0) {
            status.setText("Your system is up to date");
            list.add(emptyState(Icon::Checkmark, uikit::i18n::tr("Everything is up to date"), uikit::i18n::tr("No updates are available right now.")));
            return;
        }
        status.setText(uikit::i18n::message("{n} updates available", {{"n", std::to_string(total)}}));
        upgradeBtn.setDisabled(false);
        list.add(ui::section("", rows));
    }

    void install(const std::string& identifier, const std::string& name) {
        OperationSpec s;
        s.title = uikit::i18n::message("Updating {name}…", {{"name", name}});
        s.op = "install";
        s.args = Obj().s("identifier", identifier).str();
        s.onFinish = [this](bool ok, const Json&) { if (ok) check(); };
        c.ops->start(std::move(s));
    }

    void upgradeAll() {
        OperationSpec s;
        s.title = uikit::i18n::tr("Updating the system…");
        s.op = "upgrade_system";
        s.onFinish = [this](bool ok, const Json&) { c.requestInstalledRefresh(); if (ok) check(); };
        c.ops->start(std::move(s));
    }

    Context& c;
    Label status{""};
    Button checkBtn{""}, upgradeBtn{""};
    Toggle autoToggle{""};
    ProgressBar spinner{ProgressSpinner()};
    VStack list{{}};
    Element root;
    std::shared_ptr<Call> m_call;
    bool m_checked = false, m_dirty = false;
};

}  // namespace

std::shared_ptr<Page> makeUpdatesPage(Context& ctx) { return std::make_shared<UpdatesPageImpl>(ctx); }

}  // namespace ai
