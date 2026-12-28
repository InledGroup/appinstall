#pragma once

#include "context.hpp"

namespace ai {

/// One screen of the app. Pages live as long as the window; `onShow` runs every time it becomes visible.
class Page : public std::enable_shared_from_this<Page> {
public:
    virtual ~Page() = default;
    virtual uikit::Element view() = 0;
    virtual void onShow() {}
};

std::shared_ptr<Page> makeStorePage(Context& ctx);
std::shared_ptr<Page> makeInstalledPage(Context& ctx);
std::shared_ptr<Page> makeUpdatesPage(Context& ctx);
std::shared_ptr<Page> makeCleanupPage(Context& ctx);
std::shared_ptr<Page> makeAntivirusPage(Context& ctx);
std::shared_ptr<Page> makeReposPage(Context& ctx);
std::shared_ptr<Page> makeLocalPage(Context& ctx);
std::shared_ptr<Page> makeExtensionsPage(Context& ctx);
std::shared_ptr<Page> makeDetailsPage(Context& ctx, const std::string& identifier, bool local);

/// Search page entry point used by the toolbar.
class StorePage : public Page {
public:
    virtual void search(const std::string& query) = 0;
};

// Dialogs (dialogs.cpp)
void showPwaDialog(Context& ctx, const std::string& initialUrl = {});
void showAppImageDialog(Context& ctx, const std::string& path, std::function<void()> afterInstall = {});
void showPriorityDialog(Context& ctx);
void showAboutDialog(Context& ctx);
void showAurSourceDialog(Context& ctx);
void showVaurNoticeDialog(Context& ctx);
void showSourcesDialog(Context& ctx, std::function<void()> changed);
void showPkgbuildDialog(Context& ctx, const std::string& name, const std::string& pkgbuild, std::function<void()> install);
void showUpdateDialog(Context& ctx, bool newer, const std::string& latest, const std::string& url, bool error);

/// Common pieces (common.cpp)
uikit::Element sourcePill(const std::string& source);
uikit::Element emptyState(uikit::Icon icon, const std::string& title, const std::string& text);
uikit::Element loadingState(const std::string& text);
/// Maps raw sources (pacman/apt/dnf/aur/…) to the filter bucket shown to the user.
std::string sourceBucket(const std::string& source);

}  // namespace ai
