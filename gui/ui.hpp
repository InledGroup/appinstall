// UI building blocks for AppInstall (derived from the System Settings helpers: cards, click rows, tiles, popovers).
#pragma once

#include <uikit/uikit.hpp>
#include <uikit/ui_translation.hpp>

#include <functional>
#include <string>
#include <vector>

namespace ui {

struct Option {
    std::string label;
    std::string value;
};

uikit::FormRow infoRow(const std::string& title, const std::string& value);
uikit::Element section(const std::string& title, const std::vector<uikit::Element>& rows, const std::string& footer = {});

/// A card whose rows are replaced as data changes. Shows `emptyText` when empty.
class DynamicSection {
public:
    DynamicSection(const std::string& title, std::string emptyText, const std::string& footer = {});
    void setRows(const std::vector<uikit::Element>& rows);
    void setTitle(const std::string& title);
    void setAccessory(const uikit::Element& accessory);
    void setHidden(bool hidden) { m_root.setHidden(hidden); }
    [[nodiscard]] const uikit::VStack& root() const { return m_root; }
    [[nodiscard]] uikit::Element element() const { return m_root; }

private:
    uikit::VStack m_root;
    uikit::Label m_title;
    uikit::HStack m_titleLine;
    std::shared_ptr<uikit::FormCardView> m_card;
    std::string m_emptyText;
};

/// Clickable row with hover / press feedback. Controls inside it keep their own clicks.
class ClickRowView : public uikit::StackView {
public:
    ClickRowView();
    void setOnClick(std::function<void()> fn) { m_onClick = std::move(fn); }
    void setChevron(bool chevron);
    void setSelected(bool selected);

    void draw(uikit::Painter& p) override;
    void drawOverlay(uikit::Painter& p) override;
    [[nodiscard]] bool isInteractive() const override { return true; }
    [[nodiscard]] bool acceptsFocus() const override { return true; }
    bool onPointerDown(const uikit::PointerEvent& e) override;
    void onPointerUp(const uikit::PointerEvent& e) override;
    bool onKeyDown(const uikit::KeyEvent& e) override;
    void onHoverChanged(bool) override { invalidate(); }
    void onPressedChanged(bool) override { invalidate(); }
    void onFocusChanged(bool) override { invalidate(); }

private:
    std::function<void()> m_onClick;
    bool m_chevron = false;
    bool m_selected = false;
};

class ClickRow : public uikit::detail::ContainerHandle<ClickRow, ClickRowView> {
public:
    ClickRow(std::initializer_list<uikit::Element> children = {});  // NOLINT
    explicit ClickRow(const std::vector<uikit::Element>& children);
    ClickRow& onClick(std::function<void()> fn) {
        return apply([&](ClickRowView& n) { n.setOnClick(std::move(fn)); });
    }
    ClickRow& chevron(bool c = true) { return apply([&](ClickRowView& n) { n.setChevron(c); }); }
    ClickRow& selected(bool s = true) { return apply([&](ClickRowView& n) { n.setSelected(s); }); }
};

uikit::Canvas tile(uikit::Icon icon, uikit::Color color, float size = 22);
/// Generic icon of the active theme for something without its own icon (kind: extension, system, flatpak...).
std::shared_ptr<uikit::ImageData> genericIcon(const std::string& kind, int size = 64);
/// The application's icon from the system theme (by name), falling back to a letter tile.
uikit::Canvas appTile(const std::string& name, float size = 22);
/// An icon from a file (cached download or desktop icon path), falling back to the letter tile.
uikit::Canvas fileTile(const std::string& path, const std::string& name, float size = 22);
uikit::Canvas glyph(uikit::Icon icon, float size = 16, bool secondary = true);
uikit::Element hero(uikit::Icon icon, uikit::Color color, const std::string& title, const std::string& description);
uikit::Element ellipsisLabel(const std::string& text, uikit::TextStyle style = uikit::TextStyle::Body, bool secondary = false);
std::string ellipsize(const std::string& text, float maxWidth, uikit::TextStyle style = uikit::TextStyle::Body);
uikit::Element fitRow(const uikit::Element& lead, const std::vector<uikit::Element>& controls);
uikit::Element flow(const std::vector<uikit::Element>& items, float spacing = 8);
uikit::Element page(const std::vector<uikit::Element>& sections, std::shared_ptr<void> model = {});
uikit::Element unavailable(uikit::Icon icon, const std::string& title, const std::string& message);

/// Weak reference to a widget for anchoring a popover from inside its own callback.
class Anchor {
public:
    template <class H>
    explicit Anchor(const H& handle) : m_widget(handle.node()) {}
    operator uikit::Element() const { return uikit::Element(m_widget.lock()); }  // NOLINT

private:
    std::weak_ptr<uikit::Widget> m_widget;
};

void chooseFromList(const uikit::Element& anchor, const std::vector<Option>& items,
                    std::function<void(const std::string&)> onPick, const std::string& placeholder = "Search");
void message(const uikit::Element& anchor, const std::string& title, const std::string& text);
void confirm(const uikit::Element& anchor, const std::string& title, const std::string& text,
             const std::string& action, std::function<void()> onConfirm, bool destructive = true);

std::string formatDuration(std::int64_t seconds);
std::string formatBytes(double bytes);
std::string lower(std::string s);
std::string trim(const std::string& s);
std::vector<std::string> split(const std::string& s, char sep);

}  // namespace ui
