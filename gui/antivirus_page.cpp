// Antivirus (ClamAV): status, install, definitions, scans and what to do with threats.
#include "jsonw.hpp"
#include "operations.hpp"
#include "page.hpp"

using namespace uikit;

namespace ai {

namespace {

class AntivirusPageImpl : public Page {
public:
    explicit AntivirusPageImpl(Context& ctx) : c(ctx) {
        statusLabel = Label("Checking ClamAV…").secondary();
        installBtn = Button(Icon::ArrowDownCircle, "Install ClamAV").style(ButtonStyle::Prominent).onClick([this] { installClam(); });
        installBtn.setHidden(true);
        auto statusCard = ui::section("Antivirus status", {FormRow(HStack({statusLabel, Spacer(), installBtn}).spacing(8).align(Alignment::Center))});

        scanType = SegmentedControl({uikit::i18n::tr("Quick"), uikit::i18n::tr("Full"), uikit::i18n::tr("Custom")}, 0).onChange([this](int i) { m_type = i; refreshType(); });
        typeInfo = Label("").secondary().font(TextStyle::Caption).lineLimit(0);
        customPath = Label("").verbatim().secondary().font(TextStyle::Caption).lineLimit(1);
        chooseBtn = Button(Icon::Folder, "Choose folder…").onClick([this] {
            c.app->openFolder([this](std::vector<std::string> dirs) {
                if (!dirs.empty()) { m_custom = dirs[0]; refreshType(); }
            }, c.window);
        });
        chooseBtn.setHidden(true);
        auto cfg = ui::section("Scan settings", {
            FormRow(VStack({scanType, typeInfo, HStack({chooseBtn, customPath}).spacing(8).align(Alignment::Center)}).spacing(8)),
            FormRow("Update definitions before scanning", Toggle("", true).onChange([this](bool on) { m_updateFirst = on; }), uikit::i18n::tr("Download the latest virus definitions")),
            FormRow("Deep scan", Toggle("", false).onChange([this](bool on) { m_deep = on; }), uikit::i18n::tr("Include archives and heuristic analysis")),
        });
        updateBtn = Button(Icon::Repeat, "Update").onClick([this] { updateDefs(nullptr); });
        scanBtn = Button(Icon::Shield, "Start scan").style(ButtonStyle::Prominent).onClick([this] { startScan(); });
        cancelBtn = Button("Cancel scan").onClick([this] { if (m_scan) m_scan->cancel(); });
        cancelBtn.setHidden(true);
        bar = ProgressBar(0.0f);
        bar.setHidden(true);
        status = Label("Ready to scan").secondary();
        threats = VStack({}).spacing(8);
        logLabel = Label("").verbatim().font(TextStyle::Caption).secondary().lineLimit(0);
        root = ui::page({ui::hero(Icon::Shield, theme().colors.red, uikit::i18n::tr("Scan your system for viruses"), uikit::i18n::tr("Protect your system with antivirus scans.")),
                         statusCard, cfg, HStack({updateBtn, scanBtn, cancelBtn, Spacer()}).spacing(10), bar, status, threats, logLabel}, nullptr);
        refreshType();
    }

    Element view() override { return root; }

    void onShow() override { if (!m_checked) checkStatus(); }

private:
    void refreshType() {
        const std::string texts[] = {uikit::i18n::tr("Important user folders (~, /tmp, /var/tmp)"), uikit::i18n::tr("The whole system (it can take a long time)"),
                                    uikit::i18n::tr("Pick the folder you want to scan")};
        typeInfo.setText(texts[m_type]);
        chooseBtn.setHidden(m_type != 2);
        customPath.setText(m_custom);
    }

    void checkStatus() {
        m_checked = true;
        c.backend->call("antivirus.status", "{}", [this](bool ok, const Json& d, const std::string&) {
            m_installed = ok && d["installed"].boolean();
            if (m_installed) statusLabel.setText(uikit::i18n::message("ClamAV installed · {version}", {{"version", d["version"].str()}}));
            else statusLabel.setText("ClamAV is not installed");
            installBtn.setHidden(m_installed);
            scanBtn.setDisabled(!m_installed);
            updateBtn.setDisabled(!m_installed);
        });
    }

    void installClam() {
        OperationSpec s;
        s.title = uikit::i18n::tr("Installing ClamAV…");
        s.op = "antivirus.install";
        s.onFinish = [this](bool ok, const Json&) { if (ok) { m_checked = false; checkStatus(); } };
        c.ops->start(std::move(s));
    }

    void updateDefs(std::function<void()> next) {
        OperationSpec s;
        s.title = uikit::i18n::tr("Updating virus definitions…");
        s.op = "antivirus.update";
        status.setText(uikit::i18n::tr("Updating virus definitions…"));
        updateBtn.setDisabled(true);
        s.onFinish = [this, next](bool ok, const Json&) {
            updateBtn.setDisabled(!m_installed);
            // The operation row disappears when it ends: leave the outcome written on the page.
            status.setText(ok ? uikit::i18n::tr("Virus definitions are up to date.") : uikit::i18n::tr("The virus definitions were not updated."));
            if (ok && next) next();
        };
        c.ops->start(std::move(s));
    }

    void startScan() {
        if (m_type == 2 && m_custom.empty()) {
            ui::message(ui::Anchor(scanBtn), uikit::i18n::tr("Choose a folder"), uikit::i18n::tr("Pick the folder you want me to scan first."));
            return;
        }
        if (m_updateFirst) {
            updateDefs([this] { doScan(); });
            return;
        }
        doScan();
    }

    void doScan() {
        std::vector<std::string> paths;
        if (m_type == 0) {
            const char* home = std::getenv("HOME");
            paths = {home ? home : "/root", "/tmp", "/var/tmp"};
        } else if (m_type == 1) {
            paths = {"/"};
        } else {
            paths = {m_custom};
        }
        scanBtn.setDisabled(true);
        cancelBtn.setHidden(false);
        bar.setHidden(false);
        bar.setValue(std::nullopt);
        threats.clear();
        m_infected.clear();
        m_logText.clear();
        logLabel.setText("");
        status.setText(uikit::i18n::tr("Scanning for viruses…"));
        Handlers h;
        h.progress = [this](double v) { bar.setValue(static_cast<float>(v)); };
        h.log = [this](const std::string& line) {
            if (line.find("FOUND") != std::string::npos) {
                const auto pos = line.rfind(':');
                m_infected.push_back(pos == std::string::npos ? line : line.substr(0, pos));
            }
            m_logText += line + "\n";
            if (m_logText.size() > 4000) m_logText = m_logText.substr(m_logText.size() - 4000);
            logLabel.setText(m_logText);
        };
        h.done = [this](bool ok, const Json& d, const std::string& err) {
            scanBtn.setDisabled(false);
            cancelBtn.setHidden(true);
            bar.setHidden(true);
            if (!ok) {
                status.setText(err == "cancelled" ? uikit::i18n::tr("Scan cancelled") : uikit::i18n::message("The scan failed: {error}", {{"error", err}}));
                return;
            }
            const int count = static_cast<int>(d["count"].number());
            status.setText(uikit::i18n::message("Scan finished. Files scanned: {files} · threats: {threats}",
                                              {{"files", std::to_string(static_cast<long>(d["scanned"].number()))}, {"threats", std::to_string(count)}}));
            if (count > 0) showThreats();
        };
        m_scan = c.backend->call("antivirus.scan", Obj().list("paths", paths).b("deep", m_deep).str(), std::move(h));
    }

    void showThreats() {
        threats.clear();
        std::vector<Element> rows;
        for (const auto& f : m_infected) rows.push_back(FormRow(Label(f).verbatim().lineLimit(2).foreground(theme().colors.red)));
        threats.add(ui::section("Threats found", rows));
        auto quarantine = Button(Icon::Lock, "Quarantine").onClick([this] { act("quarantine"); });
        auto del = Button(Icon::Trash, "Delete").style(ButtonStyle::Destructive).onClick([this] { act("delete"); });
        threats.add(HStack({quarantine, del, Spacer()}).spacing(8));
    }

    void act(const std::string& action) {
        c.backend->call("antivirus.threats", Obj().s("action", action).list("files", m_infected).str(),
                        [this, action](bool ok, const Json& d, const std::string& err) {
                            threats.clear();
                            if (!ok) { status.setText(err); return; }
                            const auto failed = d["failed"].array().size();
                            const std::string n = std::to_string(d["done"].array().size());
                            std::string text = action == "delete" ? uikit::i18n::message("{n} files deleted", {{"n", n}}) : uikit::i18n::message("{n} files moved to quarantine", {{"n", n}});
                            if (failed) text += " · " + uikit::i18n::message("{n} failed", {{"n", std::to_string(failed)}});
                            status.setText(text);
                            m_infected.clear();
                        });
    }

    Context& c;
    Label statusLabel{""}, typeInfo{""}, customPath{""}, status{""}, logLabel{""};
    Button installBtn{""}, chooseBtn{""}, updateBtn{""}, scanBtn{""}, cancelBtn{""};
    SegmentedControl scanType{SegmentedControl({"a"}, 0)};
    ProgressBar bar{ProgressBar(0.0f)};
    VStack threats{{}};
    Element root;
    int m_type = 0;
    std::string m_custom, m_logText;
    std::vector<std::string> m_infected;
    bool m_deep = false, m_updateFirst = true, m_installed = false, m_checked = false;
    std::shared_ptr<Call> m_scan;
};

}  // namespace

std::shared_ptr<Page> makeAntivirusPage(Context& ctx) { return std::make_shared<AntivirusPageImpl>(ctx); }

}  // namespace ai
