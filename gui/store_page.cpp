// Search + suggestions + local package files.
#include "operations.hpp"
#include "icons.hpp"
#include "jsonw.hpp"
#include "page.hpp"

#include <algorithm>
#include <set>

using namespace uikit;

namespace ai {

namespace {

struct Result {
    std::string name, display, desc, source, icon, identifier;
    int rank = 0;
};

Result parseResult(const Json& j) {
    Result r;
    r.name = j["name"].str();
    r.display = j["display_name"].str(r.name);
    if (r.display.empty()) r.display = r.name;
    r.desc = j["desc"].str();
    r.source = j["source"].str();
    r.icon = j["icon"].str();
    r.identifier = j["identifier"].str(r.name);
    return r;
}

class StorePageImpl : public StorePage {
public:
    explicit StorePageImpl(Context& ctx) : c(ctx) {
        field = SearchField("Search apps, extensions and packages…");
        field.onChange([this](const std::string& q) {
            m_text = q;
            // Clearing the box goes back to the home (suggestions), whatever was on screen.
            if (ui::trim(q).empty() && (!m_query.empty() || m_searching)) search("");
        });
        field.onSubmit([this](const std::string& q) { search(q); });
        body = VStack({}).spacing(18);
        root = ui::page({HStack({field}), body}, nullptr);
        showSuggestions();
    }

    Element view() override { return root; }

    void onShow() override {
        if (!m_recsRequested) loadRecommendations();
    }

    void search(const std::string& raw) override {
        const std::string q = ui::trim(raw);
        field.setText(q);
        m_text = q;
        if (q.empty()) {
            ++m_gen;
            if (m_call) m_call->cancel();
            m_searching = false;
            m_query.clear();
            showSuggestions();
            return;
        }
        m_query = q;
        m_filter.clear();
        const long gen = ++m_gen;
        if (m_call) m_call->cancel();
        m_results.clear();
        m_error.clear();
        m_searching = true;
        body.clear();
        body.add(loadingState(uikit::i18n::tr("Searching…")));
        // Rows are shown as each source answers; the call ends when the slowest one is done.
        Handlers h;
        h.item = [this, gen](const Json& data) {
            if (gen != m_gen) return;
            for (const auto& j : data["batch"].array()) {
                Result r = parseResult(j);
                r.rank = static_cast<int>(j["rank"].number());
                m_results.push_back(std::move(r));
            }
            std::stable_sort(m_results.begin(), m_results.end(), [](const Result& a, const Result& b) { return a.rank < b.rank; });
            showResults();
        };
        h.done = [this, gen](bool ok, const Json&, const std::string& err) {
            if (gen != m_gen) return;
            m_searching = false;
            m_error = ok ? std::string() : err;
            showResults();
        };
        m_call = c.backend->call("search", Obj().s("query", q).str(), std::move(h));
    }

private:
    void aiCard() {
        auto row = ui::ClickRow({ui::tile(Icon::Sparkles, theme().colors.purple, 30),
                                 VStack({Label("Search with Google AI Mode").weight(FontWeight::Semibold),
                                         Label("Describe what you need and let the AI suggest packages.").secondary()
                                             .font(TextStyle::Caption).lineLimit(2)}).spacing(1),
                                 Spacer(), ui::glyph(Icon::ArrowUpRight, 12)});
        const std::string q = m_query;
        row.onClick([this, q] { c.backend->call("ai.search", Obj().s("query", q).str(), [](bool, const Json&, const std::string&) {}); });
        body.add(ui::section("", {row}));
    }

    void showResults() {
        body.clear();
        // Source pills
        std::vector<std::string> buckets;
        for (const auto& r : m_results) {
            const std::string b = sourceBucket(r.source);
            if (std::find(buckets.begin(), buckets.end(), b) == buckets.end()) buckets.push_back(b);
        }
        std::vector<Element> pills;
        auto pill = [&](const std::string& id, const std::string& label) {
            const bool on = m_filter == id;
            pills.push_back(Button(label).style(on ? ButtonStyle::Prominent : ButtonStyle::Glass)
                                .onClick([this, id] { m_filter = id; showResults(); }));
        };
        if (buckets.size() > 1) {
            pill("", uikit::i18n::tr("All"));
            for (const auto& b : buckets) pill(b, sourceLabel(b));
            body.add(ui::flow(pills, 6));
        }
        aiCard();
        std::vector<Element> rows;
        for (const auto& r : m_results) {
            if (!m_filter.empty() && sourceBucket(r.source) != m_filter) continue;
            rows.push_back(resultRow(r));
            if (rows.size() >= 150) break;
        }
        if (rows.empty() && m_searching) {
            body.add(loadingState(uikit::i18n::tr("Searching…")));
        } else if (!m_error.empty() && rows.empty()) {
            body.add(emptyState(Icon::Info, uikit::i18n::tr("Search failed"), m_error == "backend_down" ? uikit::i18n::tr("The AppInstall service is not running.") : m_error));
        } else if (rows.empty()) {
            body.add(emptyState(Icon::Magnifier, uikit::i18n::tr("No results"), uikit::i18n::tr("Try another name, or ask Google AI Mode above.")));
        } else {
            body.add(ui::section(uikit::i18n::tr("Results"), rows));
            if (m_searching) body.add(loadingState(uikit::i18n::tr("Searching…")));
        }
    }

    Element resultRow(const Result& r) {
        auto row = ui::ClickRow({c.icons->make(r.icon, r.name, r.display, 36, r.source),
                                 VStack({Label(r.display).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                         Label(r.desc).verbatim().secondary().font(TextStyle::Caption).lineLimit(2)}).spacing(1).fillWidth(),
                                 sourcePill(r.source)});
        row.chevron();
        const std::string id = r.identifier;
        row.onClick([this, id] { c.openDetails(id, false); });
        return row;
    }

    // ---- suggestions -------------------------------------------------------------------------------------

    void showSuggestions() {
        body.clear();
        auto select = Button(Icon::Folder, "Select file…").style(ButtonStyle::Prominent).onClick([this] {
            c.app->openFiles({FileFilter{uikit::i18n::tr("Packages"), "deb;rpm;zst;xz;appimage;AppImage;pkg"}}, false, [this](std::vector<std::string> files) {
                if (!files.empty()) openLocalFile(files[0]);
            }, c.window);
        });
        auto pwa = Button(Icon::Globe, "Create PWA…").onClick([this] { showPwaDialog(c); });
        auto banner = VStack({Label("Do you have a local package file?").font(TextStyle::Headline),
                              Label("Install .deb, .rpm, .pkg.tar.zst or AppImage files, or turn a website into an app.").secondary(),
                              HStack({select, pwa}).spacing(8)})
                          .spacing(6).padding(14).background(Material::Glass).cornerRadius(CornerRadii(16));
        body.add(banner);
        if (!c.info.online) {
            body.add(emptyState(Icon::Cloud, uikit::i18n::tr("Suggested apps could not be loaded"),
                                uikit::i18n::tr("Without an internet connection you can only install local packages.")));
            return;
        }
        if (m_sections.empty()) {
            body.add(loadingState(uikit::i18n::tr("Loading suggestions…")));
            return;
        }
        for (const auto& s : m_sections) body.add(sectionView(s));
    }

    struct Section {
        std::string title, desc;
        std::vector<Result> apps;
    };

    Element sectionView(const Section& s) {
        std::vector<Element> cards;
        for (const auto& a : s.apps) {
            auto card = ui::ClickRow({c.icons->make(a.icon, a.name, a.display, 40, a.source),
                                      VStack({Label(a.display).verbatim().weight(FontWeight::Semibold).lineLimit(1),
                                              Label(a.desc).verbatim().secondary().font(TextStyle::Caption).lineLimit(2)}).spacing(1).fillWidth()});
            const std::string id = a.identifier;
            card.onClick([this, id] { c.openDetails(id, false); });
            card.width(300);
            cards.push_back(card);
        }
        VStack col({Label(s.title).verbatim().font(TextStyle::Title3).weight(FontWeight::Semibold)});
        if (!s.desc.empty()) col.add(Label(s.desc).verbatim().secondary());
        col.add(ui::flow(cards, 8));
        return col.spacing(6);
    }

    void loadRecommendations() {
        m_recsRequested = true;
        c.backend->call("recommendations", "{}", [this](bool ok, const Json& data, const std::string&) {
            if (!ok) {
                m_recsRequested = false;
                if (m_query.empty()) showSuggestions();
                return;
            }
            m_sections.clear();
            for (const auto& sj : data.array()) {
                Section s;
                s.title = sj["title"].str();
                s.desc = sj["desc"].str();
                for (const auto& aj : sj["apps"].array()) s.apps.push_back(parseResult(aj));
                if (!s.apps.empty()) m_sections.push_back(std::move(s));
            }
            if (m_query.empty()) showSuggestions();
        });
    }

    void openLocalFile(const std::string& path) {
        c.openDetails(path, true);
    }

    Context& c;
    TextField field{SearchField("")};
    VStack body{{}};
    Element root;
    std::string m_text, m_query, m_filter, m_error;
    std::vector<Result> m_results;
    std::vector<Section> m_sections;
    std::shared_ptr<Call> m_call;
    long m_gen = 0;
    bool m_searching = false;
    bool m_recsRequested = false;
};

}  // namespace

std::shared_ptr<Page> makeStorePage(Context& ctx) { return std::make_shared<StorePageImpl>(ctx); }

}  // namespace ai
