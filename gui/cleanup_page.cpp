// System cleanup: analyse and remove caches, logs, orphan packages.
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

using namespace uikit;

namespace ai {

namespace {

struct Dir {
    const char* path;
    std::string title;
    bool on;
};

const std::vector<Dir>& dirs() {
    static const std::vector<Dir> d = {
        {"~/.cache", uikit::i18n::tr("User application cache"), true},
        {"~/.local/share/Trash", uikit::i18n::tr("User trash"), false},
        {"/tmp", uikit::i18n::tr("System temporary files"), true},
        {"~/.thumbnails", uikit::i18n::tr("Image thumbnails"), true},
        {"/var/tmp", uikit::i18n::tr("Variable temporary files"), false},
        {"~/.config/*/logs", uikit::i18n::tr("Application logs"), true},
        {"/var/log", uikit::i18n::tr("System logs (needs privileges)"), false},
        {"~/.local/share/recently-used.xbel", uikit::i18n::tr("Recent files list"), false},
    };
    return d;
}

class CleanupPageImpl : public Page {
public:
    explicit CleanupPageImpl(Context& ctx) : c(ctx) {
        for (const auto& d : dirs()) m_dirs.push_back(d.on);
        std::vector<Element> rows;
        for (size_t i = 0; i < m_dirs.size(); ++i) {
            rows.push_back(FormRow(dirs()[i].title, Toggle("", dirs()[i].on).onChange([this, i](bool on) { m_dirs[i] = on; reset(); }), dirs()[i].path));
        }
        std::vector<Element> adv = {
            FormRow("Remove orphan packages", Toggle("", true).onChange([this](bool on) { m_orphans = on; reset(); }), uikit::i18n::tr("Packages nobody needs any more")),
            FormRow("Clean the package cache", Toggle("", true).onChange([this](bool on) { m_cache = on; reset(); }), uikit::i18n::tr("Downloaded installation files")),
        };
        analyze = Button(Icon::Magnifier, "Analyse").onClick([this] { run(true); });
        clean = Button(Icon::Trash, "Clean now").style(ButtonStyle::Prominent).onClick([this] {
            ui::confirm(ui::Anchor(clean), uikit::i18n::tr("Clean the system?"),
                        uikit::i18n::message("About {size} will be freed. This cannot be undone.", {{"size", ui::formatBytes(static_cast<double>(m_size))}}),
                        uikit::i18n::tr("Clean"), [this] { run(false); });
        });
        clean.setDisabled(true);
        bar = ProgressBar(0.0f);
        bar.setHidden(true);
        status = Label("Choose what to clean and press Analyse").secondary();
        root = ui::page({ui::hero(Icon::Trash, theme().colors.green, uikit::i18n::tr("System cleanup"), uikit::i18n::tr("Tell me what to clean and I will leave your system tidy.")),
                         ui::section("Folders to clean", rows), ui::section("Advanced options", adv),
                         HStack({analyze, clean, Spacer()}).spacing(10), bar, status}, nullptr);
    }
    Element view() override { return root; }

private:
    void reset() {
        m_size = 0;
        clean.setDisabled(true);
        status.setText("Choose what to clean and press Analyse");
    }

    std::vector<std::string> selected() const {
        std::vector<std::string> out;
        for (size_t i = 0; i < m_dirs.size(); ++i)
            if (m_dirs[i]) out.push_back(dirs()[i].path);
        return out;
    }

    void run(bool dry) {
        analyze.setDisabled(true);
        clean.setDisabled(true);
        bar.setHidden(false);
        bar.setValue(0.0f);
        status.setText(dry ? uikit::i18n::tr("Analysing files…") : uikit::i18n::tr("Cleaning files…"));
        Handlers h;
        h.progress = [this](double v) { bar.setValue(static_cast<float>(v)); };
        h.done = [this, dry](bool ok, const Json& d, const std::string& err) {
            analyze.setDisabled(false);
            bar.setHidden(true);
            if (!ok) {
                status.setText(uikit::i18n::message("Cleanup failed: {error}", {{"error", err}}));
                return;
            }
            const long size = static_cast<long>(d["size"].number());
            if (dry) {
                m_size = size;
                status.setText(uikit::i18n::message("Analysis finished. You can free: {size}", {{"size", ui::formatBytes(static_cast<double>(size))}}));
                clean.setDisabled(size <= 0);
            } else {
                status.setText(uikit::i18n::message("Cleanup finished. Space freed: {size}", {{"size", ui::formatBytes(static_cast<double>(size))}}));
                m_size = 0;
            }
        };
        c.backend->call("cleanup.run", Obj().list("dirs", selected()).b("orphans", m_orphans).b("cache", m_cache).b("dry", dry).str(), std::move(h));
    }

    Context& c;
    std::vector<bool> m_dirs;
    bool m_orphans = true, m_cache = true;
    long m_size = 0;
    Button analyze{""}, clean{""};
    ProgressBar bar{ProgressBar(0.0f)};
    Label status{""};
    Element root;
};

}  // namespace

std::shared_ptr<Page> makeCleanupPage(Context& ctx) { return std::make_shared<CleanupPageImpl>(ctx); }

}  // namespace ai
