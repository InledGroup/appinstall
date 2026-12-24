#include "page.hpp"

#include <uikit/app_icons.hpp>

#include <cstdlib>
#include "jsonw.hpp"

using namespace uikit;

namespace ai {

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
