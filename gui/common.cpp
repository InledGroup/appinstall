#include "page.hpp"

#include <uikit/app_icons.hpp>

#include <cstdlib>
#include <fcntl.h>
#include <sys/wait.h>
#include <unistd.h>
#include "jsonw.hpp"

using namespace uikit;

namespace ai {

namespace {
// GVariant text form of a string ('...' with \ and ' escaped), so any package name is passed safely.
std::string gvString(const std::string& s) {
    std::string o = "'";
    for (char ch : s) {
        if (ch == '\\' || ch == '\'') o += '\\';
        o += (ch == '\n') ? ' ' : ch;
    }
    return o + "'";
}
}  // namespace

void notifyDesktop(const std::string& summary, const std::string& body) {
    const pid_t child = fork();
    if (child < 0) return;
    if (child == 0) {
        if (fork() != 0) _exit(0);  // detach: no zombie, the UI never waits for the notification daemon
        const int dn = open("/dev/null", O_RDWR);
        if (dn >= 0) { dup2(dn, 0); dup2(dn, 1); dup2(dn, 2); }
        const std::string s = gvString(summary), b = gvString(body);
        execlp("gdbus", "gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications", "--object-path",
               "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify", "'AppInstall'", "0",
               "'es.inled.AppInstall'", s.c_str(), b.c_str(), "[]", "{}", "6000", static_cast<char*>(nullptr));
        execlp("notify-send", "notify-send", "-a", "AppInstall", "-i", "es.inled.AppInstall", summary.c_str(), body.c_str(),
               static_cast<char*>(nullptr));
        _exit(127);
    }
    waitpid(child, nullptr, 0);
}

std::string sourceBucket(const std::string& s) {
    if (s == "pacman" || s == "apt" || s == "dnf" || s == "system" || s == "official") return "system";
    if (s == "gnome-extension" || s == "gnome-ext") return "gnome-extension";
    return s;
}

std::string sourceLabel(const std::string& source) {
    const std::string b = sourceBucket(source);
    if (b == "system") return uikit::i18n::tr("System");
    if (b == "pulsar") return "Pulsar";
    if (b == "flatpak") return "Flatpak";
    if (b == "snap") return "Snap";
    if (b == "aur") return "AUR";
    if (b == "brew") return "Homebrew";
    if (b == "gnome-extension") return uikit::i18n::tr("Extension");
    return source;
}

Color sourceColor(const std::string& source) {
    const auto& c = theme().colors;
    const std::string b = sourceBucket(source);
    if (b == "pulsar") return c.purple;
    if (b == "flatpak") return c.blue;
    if (b == "snap") return c.orange;
    if (b == "aur") return c.indigo;
    if (b == "brew") return c.yellow;
    if (b == "gnome-extension") return c.green;
    return c.gray;
}

Element sourcePill(const std::string& source) {
    const Color col = sourceColor(source);
    return Label(sourceLabel(source)).verbatim().font(TextStyle::Caption).weight(FontWeight::Semibold).foreground(col)
        .padding(Insets(2, 8)).background(col.withAlpha(0.16f)).cornerRadius(CornerRadii(8));
}

Element emptyState(Icon icon, const std::string& title, const std::string& text) {
    return VStack({ui::unavailable(icon, title, text)}).padding(40).align(Alignment::Center);
}

Element loadingState(const std::string& text) {
    return VStack({ProgressSpinner(), Label(text).secondary()}).spacing(10).padding(40).align(Alignment::Center);
}

void Context::copyToClipboard(const std::string& text) const {
    if (auto w = anchorEl.widget()) {
        if (auto* h = w->host()) h->setClipboardText(text);
    }
}

void Context::openUrl(const std::string& url) const {
    backend->call("open_url", Obj().s("url", url).str(), [](bool, const Json&, const std::string&) {});
}

}  // namespace ai
