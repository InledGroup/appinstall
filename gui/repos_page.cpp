// Pulsar repos (3pp catalogue): browse, install and manage sources.
#include "icons.hpp"
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

using namespace uikit;

namespace ai {

namespace {

struct Pkg {
    std::string id, name, summary, type, author, version, icon, identifier;
    bool installed = false;
};

class ReposPageImpl : public Page {
public:
    explicit ReposPageImpl(Context& ctx) : c(ctx) {
        field = SearchField("Search repos…");
        field.onChange([this](const std::string& q) { m_query = ui::lower(q); rebuild(); });
        auto sources = Button(Icon::Gear, "Sources").tooltip("Add or remove repositories").onClick([this] {
            showSourcesDialog(c, [this] { load(true); });
        });
        auto refresh = Button(Icon::Repeat).style(ButtonStyle::Borderless).tooltip("Refresh catalogue").onClick([this] { load(true); });
        list = VStack({}).spacing(10);
        root = ui::page({VStack({Label("Repos").font(TextStyle::Title2).weight(FontWeight::Semibold),
                                 Label("Apps, extensions and plugins from 3pp repositories").secondary()}).spacing(2),
                         HStack({field.fillWidth(), sources, refresh}).spacing(8).align(Alignment::Center), list}, nullptr);
    }

    Element view() override { return root; }
    void onShow() override { load(false); }  // installed state may have changed

private:
    void load(bool force) {
        if (m_call && !m_call->finished()) return;
        list.clear();
        list.add(loadingState(uikit::i18n::tr("Loading repo catalogue…")));
        m_call = c.backend->call("repos.catalog", Obj().b("force", force).str(), [this](bool ok, const Json& d, const std::string& err) {
            m_pkgs.clear();
            m_error = ok ? "" : err;
            if (ok)
                for (const auto& j : d.array())
                    m_pkgs.push_back({j["id"].str(), j["name"].str(), j["summary"].str(), j["type"].str(), j["author"].str(),
                                      j["version"].str(), j["icon"].str(), j["identifier"].str(), j["installed"].boolean()});
            rebuild();
        });
    }

    void rebuild() {
        list.clear();
        if (!m_error.empty()) {
            list.add(emptyState(Icon::Info, uikit::i18n::tr("Could not load the catalogue"), m_error == "backend_down" ? uikit::i18n::tr("The AppInstall service is not running.") : m_error));
            return;
        }
        std::vector<Element> rows;
        for (const auto& p : m_pkgs) {
            if (!m_query.empty() && ui::lower(p.name).find(m_query) == std::string::npos && ui::lower(p.summary).find(m_query) == std::string::npos &&
                ui::lower(p.id).find(m_query) == std::string::npos)
                continue;
            rows.push_back(rowFor(p));
        }
        if (rows.empty()) {
            list.add(emptyState(Icon::Magnifier, uikit::i18n::tr("No apps found"), uikit::i18n::tr("No package in your repos matches that search.")));
            return;
        }
        list.add(ui::section("", rows));
    }

    Element rowFor(const Pkg& p) {
        std::string sub = p.summary;
        std::string meta = p.type;
        if (!p.version.empty()) meta += (meta.empty() ? "" : " · ") + p.version;
        if (!p.author.empty()) meta += (meta.empty() ? "" : " · ") + p.author;
        auto btn = p.installed ? Button(Icon::Checkmark, "Installed").style(ButtonStyle::Borderless).disabled()
                               : Button("Get").onClick([this, id = p.identifier, name = p.name] { install(id, name); });
        auto row = ui::ClickRow({c.icons->make(p.icon, p.id, p.name, 40),
                                 VStack({Label(p.name).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                         Label(sub).verbatim().secondary().font(TextStyle::Caption).lineLimit(2),
                                         Label(meta).verbatim().tertiary().font(TextStyle::Caption).lineLimit(1)}).spacing(1).fillWidth(),
                                 btn});
        row.onClick([this, id = p.identifier] { c.openDetails(id, false); });
        return row;
    }

    void install(const std::string& id, const std::string& name) {
        OperationSpec s;
        s.title = uikit::i18n::message("Installing {name}…", {{"name", name}});
        s.op = "install";
        s.args = Obj().s("identifier", id).str();
        s.onFinish = [this](bool ok, const Json&) { c.requestInstalledRefresh(); if (ok) load(false); };
        c.ops->start(std::move(s));
    }

    Context& c;
    TextField field{SearchField("")};
    VStack list{{}};
    Element root;
    std::vector<Pkg> m_pkgs;
    std::string m_query, m_error;
    std::shared_ptr<Call> m_call;
};

}  // namespace

std::shared_ptr<Page> makeReposPage(Context& ctx) { return std::make_shared<ReposPageImpl>(ctx); }

}  // namespace ai
