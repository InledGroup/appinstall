// State shared by every page: the window, the bridge client, what the system offers, and navigation.
#pragma once

#include "backend.hpp"
#include "ui.hpp"

#include <uikit/uikit.hpp>

#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace ai {

struct SystemInfo {
    std::string version;
    std::string pm;  // pacman | apt | dnf
    bool flatpak = false, snap = false, aur = false, brew = false, gnome = false, online = true;
    bool autoUpdate = true;
    std::string aurSource = "vaur";  // vaur (AI-verified AUR, default) | aur (classic)
    bool aurNotice = false;           // show the one-time 'AppInstall now uses VAUR' message
    std::vector<std::string> priority;
};

/// Request to run something long: shows up in the operation bar with progress, log and cancel.
struct OperationSpec {
    std::string title;      // "Installing Firefox…"
    std::string op;
    std::string args;       // JSON object
    std::string doneText;   // shown on success
    bool cancellable = true;
    std::function<void(bool ok, const Json& data)> onFinish;
};

class Operations;
class Icons;

struct Context {
    uikit::App* app = nullptr;
    uikit::Window* window = nullptr;
    Backend* backend = nullptr;
    Operations* ops = nullptr;
    Icons* icons = nullptr;
    SystemInfo info;

    std::function<void(const std::string& page)> navigate;                     // "store", "installed"…
    std::function<void(const std::string& identifier, bool local)> openDetails;  // package page
    std::function<void()> requestInstalledRefresh;
    std::function<void()> requestUpdatesRefresh;

    [[nodiscard]] uikit::Element anchor() const { return anchorEl; }
    uikit::Element anchorEl;  // any mounted widget: popovers / clipboard hang off it
    void copyToClipboard(const std::string& text) const;
    void openUrl(const std::string& url) const;
};

/// Source badge text and colour (pulsar, flatpak…).
std::string sourceLabel(const std::string& source);
/// Desktop notification (org.freedesktop.Notifications) without blocking the UI; silent if no daemon runs.
void notifyDesktop(const std::string& summary, const std::string& body);
uikit::Color sourceColor(const std::string& source);

}  // namespace ai
