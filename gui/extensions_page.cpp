// GNOME Shell extensions: installed (enable, preferences, diagnosis, remove) and extensions.gnome.org.
#include "icons.hpp"
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

using namespace uikit;

namespace ai {

namespace {

struct Ext {
    std::string uuid, name, desc, state, error, version, type;
    bool prefs = false;
};

class ExtensionsPageImpl : public Page {
public:
    explicit ExtensionsPageImpl(Context& ctx) : c(ctx) {
        tabs = SegmentedControl({uikit::i18n::tr("Installed"), uikit::i18n::tr("Browse")}, 0).onChange([this](int i) { m_tab = i; m_tab == 0 ? loadInstalled() : browse(m_ego.query); });
        field = SearchField("Search extensions.gnome.org…");
        field.onSubmit([this](const std::string& q) { m_ego.query = q; browse(q); });
        field.setHidden(true);
        toggleAll = Button("Toggle all").onClick([this] { toggleEverything(); });
        list = VStack({}).spacing(10);
        root = ui::page({HStack({tabs, Spacer(), toggleAll}).align(Alignment::Center), field, list}, nullptr);
    }

    Element view() override { return root; }
    void onShow() override { m_tab == 0 ? loadInstalled() : browse(m_ego.query); }

private:
    void loadInstalled() {
        field.setHidden(true);
        toggleAll.setHidden(false);
        list.clear();
        list.add(loadingState(uikit::i18n::tr("Loading extensions…")));
        c.backend->call("ext.list", "{}", [this](bool ok, const Json& d, const std::string& err) {
            m_exts.clear();
            if (ok)
                for (const auto& j : d.array())
                    m_exts.push_back({j["uuid"].str(), j["name"].str(), j["description"].str(), j["state"].str(), j["error"].str(),
                                      j["version"].str(), j["type"].str(), j["has_prefs"].boolean()});
            if (m_tab != 0) return;
            list.clear();
            if (!ok) {
                list.add(emptyState(Icon::Info, uikit::i18n::tr("Could not list extensions"), err));
                return;
            }
            if (m_exts.empty()) {
                list.add(emptyState(Icon::Bolt, uikit::i18n::tr("No extensions installed"), uikit::i18n::tr("Use Browse to find extensions for GNOME Shell.")));
                return;
            }
            std::vector<Element> rows;
            for (const auto& e : m_exts) rows.push_back(extRow(e));
            list.add(ui::section("", rows));
        });
    }

    Element extRow(const Ext& e) {
        const bool on = e.state == "ENABLED";
        auto sw = Toggle("", on).onChange([this, uuid = e.uuid](bool v) {
            c.backend->call("ext.enable", Obj().s("uuid", uuid).b("enabled", v).str(), [](bool, const Json&, const std::string&) {});
        });
        std::vector<Element> actions;
        if (e.prefs) actions.push_back(Button(Icon::Gear).style(ButtonStyle::Borderless).tooltip("Preferences").onClick([this, uuid = e.uuid] {
            c.backend->call("ext.prefs", Obj().s("uuid", uuid).str(), [](bool, const Json&, const std::string&) {});
        }));
        auto diag = Button(Icon::Info).style(ButtonStyle::Borderless).tooltip("Diagnosis");
        diag.onClick([this, uuid = e.uuid, a = ui::Anchor(diag)] {
            c.backend->call("ext.info", Obj().s("uuid", uuid).str(), [a, uuid](bool ok, const Json& d, const std::string& err) {
                ui::message(a, uuid, ok ? d["text"].str() : err);
            });
        });
        actions.push_back(diag);
        if (e.type == "user") {
            auto trash = Button(Icon::Trash).style(ButtonStyle::Borderless).tooltip("Uninstall");
            trash.onClick([this, uuid = e.uuid, name = e.name, a = ui::Anchor(trash)] {
                ui::confirm(a, uikit::i18n::message("Uninstall {name}?", {{"name", name}}), uikit::i18n::tr("The extension will be removed."), uikit::i18n::tr("Uninstall"), [this, uuid] {
                    c.backend->call("ext.uninstall", Obj().s("uuid", uuid).str(), [this](bool, const Json&, const std::string&) { loadInstalled(); });
                });
            });
            actions.push_back(trash);
        }
        std::string sub = e.state == "ERROR" && !e.error.empty() ? e.error : e.desc;
        std::vector<Element> items = {c.icons->make("", e.uuid, e.name, 32, "extension", e.uuid),
                                      VStack({Label(e.name).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                              Label(sub).verbatim().secondary().font(TextStyle::Caption).lineLimit(2)}).spacing(1).fillWidth()};
        for (auto& a : actions) items.push_back(a);
        items.push_back(sw);
        return FormRow(HStack(items).spacing(8).align(Alignment::Center));
    }

    void toggleEverything() {
        bool anyOn = false;
        for (const auto& e : m_exts) anyOn |= e.state == "ENABLED";
        auto remaining = std::make_shared<int>(static_cast<int>(m_exts.size()));
        if (m_exts.empty()) return;
        for (const auto& e : m_exts)
            c.backend->call("ext.enable", Obj().s("uuid", e.uuid).b("enabled", !anyOn).str(), [this, remaining](bool, const Json&, const std::string&) {
                if (--*remaining == 0) loadInstalled();
            });
    }

    void browse(const std::string& q) {
        field.setHidden(false);
        toggleAll.setHidden(true);
        list.clear();
        list.add(loadingState(uikit::i18n::tr("Searching extensions.gnome.org…")));
        const long gen = ++m_gen;
        c.backend->call("ext.search", Obj().s("query", q).str(), [this, gen](bool ok, const Json& d, const std::string& err) {
            if (gen != m_gen || m_tab != 1) return;
            list.clear();
            if (!ok) {
                list.add(emptyState(Icon::Cloud, uikit::i18n::tr("Could not reach extensions.gnome.org"), err));
                return;
            }
            std::vector<Element> rows;
            for (const auto& j : d.array()) {
                const std::string uuid = j["uuid"].str(), name = j["name"].str();
                auto btn = j["installed"].boolean() ? Button(Icon::Checkmark, "Installed").style(ButtonStyle::Borderless).disabled()
                                                    : Button("Get").onClick([this, uuid, name] { install(uuid, name); });
                rows.push_back(FormRow(HStack({c.icons->make(j["icon"].str(), uuid, name, 36, "extension", uuid),
                                               VStack({Label(name).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                                       Label(j["description"].str()).verbatim().secondary().font(TextStyle::Caption).lineLimit(2),
                                                       Label(j["creator"].str()).verbatim().tertiary().font(TextStyle::Caption).lineLimit(1)}).spacing(1).fillWidth(),
                                               btn}).spacing(10).align(Alignment::Center)));
            }
            if (rows.empty()) list.add(emptyState(Icon::Magnifier, uikit::i18n::tr("No extensions found"), uikit::i18n::tr("Try another search.")));
            else list.add(ui::section("", rows));
        });
    }

    void install(const std::string& uuid, const std::string& name) {
        OperationSpec s;
        s.title = uikit::i18n::message("Installing {name}…", {{"name", name}});
        s.op = "install";
        s.doneText = uikit::i18n::message("{name} was installed successfully.", {{"name", name}});
        s.args = Obj().s("identifier", "gnome-ext:" + uuid).str();
        s.onFinish = [this](bool ok, const Json&) { if (ok) browse(m_ego.query); };
        c.ops->start(std::move(s));
    }

    struct Ego { std::string query; };

    Context& c;
    SegmentedControl tabs{SegmentedControl({"a"}, 0)};
    TextField field{SearchField("")};
    Button toggleAll{""};
    VStack list{{}};
    Element root;
    std::vector<Ext> m_exts;
    Ego m_ego;
    int m_tab = 0;
    long m_gen = 0;
};

}  // namespace

std::shared_ptr<Page> makeExtensionsPage(Context& ctx) { return std::make_shared<ExtensionsPageImpl>(ctx); }

}  // namespace ai
