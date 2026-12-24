#include "ui.hpp"
#include <uikit/app_icons.hpp>
#include <uikit/ui_translation.hpp>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <map>

using namespace uikit;

namespace ui {

// Layout helpers that keep controls inside their container -----------------------------------------------------

namespace {

constexpr float kPageWidth = 640;
constexpr float kRowGap = 12;
constexpr float kControlGap = 8;
constexpr float kStackGap = 6;
constexpr float kMinLeadWidth = 170;  // the text keeps at least this much beside the controls, else they wrap below

std::vector<size_t> characterStarts(const std::string& text) {
    std::vector<size_t> cuts;
    for (size_t i = 0; i < text.size(); ++i) {
        if ((static_cast<unsigned char>(text[i]) & 0xC0) != 0x80) cuts.push_back(i);
    }
    return cuts;
}

/// Longest prefix of `text` (whole characters) that, followed by an ellipsis, satisfies `fits`.
template <class Fits>
std::string cutToFit(const std::string& text, Fits fits) {
    const auto cuts = characterStarts(text);
    size_t lo = 0, hi = cuts.size();
    while (lo < hi) {
        const size_t mid = (lo + hi + 1) / 2;
        if (fits(text.substr(0, cuts[mid - 1]) + "…")) lo = mid;
        else hi = mid - 1;
    }
    return (lo == 0 ? std::string() : text.substr(0, cuts[lo - 1])) + "…";
}

class EllipsisLabelView : public Widget {
public:
    EllipsisLabelView(std::string text, TextStyle style, bool secondary)
        : m_probe(std::make_shared<LabelView>(std::move(text))) {
        m_probe->setTextStyle(style);
        if (secondary) m_probe->setColorRole(LabelColor::Secondary);
    }
    Size measureContent(Size available) override {
        const Size natural = m_probe->measure({kInfinity, kInfinity});
        return {std::isfinite(available.width) ? std::min(natural.width, available.width) : natural.width, natural.height};
    }
    void draw(Painter& p) override {
        const Rect r = contentRect();
        const std::string& full = m_probe->text();
        const Font f = m_probe->font();
        std::string shown = full;
        if (p.measureText(full, f) > r.width + 0.5f)
            shown = cutToFit(full, [&](const std::string& t) { return p.measureText(t, f) <= r.width; });
        p.drawText(shown, r, f, m_probe->textColor());
    }

private:
    std::shared_ptr<LabelView> m_probe;
};

/// Text and controls on one row, see fitRow(). Children: the lead first, then the controls.
class FitRowView : public Widget {
public:
    bool expandsContent(Axis axis) const override { return axis == Axis::Horizontal; }
    Size measureContent(Size available) override {
        const Plan plan = solve(available.width);
        return {std::isfinite(available.width) ? available.width : plan.naturalWidth, plan.height};
    }
    void arrangeContent(const Rect& r) override {
        const Plan plan = solve(r.width);
        const auto& kids = children();
        if (kids.empty()) return;
        if (!plan.stacked) {
            float x = r.x + std::max(0.0f, r.width - plan.controlsWidth);
            kids[0]->arrange({r.x, r.y + (plan.height - plan.lead.height) / 2, plan.lead.width, plan.lead.height});
            for (size_t i = 1; i < kids.size(); ++i) {
                const Size s = plan.controls[i - 1];
                kids[i]->arrange({x, r.y + (plan.height - s.height) / 2, s.width, s.height});
                x += s.width + kControlGap;
            }
            return;
        }
        kids[0]->arrange({r.x, r.y, plan.lead.width, plan.lead.height});
        float x = 0, y = plan.lead.height + kStackGap, lineH = 0;
        for (size_t i = 1; i < kids.size(); ++i) {
            const Size s = plan.controls[i - 1];
            if (x > 0 && x + s.width > r.width + 0.5f) {
                x = 0;
                y += lineH + kStackGap;
                lineH = 0;
            }
            kids[i]->arrange({r.x + x, r.y + y, s.width, s.height});
            x += s.width + kControlGap;
            lineH = std::max(lineH, s.height);
        }
    }

private:
    struct Plan {
        bool stacked = false;
        Size lead;
        std::vector<Size> controls;
        float controlsWidth = 0;
        float naturalWidth = 0;
        float height = 0;
    };

    Plan solve(float width) {
        Plan plan;
        const auto& kids = children();
        if (kids.empty()) return plan;
        const bool finite = std::isfinite(width);
        const Size leadNatural = kids[0]->measure({kInfinity, kInfinity});
        float tallest = 0;
        for (size_t i = 1; i < kids.size(); ++i) {
            Size s = kids[i]->measure({kInfinity, kInfinity});
            if (finite) s.width = std::min(s.width, width);
            plan.controls.push_back(s);
            plan.controlsWidth += s.width + (i > 1 ? kControlGap : 0);
            tallest = std::max(tallest, s.height);
        }
        plan.naturalWidth = leadNatural.width + (plan.controls.empty() ? 0 : kRowGap + plan.controlsWidth);
        if (!finite || plan.controls.empty()) {
            plan.lead = finite ? kids[0]->measure({width, kInfinity}) : leadNatural;
            plan.height = std::max(plan.lead.height, tallest);
            return plan;
        }
        const float room = width - plan.controlsWidth - kRowGap;
        if (room >= std::min(leadNatural.width, kMinLeadWidth)) {
            plan.lead = kids[0]->measure({room, kInfinity});
            plan.height = std::max(plan.lead.height, tallest);
            return plan;
        }
        plan.stacked = true;
        plan.lead = kids[0]->measure({width, kInfinity});
        float x = 0, lineH = 0, h = plan.lead.height + kStackGap;
        for (const Size& s : plan.controls) {
            if (x > 0 && x + s.width > width + 0.5f) {
                h += lineH + kStackGap;
                x = 0;
                lineH = 0;
            }
            x += s.width + kControlGap;
            lineH = std::max(lineH, s.height);
        }
        plan.height = h + lineH;
        return plan;
    }
};

/// Left to right, wrapping to the next line when the width runs out.
class FlowView : public Widget {
public:
    explicit FlowView(float spacing) : m_spacing(spacing) {}
    bool expandsContent(Axis axis) const override { return axis == Axis::Horizontal; }
    Size measureContent(Size available) override {
        float h = 0, w = 0;
        layout(available.width, nullptr, h, w);
        return {std::isfinite(available.width) ? available.width : w, h};
    }
    void arrangeContent(const Rect& r) override {
        std::vector<Rect> frames;
        float h = 0, w = 0;
        layout(r.width, &frames, h, w);
        for (size_t i = 0; i < frames.size(); ++i) {
            children()[i]->arrange({r.x + frames[i].x, r.y + frames[i].y, frames[i].width, frames[i].height});
        }
    }

private:
    void layout(float width, std::vector<Rect>* frames, float& height, float& used) {
        float x = 0, y = 0, lineH = 0;
        for (const auto& c : children()) {
            if (!c->isVisible()) {
                if (frames) frames->push_back({});
                continue;
            }
            Size s = c->measure({kInfinity, kInfinity});
            if (std::isfinite(width)) s.width = std::min(s.width, width);
            if (x > 0 && std::isfinite(width) && x + s.width > width + 0.5f) {
                x = 0;
                y += lineH + m_spacing;
                lineH = 0;
            }
            if (frames) frames->push_back({x, y, s.width, s.height});
            x += s.width;
            used = std::max(used, x);
            x += m_spacing;
            lineH = std::max(lineH, s.height);
        }
        height = y + lineH;
    }
    float m_spacing;
};

/// uikit's FormRow lays its title out before the control, so a long subtitle leaves the control no room and it sticks
/// out of the card. Rows shaped [title, Spacer, control] are re-hosted in a FitRowView (the row node stays, so
/// callers that disable or hide it keep working).
void fitFormRow(const std::shared_ptr<Widget>& row) {
    auto stack = std::dynamic_pointer_cast<StackView>(row);
    if (!stack || stack->axis() != Axis::Horizontal || stack->children().size() != 3) return;
    const auto kids = stack->children();
    if (!std::dynamic_pointer_cast<SpacerView>(kids[1])) return;
    stack->clearChildren();
    auto fit = std::make_shared<FitRowView>();
    fit->addChild(kids[0]);
    fit->addChild(kids[2]);
    fit->setMaxSize(kInfinity, std::nullopt);
    stack->addChild(fit);
}

}  // namespace

Element ellipsisLabel(const std::string& text, TextStyle style, bool secondary) {
    return Element(std::make_shared<EllipsisLabelView>(text, style, secondary));
}

std::string ellipsize(const std::string& text, float maxWidth, TextStyle style) {
    LabelView probe(text);
    probe.setTextTranslationEnabled(false);
    probe.setTextStyle(style);
    if (probe.naturalWidth() <= maxWidth) return text;
    return cutToFit(text, [&](const std::string& t) {
        LabelView cand(t);
        cand.setTextTranslationEnabled(false);
        cand.setTextStyle(style);
        return cand.naturalWidth() <= maxWidth;
    });
}

Element fitRow(const Element& lead, const std::vector<Element>& controls) {
    auto row = std::make_shared<FitRowView>();
    row->addChild(lead.widget());
    for (const auto& c : controls) row->addChild(c.widget());
    row->setMaxSize(kInfinity, std::nullopt);
    return Element(row);
}

Element flow(const std::vector<Element>& items, float spacing) {
    auto v = std::make_shared<FlowView>(spacing);
    for (const auto& i : items) v->addChild(i.widget());
    v->setMaxSize(kInfinity, std::nullopt);
    return Element(v);
}

// Sections ---------------------------------------------------------------------------------------------

FormRow infoRow(const std::string& title, const std::string& value) {
    return FormRow(title, Label(value).verbatim().secondary().textAlign(TextAlign::Trailing).maxWidth(360).lineLimit(0));
}

Element section(const std::string& title, const std::vector<Element>& rows, const std::string& footer) {
    auto s = VStack({}).spacing(8);
    if (!title.empty()) s.add(Label(title).font(TextStyle::Headline).padding(Insets(0, 4)));
    auto card = std::make_shared<FormCardView>();
    for (const auto& r : rows) {
        fitFormRow(r.widget());
        card->addChild(r.widget());
    }
    s.add(Element(card));
    if (!footer.empty()) s.add(Label(footer).font(TextStyle::Subheadline).secondary().padding(Insets(0, 4)));
    return s;
}

DynamicSection::DynamicSection(const std::string& title, std::string emptyText, const std::string& footer)
    : m_root(VStack({}).spacing(8)),
      m_title(Label(title).font(TextStyle::Headline)),
      m_titleLine(HStack({m_title, Spacer()}).spacing(8).align(Alignment::Center).padding(Insets(0, 4))),
      m_card(std::make_shared<FormCardView>()),
      m_emptyText(std::move(emptyText)) {
    m_titleLine.setHidden(title.empty());
    m_root.add(m_titleLine);
    m_root.add(Element(m_card));
    if (!footer.empty()) m_root.add(Label(footer).font(TextStyle::Subheadline).secondary().padding(Insets(0, 4)));
    setRows({});
}

void DynamicSection::setRows(const std::vector<Element>& rows) {
    m_card->clearChildren();
    for (const auto& r : rows) {
        fitFormRow(r.widget());
        m_card->addChild(r.widget());
    }
    if (rows.empty()) m_card->addChild(FormRow(Label(m_emptyText).secondary()).node());
}

void DynamicSection::setTitle(const std::string& title) {
    m_title.setText(title);
    m_titleLine.setHidden(title.empty());
}

void DynamicSection::setAccessory(const Element& accessory) { m_titleLine.add(accessory); }

// Clickable rows ------------------------------------------------------------------------------------------

ClickRowView::ClickRowView() : StackView(Axis::Horizontal) {
    setAlignment(Alignment::Leading);
    setSpacing(10);
    setPadding(Insets(7, 12));
    setMinSize(std::nullopt, 38);
}

void ClickRowView::setChevron(bool chevron) {
    m_chevron = chevron;
    setPadding(Insets(7, 12, 7, chevron ? 30 : 12));
    invalidateLayout();
}

void ClickRowView::setSelected(bool selected) {
    if (m_selected == selected) return;
    m_selected = selected;
    invalidate();
}

void ClickRowView::draw(Painter& p) {
    const auto& c = theme().colors;
    const Rect r = frame().inset(4, 3);
    if (m_selected) p.fillRoundedRect(r, 8, c.accent.withAlpha(0.14f));
    if (isEnabled() && (isPressed() || isHovered())) p.fillRoundedRect(r, 8, isPressed() ? c.fill : c.hover);
    if (m_chevron) {
        const Rect f = frame();
        p.drawIcon(Icon::ChevronRight, {f.right() - 26, f.center().y - 6, 12, 12}, c.tertiaryLabel, 1.1f);
    }
    paintChildren(p);
}

void ClickRowView::drawOverlay(Painter& p) {
    if (isFocusVisible()) p.drawFocusRing(frame().inset(4, 3), 8);
}

bool ClickRowView::onPointerDown(const PointerEvent& e) { return e.button == MouseButton::Left && m_onClick; }

void ClickRowView::onPointerUp(const PointerEvent& e) {
    if (frame().contains(e.position) && m_onClick) m_onClick();
}

bool ClickRowView::onKeyDown(const KeyEvent& e) {
    if ((e.key == Key::Space || e.key == Key::Enter) && m_onClick) {
        m_onClick();
        return true;
    }
    return false;
}

ClickRow::ClickRow(std::initializer_list<Element> children) : ContainerHandle(std::make_shared<ClickRowView>()) {
    addAll(children);
}

ClickRow::ClickRow(const std::vector<Element>& children) : ContainerHandle(std::make_shared<ClickRowView>()) {
    addAll(children);
}

// Icons and page chrome --------------------------------------------------------------------------------------

Canvas tile(Icon icon, Color color, float size) {
    auto c = Canvas([icon, color](Painter& p, const Rect& r) {
        p.fillVerticalGradient(r, r.width * 0.26f, color.mix(Color::white(), 0.12f), color);
        p.strokeRoundedRect(r, r.width * 0.26f, Color::black(0.08f), 0.5f);
        p.drawIcon(icon, r.inset(r.width * 0.2f), Color::white(), 1.0f);
    });
    c.frame(size, size);
    return c;
}

std::shared_ptr<ImageData> genericIcon(const std::string& kind, int size) {
    // Native names of the active icon theme, most specific first. Checked against MacTahoe-blue(-dark) and
    // Adwaita: the first one the theme (with its inherited themes) really has is used.
    static const std::vector<std::string> extension = {"application-x-addon", "extension", "org.gnome.Extensions", "preferences-plugin", "application-x-executable"};
    static const std::vector<std::string> package = {"package-x-generic", "application-x-executable"};
    static const std::vector<std::string> program = {"application-x-executable", "application-default-icon", "package-x-generic"};
    const auto& chain = kind == "extension" ? extension : (kind == "system" || kind == "aur" || kind == "pulsar" || kind == "brew") ? package : program;
    for (const auto& n : chain)
        if (auto image = uikit::themedIcon(n, size)) return image;
    return nullptr;
}

Canvas appTile(const std::string& name, float size) {
    auto image = uikit::appIconForName(name);
    if (!image) image = genericIcon("", static_cast<int>(size * 2));
    if (!image) {
        auto empty = Canvas([](Painter&, const Rect&) {});
        empty.frame(size, size);
        return empty;
    }
    auto c = Canvas([image](Painter& p, const Rect& r) { p.drawImage(r, *image); });
    c.frame(size, size);
    return c;
}

Canvas fileTile(const std::string& path, const std::string& name, float size) {
    if (!path.empty()) {
        if (auto image = ImageData::load(path, static_cast<int>(size * 2))) {
            auto c = Canvas([image](Painter& p, const Rect& r) { p.drawImage(r, *image, r.width * 0.22f); });
            c.frame(size, size);
            return c;
        }
    }
    return appTile(name, size);
}

Canvas glyph(Icon icon, float size, bool secondary) {
    auto c = Canvas([icon, secondary](Painter& p, const Rect& r) {
        p.drawIcon(icon, r, secondary ? theme().colors.secondaryLabel : theme().colors.label);
    });
    c.frame(size, size);
    return c;
}

Element hero(Icon icon, Color color, const std::string& title, const std::string& description) {
    auto text = VStack({Label(title).font(TextStyle::Title2).weight(FontWeight::Semibold),
                        Label(description).font(TextStyle::Callout).secondary()})
                    .spacing(3);
    auto card = std::make_shared<FormCardView>();
    card->addChild(HStack({tile(icon, color, 44), text}).spacing(14).align(Alignment::Center).padding(14).node());
    return Element(card);
}

namespace {
class PageView : public ScrollViewView {
public:
    PageView(std::shared_ptr<Widget> content, std::shared_ptr<void> model)
        : ScrollViewView(std::move(content)), m_model(std::move(model)) {}

private:
    std::shared_ptr<void> m_model;
};
}  // namespace

Element page(const std::vector<Element>& sections, std::shared_ptr<void> model) {
    std::vector<Element> visible;
    for (const auto& s : sections) {
        if (s) visible.push_back(s);
    }
    auto column = VStack(visible).spacing(22).maxWidth(kPageWidth);
    auto body = HStack({Spacer(), column, Spacer()}).spacing(0).align(Alignment::TopLeading).padding(Insets(8, 28, 32, 28));
    return Element(std::make_shared<PageView>(body.node(), std::move(model)));
}

Element unavailable(Icon icon, const std::string& title, const std::string& text) {
    auto icn = glyph(icon, 48);
    return VStack({icn, Label(title).font(TextStyle::Title3), Label(text).secondary().textAlign(TextAlign::Center).maxWidth(380)})
        .spacing(10)
        .align(Alignment::Center);
}

// Popovers ------------------------------------------------------------------------------------------------------

void chooseFromList(const Element& anchor, const std::vector<Option>& items,
                    std::function<void(const std::string&)> onPick, const std::string& placeholder) {
    auto list = VStack({}).spacing(0);
    auto field = SearchField(placeholder);
    auto pop = Popover(VStack({field, ScrollView(list).frame(340, 300)}).spacing(8));
    // Rows only hold a weak reference: the window's overlay list keeps the popover alive while it is shown.
    std::weak_ptr<PopoverView> weak = pop.node();
    auto fill = [items, list, weak, onPick](const std::string& query) mutable {
        list.clear();
        const std::string q = lower(query);
        int shown = 0;
        for (const auto& it : items) {
            if (!q.empty() && lower(it.label).find(q) == std::string::npos && lower(it.value).find(q) == std::string::npos)
                continue;
            if (++shown > 200) break;  // the rest is reachable by typing
            list.add(ClickRow({Label(it.label).lineLimit(1)}).onClick([weak, onPick, v = it.value] {
                if (auto p = weak.lock()) p->dismiss();
                onPick(v);
            }));
        }
        if (shown == 0) list.add(Label("No Results").secondary().padding(10));
    };
    fill({});
    field.onChange([fill](const std::string& q) mutable { fill(q); });
    pop.show(anchor);
    if (auto* host = field->host()) host->setFocus(field.node().get(), false);
}

void message(const Element& anchor, const std::string& title, const std::string& text) {
    auto weak = std::make_shared<std::weak_ptr<PopoverView>>();
    auto ok = Button("OK").style(ButtonStyle::Prominent).onClick([weak] {
        if (auto p = weak->lock()) p->dismiss();
    });
    auto pop = Popover(VStack({Label(title).font(TextStyle::Headline).maxWidth(320),
                               Label(text).secondary().font(TextStyle::Subheadline).maxWidth(320), HStack({Spacer(), ok})})
                           .spacing(8)
                           .width(330));
    *weak = pop.node();
    pop.show(anchor);
}

void confirm(const Element& anchor, const std::string& title, const std::string& text, const std::string& action,
             std::function<void()> onConfirm, bool destructive) {
    auto weak = std::make_shared<std::weak_ptr<PopoverView>>();
    auto cancel = Button("Cancel").onClick([weak] {
        if (auto p = weak->lock()) p->dismiss();
    });
    auto go = Button(action)
                  .style(destructive ? ButtonStyle::Destructive : ButtonStyle::Prominent)
                  .onClick([weak, onConfirm] {
                      if (auto p = weak->lock()) p->dismiss();
                      onConfirm();
                  });
    auto pop = Popover(VStack({Label(title).font(TextStyle::Headline).maxWidth(320),
                               Label(text).secondary().font(TextStyle::Subheadline).maxWidth(320),
                               HStack({Spacer(), cancel, go}).spacing(8)})
                           .spacing(8)
                           .width(330));
    *weak = pop.node();
    pop.show(anchor);
}

// Text --------------------------------------------------------------------------------------------------------

std::string formatDuration(std::int64_t seconds) {
    if (seconds <= 0) return "Never";
    auto plural = [](std::int64_t n, const char* unit) {
        return std::to_string(n) + " " + unit + (n == 1 ? "" : "s");
    };
    if (seconds % 3600 == 0) return plural(seconds / 3600, "hour");
    if (seconds % 60 == 0) return plural(seconds / 60, "minute");
    return plural(seconds, "second");
}

std::string formatBytes(double bytes) {
    const char* units[] = {"B", "KB", "MB", "GB", "TB", "PB"};
    int u = 0;
    while (bytes >= 1024 && u < 5) {
        bytes /= 1024;
        ++u;
    }
    char buf[32];
    std::snprintf(buf, sizeof buf, u == 0 || bytes >= 100 ? "%.0f %s" : "%.1f %s", bytes, units[u]);
    return buf;
}

std::string lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

std::string trim(const std::string& s) {
    size_t b = s.find_first_not_of(" \t\r\n");
    if (b == std::string::npos) return {};
    size_t e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

std::vector<std::string> split(const std::string& s, char sep) {
    std::vector<std::string> out;
    size_t start = 0;
    while (true) {
        size_t i = s.find(sep, start);
        out.push_back(s.substr(start, i - start));
        if (i == std::string::npos) break;
        start = i + 1;
    }
    return out;
}

}  // namespace ui
