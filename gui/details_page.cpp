// Package page: header, metadata, screenshots, description, README, plugins, install / uninstall.
#include "icons.hpp"
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

#include <algorithm>
#include <cstdio>

using namespace uikit;

namespace ai {

namespace {

/// Store descriptions come as HTML (<p>, <li>…): keep the text and paragraph breaks.
std::string plainText(std::string html) {
    std::string out;
    for (size_t i = 0; i < html.size();) {
        if (html[i] == '<') {
            const size_t end = html.find('>', i);
            if (end == std::string::npos) break;
            std::string tag = html.substr(i + 1, end - i - 1);
            for (auto& ch : tag) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
            if (tag == "/p" || tag == "br" || tag == "br/" || tag == "/ul" || tag == "/ol") out += "\n\n";
            else if (tag.rfind("li", 0) == 0) out += "\n• ";
            i = end + 1;
        } else if (html[i] == '&') {
            struct Ent { const char* e; const char* r; };
            static const Ent ents[] = {{"&amp;", "&"}, {"&lt;", "<"}, {"&gt;", ">"}, {"&quot;", "\""}, {"&#39;", "'"}, {"&nbsp;", " "}};
            bool done = false;
            for (const auto& en : ents) {
                const size_t n = std::char_traits<char>::length(en.e);
                if (html.compare(i, n, en.e) == 0) { out += en.r; i += n; done = true; break; }
            }
            if (!done) out += html[i++];
        } else {
            out += html[i++];
        }
    }
    while (!out.empty() && (out.back() == '\n' || out.back() == ' ')) out.pop_back();
    while (!out.empty() && out.front() == '\n') out.erase(0, 1);
    return out;
}

std::string uninstallKind(const std::string& source, bool appimage) {
    if (appimage) return "appimage";
    const std::string b = sourceBucket(source);
    if (b == "gnome-extension") return "gnome-ext";
    if (b == "system") return "system";
    return b;  // pulsar flatpak snap aur brew
}

Element metaColumn(const std::string& title, const Element& value) {
    return VStack({Label(title).secondary().font(TextStyle::Caption).lineLimit(1), value}).spacing(2).minWidth(90);
}

Element metaText(const std::string& v) {
    return Label(v).verbatim().weight(FontWeight::Semibold).lineLimit(1);
}

class DetailsPageImpl : public Page {
public:
    DetailsPageImpl(Context& ctx, std::string identifier, bool local)
        : c(ctx), m_id(std::move(identifier)), m_local(local) {
        body = VStack({loadingState(uikit::i18n::tr("Loading package information…"))}).spacing(16);
        root = ui::page({body}, nullptr);
        auto weak = std::weak_ptr<bool>(m_alive);
        c.backend->call("info", Obj().s("identifier", m_id).b("local", m_local).str(),
                        [this, weak](bool ok, const Json& data, const std::string& err) {
                            if (weak.expired()) return;
                            body.clear();
                            if (!ok) {
                                body.add(emptyState(Icon::Info, uikit::i18n::tr("Package information is not available"),
                                                    err == "backend_down" ? uikit::i18n::tr("The AppInstall service is not running.")
                                                                          : (err == "no_info" ? uikit::i18n::tr("I could not read this package.") : err)));
                                return;
                            }
                            m_info = data;
                            build();
                        });
    }

    Element view() override { return root; }

private:
    void build() {
        const Json& i = m_info;
        const std::string name = i["name"].str(m_id);
        const std::string display = i["display_name"].str(name);
        const std::string source = i["source"].str(m_local ? "local" : "");
        const bool installed = i["is_installed"].boolean();
        m_installed = installed;
        const bool appimage = i["is_appimage"].boolean();
        m_name = display.empty() ? name : display;

        // Header
        auto title = VStack({Label(m_name).verbatim().font(TextStyle::Title2).weight(FontWeight::Semibold).lineLimit(2)}).spacing(3);
        std::string sub = i["version"].str();
        const std::string dev = i["developer"].str();
        if (!dev.empty()) sub += (sub.empty() ? "" : " · ") + dev;
        if (!sub.empty()) title.add(Label(sub).verbatim().secondary().lineLimit(1));
        std::vector<Element> badges;
        if (!source.empty() && source != "local") badges.push_back(sourcePill(source));
        if (i["verified"].boolean()) badges.push_back(Label("Verified author").font(TextStyle::Caption).foreground(theme().colors.green));
        if (!i["shell_compat_badge"].str().empty() || i["is_shell_compatible"].type() == Json::Type::Bool) {
            const bool ok = i["is_shell_compatible"].boolean();
            badges.push_back(Label(ok ? uikit::i18n::tr("Compatible with your GNOME version") : uikit::i18n::tr("Version not verified for your GNOME"))
                                 .font(TextStyle::Caption).foreground(ok ? theme().colors.green : theme().colors.orange));
        }
        if (!badges.empty()) title.add(HStack(badges).spacing(8).align(Alignment::Center));

        const bool removable = installed && !m_local;  // a local file is always offered for (re)installing
        actionBtn = Button(removable ? uikit::i18n::tr("Uninstall") : m_local ? uikit::i18n::tr("Install") : uikit::i18n::tr("Get"))
                        .style(removable ? ButtonStyle::Destructive : ButtonStyle::Prominent);
        actionBtn.onClick([this, source, appimage, name] { onAction(source, appimage, name); });
        auto header = HStack({c.icons->make(i["icon"].str(), name, m_name, 72, source), title.fillWidth(), actionBtn})
                          .spacing(16).align(Alignment::Center);
        body.add(header);

        // Metadata
        std::vector<Element> metas;
        const bool hasReviews = !m_local && (sourceBucket(source) == "flatpak" || sourceBucket(source) == "gnome-extension");
        if (hasReviews) {  // the overall rating goes first in the quick-details bar once it has loaded
            ratingSlot = VStack({});
            ratingSlot.setHidden(true);
            metas.push_back(ratingSlot);
        }
        std::string fmt = i["ext"].str();
        if (m_local) {
            for (auto& ch : fmt) ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
        } else {
            fmt = source.empty() ? "" : sourceLabel(source);
        }
        if (!fmt.empty()) metas.push_back(metaColumn(uikit::i18n::tr("Format"), metaText(fmt)));
        if (!i["downloads"].isNull() && !i["downloads"].str().empty()) metas.push_back(metaColumn(uikit::i18n::tr("Downloads"), metaText(i["downloads"].str())));
        else if (i["downloads"].type() == Json::Type::Number) metas.push_back(metaColumn(uikit::i18n::tr("Downloads"), metaText(std::to_string(static_cast<long>(i["downloads"].number())))));
        if (!i["security_score"].isNull()) {
            std::string sc = i["security_score"].type() == Json::Type::Number ? std::to_string(static_cast<int>(i["security_score"].number())) : i["security_score"].str();
            if (!sc.empty()) metas.push_back(metaColumn(uikit::i18n::tr("Security"), metaText(sc + "/100")));
        }
        if (!dev.empty()) metas.push_back(metaColumn(uikit::i18n::tr("Developer"), metaText(dev)));
        if (!metas.empty()) {
            auto card = std::make_shared<FormCardView>();
            card->addChild(HStack(metas).spacing(28).padding(Insets(10, 14)).node());
            body.add(Element(card));
        }

        // Screenshots: small, tight thumbnails; a click opens the viewer with previous / next.
        const auto& shots = i["cached_screenshots"].array();
        if (!shots.empty()) {
            std::vector<std::string> paths;
            std::vector<Element> imgs;
            for (const auto& sh : shots)
                if (!sh.str().empty()) paths.push_back(sh.str());
            for (size_t n = 0; n < paths.size(); ++n) {
                auto data = ImageData::load(paths[n], 640);
                if (!data || data->height() <= 0) continue;
                const float w = std::clamp(170.0f * static_cast<float>(data->width()) / static_cast<float>(data->height()), 90.0f, 420.0f);
                auto thumb = ui::ClickRow({Image(data).contentMode(ContentMode::Fit).cornerRadius(CornerRadii(8)).flex(1)}).padding(Insets(0));
                thumb.width(w).height(170);
                thumb.onClick([this, paths, n] { showScreenshotViewer(paths, n); });
                imgs.push_back(thumb);
            }
            if (!imgs.empty())
                body.add(VStack({Label("Screenshots and demo").font(TextStyle::Headline).padding(Insets(0, 4)),
                                 ScrollView(HStack(imgs).spacing(4)).axes(ScrollAxes::Horizontal).height(180)}).spacing(6));
        }

        // Ratings and reviews (flatpak: ODRS, GNOME extensions: extensions.gnome.org; nothing for other sources)
        if (!m_local && (sourceBucket(source) == "flatpak" || sourceBucket(source) == "gnome-extension")) {
            reviewsHolder = VStack({}).spacing(8);
            body.add(reviewsHolder);
            loadReviews(source, i["app_id"].str(), i["uuid"].str());
        }

        // Description
        const std::string desc = i["description"].str();
        if (!desc.empty())
            body.add(VStack({Label("Information").font(TextStyle::Headline).padding(Insets(0, 4)),
                             Label(plainText(desc)).verbatim().lineLimit(0).padding(Insets(0, 4))}).spacing(6));

        // Security audit (Pulsar repos)
        const std::string summary = i["security_summary"].str();
        if (!summary.empty())
            body.add(ui::section("Security audit", {FormRow(Label(summary).verbatim().lineLimit(0))}));

        // README
        const std::string readme = i["readme_url"].str();
        if (!readme.empty() && source == "pulsar") {
            readmeLabel = Label("Loading README…").secondary().lineLimit(0);
            body.add(VStack({Label("README").font(TextStyle::Headline).padding(Insets(0, 4)), readmeLabel}).spacing(6));
            auto weak = std::weak_ptr<bool>(m_alive);
            c.backend->call("readme", Obj().s("url", readme).str(), [this, weak](bool ok, const Json& d, const std::string& e) {
                if (weak.expired()) return;
                std::string text = ok ? d["text"].str() : (uikit::i18n::message("Could not load README: {error}", {{"error", e}}));
                if (text.size() > 6000) text = text.substr(0, 6000) + "…";
                readmeLabel.setText(text);
            });
        }

        // Plugins (Flatpak add-ons)
        const auto& plugins = i["plugins"].array();
        if (!plugins.empty()) {
            std::vector<Element> rows;
            for (size_t n = 0; n < plugins.size() && n < 24; ++n) {
                const auto& p = plugins[n];
                const std::string pid = p["id"].str();
                const std::string pname = p["name"].str(pid);
                auto btn = Button(p["installed"].boolean() ? uikit::i18n::tr("Reinstall") : uikit::i18n::tr("Install")).onClick([this, pid, pname] { installPlugin(pid, pname); });
                rows.push_back(FormRow(HStack({c.icons->make(p["icon"].str(), pid, pname, 28),
                                               Label(pname).verbatim().lineLimit(1).fillWidth(), btn}).spacing(10).align(Alignment::Center)));
            }
            body.add(ui::section("Plugins and extensions", rows));
        }

        // Technical details
        std::string deps;
        for (const auto& d : i["dependencies"].array()) deps += (deps.empty() ? "" : ", ") + d.str();
        std::vector<Element> tech;
        if (!i["size"].str().empty()) tech.push_back(ui::infoRow("Installed size", i["size"].str()));
        if (!fmt.empty()) tech.push_back(ui::infoRow("Format", fmt));
        tech.push_back(ui::infoRow("Dependencies", deps.empty() ? uikit::i18n::tr("None") : deps));
        body.add(ui::section("Technical details", tech));

        // AUR
        if (i["is_aur"].boolean()) {
            auto review = Button(Icon::Document, "Review PKGBUILD…").onClick([this, name] { reviewPkgbuild(name, false); });
            body.add(VStack({Label("PKGBUILD").font(TextStyle::Headline).padding(Insets(0, 4)),
                             Label("This package is built from the AUR. Review the PKGBUILD before installing it: anything in it runs with your permissions.")
                                 .secondary().lineLimit(0),
                             HStack({review})}).spacing(6));
        }
    }

    static std::string stars(double v) {
        const int full = static_cast<int>(v + 0.5);
        std::string out;
        for (int n = 1; n <= 5; ++n) out += n <= full ? "★" : "☆";
        return out;
    }

    static std::string oneDecimal(double v) {
        char buf[16];
        std::snprintf(buf, sizeof buf, "%.1f", v);
        return buf;
    }

    void loadReviews(const std::string& source, const std::string& appId, const std::string& uuid) {
        reviewsHolder.add(loadingState(uikit::i18n::tr("Loading ratings and reviews…")));
        auto weak = std::weak_ptr<bool>(m_alive);
        c.backend->call("reviews", Obj().s("source", source).s("app_id", appId).s("uuid", uuid).str(),
                        [this, weak](bool ok, const Json& d, const std::string&) {
                            if (weak.expired()) return;
                            reviewsHolder.clear();
                            if (!ok) {
                                reviewsHolder.add(Label(uikit::i18n::tr("Could not load ratings and reviews.")).secondary());
                                return;
                            }
                            if (!d["supported"].boolean()) return;
                            showReviews(d);
                        });
    }

    void showReviews(const Json& d) {
        reviewsHolder.add(Label("Ratings and reviews").font(TextStyle::Headline).padding(Insets(0, 4)));
        const long count = static_cast<long>(d["count"].number());
        if (count > 0) {
            const double avg = d["rating"].number();
            ratingSlot.clear();
            ratingSlot.add(metaColumn(uikit::i18n::tr("Rating"),
                                      HStack({Label("★").verbatim().foreground(theme().colors.orange),
                                              Label(oneDecimal(avg)).verbatim().weight(FontWeight::Semibold),
                                              Label("(" + std::to_string(count) + ")").verbatim().secondary()})
                                          .spacing(4).align(Alignment::Center)));
            ratingSlot.setHidden(false);
        }
        std::vector<Element> rows;
        if (count > 0) {
            const double avg = d["rating"].number();
            auto big = VStack({Label(oneDecimal(avg)).verbatim().font(TextStyle::Title1).weight(FontWeight::Bold),
                               Label(stars(avg)).verbatim().foreground(theme().colors.orange),
                               Label(uikit::i18n::message("{count} ratings", {{"count", std::to_string(count)}})).secondary().font(TextStyle::Caption)})
                           .spacing(2).align(Alignment::Center).minWidth(110);
            std::vector<Element> bars;
            const auto& hist = d["histogram"].array();
            long peak = 1;
            for (const auto& h : hist) peak = std::max(peak, static_cast<long>(h.number()));
            for (int n = 5; n >= 1; --n) {
                const long v = static_cast<size_t>(n - 1) < hist.size() ? static_cast<long>(hist[static_cast<size_t>(n - 1)].number()) : 0;
                const float frac = static_cast<float>(v) / static_cast<float>(peak);
                auto bar = Canvas([frac](Painter& p, const Rect& r) {
                    p.fillRoundedRect(r, r.height / 2, theme().colors.fill);
                    if (frac > 0) p.fillRoundedRect({r.x, r.y, std::max(r.height, r.width * frac), r.height}, r.height / 2, theme().colors.orange);
                });
                bar.frame(180, 6);
                bars.push_back(HStack({Label(std::to_string(n)).verbatim().secondary().font(TextStyle::Caption).minWidth(10), bar,
                                       Label(std::to_string(v)).verbatim().secondary().font(TextStyle::Caption)})
                                   .spacing(8).align(Alignment::Center));
            }
            rows.push_back(FormRow(HStack({big, VStack(bars).spacing(3)}).spacing(20).align(Alignment::Center)));
        }
        const auto& list = d["reviews"].array();
        for (const auto& r : list) {
            const std::string author = r["author"].str(), date = r["date"].str(), title = r["title"].str(), text = r["text"].str();
            const double rate = r["rating"].number();
            std::vector<Element> head;
            head.push_back(Label(author.empty() ? uikit::i18n::tr("Anonymous") : author).verbatim().weight(FontWeight::Semibold).lineLimit(1));
            if (rate > 0) head.push_back(Label(stars(rate)).verbatim().foreground(theme().colors.orange));
            head.push_back(Spacer());
            if (!date.empty()) head.push_back(Label(date).verbatim().secondary().font(TextStyle::Caption));
            auto col = VStack({HStack(head).spacing(8).align(Alignment::Center)}).spacing(3);
            if (!title.empty()) col.add(Label(title).verbatim().weight(FontWeight::Medium).lineLimit(2));
            if (!text.empty() && text != title) col.add(Label(text).verbatim().lineLimit(8));
            rows.push_back(FormRow(col));
        }
        if (count == 0 && list.empty()) {
            rows.push_back(FormRow(Label(uikit::i18n::tr("There are no ratings or reviews for this app yet.")).secondary()));
        } else if (list.empty()) {
            rows.push_back(FormRow(Label(uikit::i18n::tr("There are no written reviews yet.")).secondary()));
        }
        reviewsHolder.add(ui::section("", rows));
        reviewsHolder.add(Label(uikit::i18n::message("Source: {source}", {{"source", d["source"].str()}})).verbatim().secondary()
                              .font(TextStyle::Caption).padding(Insets(0, 4)));
    }

    /// Larger view of the screenshots with previous / next buttons (and the arrow keys).
    void showScreenshotViewer(const std::vector<std::string>& paths, size_t start) {
        auto& win = c.app->createWindow({.title = m_name, .width = 980, .height = 680, .minWidth = 420, .minHeight = 320});
        Window* w = &win;
        auto index = std::make_shared<size_t>(start);
        auto holder = std::make_shared<VStack>(VStack({}));
        auto counter = std::make_shared<Label>(Label("").verbatim().secondary());
        auto prev = std::make_shared<Button>(Button(Icon::ChevronLeft));
        auto next = std::make_shared<Button>(Button(Icon::ChevronRight));
        auto render = std::make_shared<std::function<void()>>();
        *render = [=] {
            holder->clear();
            if (auto img = ImageData::load(paths[*index], 2000))
                holder->add(Image(img).contentMode(ContentMode::Fit).flex(1));
            counter->setText(std::to_string(*index + 1) + " / " + std::to_string(paths.size()));
            prev->setDisabled(*index == 0);
            next->setDisabled(*index + 1 >= paths.size());
        };
        auto go = [index, render, n = paths.size()](int delta) {
            const long v = static_cast<long>(*index) + delta;
            if (v < 0 || v >= static_cast<long>(n)) return;
            *index = static_cast<size_t>(v);
            (*render)();
        };
        prev->onClick([go] { go(-1); });
        next->onClick([go] { go(1); });
        win.onKey([go, w](const KeyEvent& e) {
            if (e.key == Key::Left) return go(-1), true;
            if (e.key == Key::Right) return go(1), true;
            if (e.key == Key::Escape) return w->close(), true;
            return false;
        });
        if (paths.size() < 2) {
            prev->setHidden(true);
            next->setHidden(true);
        }
        win.setContent(VStack({holder->flex(1), HStack({Spacer(), *prev, *counter, *next, Spacer()}).spacing(12).align(Alignment::Center)})
                           .spacing(10).padding(14));
        (*render)();
    }

    void onAction(const std::string& source, bool appimage, const std::string& name) {
        if (m_installed && !m_local) {
            const std::string kind = uninstallKind(source, appimage);
            std::string target = name;
            if (kind == "pulsar" && !m_info["pulsar_id"].str().empty()) target = m_info["pulsar_id"].str();
            if (kind == "gnome-ext" && !m_info["uuid"].str().empty()) target = m_info["uuid"].str();
            ui::confirm(ui::Anchor(actionBtn), uikit::i18n::message("Uninstall {name}?", {{"name", m_name}}),
                        uikit::i18n::tr("The app and its package will be removed from your system."), uikit::i18n::tr("Uninstall"),
                        [this, kind, target] { runUninstall(kind, target); });
            return;
        }
        if (appimage) {
            showAppImageDialog(c, m_id, [this] { markInstalled(true); });
            return;
        }
        if (m_info["is_aur"].boolean()) {
            reviewPkgbuild(name, true);
            return;
        }
        runInstall();
    }

    void runInstall() {
        OperationSpec s;
        s.title = uikit::i18n::message("Installing {name}…", {{"name", m_name}});
        s.op = "install";
        s.doneText = uikit::i18n::message("{name} was installed successfully.", {{"name", m_name}});
        s.args = Obj().s("identifier", m_id).str();
        auto weak = std::weak_ptr<bool>(m_alive);
        s.onFinish = [this, weak](bool ok, const Json&) {
            c.requestInstalledRefresh();
            if (!weak.expired() && ok) markInstalled(true);
        };
        c.ops->start(std::move(s));
    }

    void runUninstall(const std::string& kind, const std::string& target) {
        OperationSpec s;
        s.title = uikit::i18n::message("Uninstalling {name}…", {{"name", m_name}});
        s.op = "uninstall";
        s.args = Obj().s("kind", kind).s("name", target).str();
        auto weak = std::weak_ptr<bool>(m_alive);
        s.onFinish = [this, weak](bool ok, const Json&) {
            c.requestInstalledRefresh();
            if (!weak.expired() && ok) markInstalled(false);
        };
        c.ops->start(std::move(s));
    }

    void installPlugin(const std::string& id, const std::string& name) {
        OperationSpec s;
        s.title = uikit::i18n::message("Installing plugin {name}…", {{"name", name}});
        s.op = "install.plugin";
        s.args = Obj().s("id", id).s("name", name).str();
        c.ops->start(std::move(s));
    }

    void reviewPkgbuild(const std::string& name, bool thenInstall) {
        c.backend->call("aur.pkgbuild", Obj().s("name", name).str(), [this, name, thenInstall](bool ok, const Json& d, const std::string& e) {
            if (!ok || d["pkgbuild"].str().empty()) {
                ui::message(ui::Anchor(actionBtn), uikit::i18n::tr("Could not read the PKGBUILD"), e.empty() ? uikit::i18n::tr("The AUR did not return it.") : e);
                return;
            }
            showPkgbuildDialog(c, name, d["pkgbuild"].str(), thenInstall ? std::function<void()>([this] { runInstall(); }) : std::function<void()>());
        });
    }

    void markInstalled(bool installed) {
        m_installed = installed;
        const bool removable = installed && !m_local;
        // A package file that has just been installed shows "Installed" (it is not offered for removal here).
        const bool localDone = installed && m_local;
        actionBtn.setTitle(localDone ? uikit::i18n::tr("Installed")
                                     : removable ? uikit::i18n::tr("Uninstall") : m_local ? uikit::i18n::tr("Install") : uikit::i18n::tr("Get"));
        actionBtn.style(localDone ? ButtonStyle::Default : removable ? ButtonStyle::Destructive : ButtonStyle::Prominent);
        actionBtn.setDisabled(localDone);
    }

    Context& c;
    std::string m_id, m_name;
    bool m_local;
    Json m_info;
    bool m_installed = false;
    std::shared_ptr<bool> m_alive = std::make_shared<bool>(true);
    VStack body{{}};
    Element root;
    Button actionBtn{"Get"};
    Label readmeLabel{""};
    VStack reviewsHolder{{}};
    VStack ratingSlot{{}};
};

}  // namespace

std::shared_ptr<Page> makeDetailsPage(Context& ctx, const std::string& identifier, bool local) {
    return std::make_shared<DetailsPageImpl>(ctx, identifier, local);
}

}  // namespace ai
