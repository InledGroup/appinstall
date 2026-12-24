// Everything installed on the system, with search and uninstall.
#include "icons.hpp"
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

#include <algorithm>

using namespace uikit;

namespace ai {

namespace {

struct App {
    std::string name, id, kind, icon;
};

constexpr size_t kPageSize = 120;

class InstalledPageImpl : public Page {
public:
    explicit InstalledPageImpl(Context& ctx) : c(ctx) {
        field = SearchField("Filter installed apps…");
        field.onChange([this](const std::string& q) {
            m_query = ui::lower(q);
            m_shown = kPageSize;
            rebuild();
        });
        status = Label("").secondary().verbatim();
        list = VStack({}).spacing(8);
        root = ui::page({HStack({field}), status, list}, nullptr);
        c.requestInstalledRefresh = [this] { m_loaded = false; if (m_visible) load(); };
    }

    Element view() override { return root; }

    void onShow() override {
        m_visible = true;
        if (!m_loaded) load();
    }

private:
    void load() {
        if (m_loading) return;
        m_loading = true;
        m_apps.clear();
        status.setText("Loading installed apps…");
        list.clear();
        list.add(loadingState("Loading installed apps…"));
        Handlers h;
        h.item = [this](const Json& d) {
            for (const auto& a : d["apps"].array())
                m_apps.push_back({a["name"].str(), a["id"].str(), a["kind"].str(), a["icon"].str()});
        };
        h.done = [this](bool ok, const Json&, const std::string& err) {
            m_loading = false;
            m_loaded = ok;
            m_error = ok ? "" : err;
            std::sort(m_apps.begin(), m_apps.end(), [](const App& a, const App& b) {
                const bool pa = a.kind == "pwa" || a.kind == "appimage", pb = b.kind == "pwa" || b.kind == "appimage";
                if (pa != pb) return pa;
                return ui::lower(a.name) < ui::lower(b.name);
            });
            rebuild();
        };
        m_call = c.backend->call("installed.list", "{}", std::move(h));
    }

    void rebuild() {
        list.clear();
        if (!m_error.empty()) {
            list.add(emptyState(Icon::Info, uikit::i18n::tr("Could not list installed apps"), m_error == "backend_down" ? uikit::i18n::tr("The AppInstall service is not running.") : m_error));
            status.setText("");
            return;
        }
        std::vector<const App*> match;
        for (const auto& a : m_apps)
            if (m_query.empty() || ui::lower(a.name).find(m_query) != std::string::npos) match.push_back(&a);
        status.setText(uikit::i18n::message("{n} installed", {{"n", std::to_string(match.size())}}));
        if (match.empty()) {
            list.add(emptyState(Icon::Magnifier, uikit::i18n::tr("No apps found"), uikit::i18n::tr("Nothing installed matches that name.")));
            return;
        }
        std::vector<Element> rows;
        for (size_t i = 0; i < match.size() && i < m_shown; ++i) rows.push_back(rowFor(*match[i]));
        list.add(ui::section("", rows));
        if (match.size() > m_shown) {
            list.add(HStack({Spacer(), Button("Show more").onClick([this] { m_shown += kPageSize; rebuild(); }), Spacer()}));
        }
    }

    Element rowFor(const App& a) {
        auto trash = Button(Icon::Trash).style(ButtonStyle::Borderless).tooltip("Uninstall");
        auto anchor = ui::Anchor(trash);
        const std::string kind = a.kind, id = a.id, name = a.name;
        trash.onClick([this, anchor, kind, id, name] {
            ui::confirm(anchor, uikit::i18n::message("Uninstall {name}?", {{"name", name}}),
                        uikit::i18n::tr("The app and its package will be removed from your system."), uikit::i18n::tr("Uninstall"),
                        [this, kind, id, name] { uninstall(kind, id, name); });
        });
        auto row = ui::ClickRow({c.icons->make(a.icon, a.id, a.name, 30, a.kind),
                                 VStack({Label(a.name).verbatim().weight(FontWeight::Semibold).lineLimit(1)}).fillWidth(),
                                 kindPill(a.kind), trash});
        if (a.kind != "pwa" && a.kind != "appimage") {
            const std::string ident = prefixed(a);
            row.onClick([this, ident] { c.openDetails(ident, false); });
        }
        return row;
    }

    static std::string prefixed(const App& a) {
        if (a.kind == "flatpak" || a.kind == "snap" || a.kind == "aur" || a.kind == "brew") return a.kind + ":" + a.id;
        return a.id;
    }

    Element kindPill(const std::string& kind) {
        if (kind == "pwa") return sourcePillText("PWA", theme().colors.teal);
        if (kind == "appimage") return sourcePillText("AppImage", theme().colors.brown);
        return sourcePill(kind);
    }

    static Element sourcePillText(const std::string& t, Color col) {
        return Label(t).verbatim().font(TextStyle::Caption).weight(FontWeight::Semibold).foreground(col)
            .padding(Insets(2, 8)).background(col.withAlpha(0.16f)).cornerRadius(CornerRadii(8));
    }

    void uninstall(const std::string& kind, const std::string& id, const std::string& name) {
        OperationSpec s;
        s.title = uikit::i18n::message("Uninstalling {name}…", {{"name", name}});
        s.op = "uninstall";
        s.args = Obj().s("kind", kind).s("name", id).str();
        s.onFinish = [this, id, kind](bool ok, const Json&) {
            if (!ok) return;
            m_apps.erase(std::remove_if(m_apps.begin(), m_apps.end(), [&](const App& a) { return a.id == id && a.kind == kind; }), m_apps.end());
            rebuild();
        };
        c.ops->start(std::move(s));
    }

    Context& c;
    TextField field{SearchField("")};
    Label status{""};
    VStack list{{}};
    Element root;
    std::vector<App> m_apps;
    std::string m_query, m_error;
    size_t m_shown = kPageSize;
    bool m_loaded = false, m_loading = false, m_visible = false;
    std::shared_ptr<Call> m_call;
};

}  // namespace

std::shared_ptr<Page> makeInstalledPage(Context& ctx) { return std::make_shared<InstalledPageImpl>(ctx); }

}  // namespace ai
