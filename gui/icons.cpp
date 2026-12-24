#include "icons.hpp"

#include "jsonw.hpp"
#include "ui.hpp"

namespace ai {

// The one icon widget of the app. The backend resolves where the artwork really is (absolute path, theme,
// hicolor, pixmaps, Flatpak/Snap exports, package .desktop, extension folder, extensions.gnome.org, remote
// URL); until it answers - or when nothing exists - the generic icon of the active icon theme is shown.
// Nothing is drawn by the app itself.
uikit::Element Icons::make(const std::string& spec, const std::string& id, const std::string& name, float size,
                           const std::string& kind, const std::string& uuid) {
    using namespace uikit;
    auto state = std::make_shared<std::shared_ptr<ImageData>>();
    // Until the backend answers (and when it finds nothing) the active theme's generic icon is shown.
    auto generic = std::make_shared<std::shared_ptr<ImageData>>(ui::genericIcon(kind, static_cast<int>(size * 2)));
    auto canvas = std::make_shared<Canvas>(Canvas([state, generic](Painter& p, const Rect& r) {
        if (*state)
            p.drawImage(r, **state);
        else if (*generic)
            p.drawImage(r, **generic);
    }));
    canvas->frame(size, size);
    std::weak_ptr<Widget> weak = canvas->node();

    auto apply = [state, weak, size](const std::string& path) {
        if (path.empty()) return;
        if (auto img = ImageData::load(path, static_cast<int>(size * 2))) {
            *state = img;
            if (auto w = weak.lock()) w->invalidate();
        }
    };
    const std::string key = kind + "|" + id + "|" + name + "|" + spec + "|" + uuid;
    if (!spec.empty() && spec[0] == '/') {
        apply(spec);
    } else if (auto it = m_cache.find(key); it != m_cache.end()) {
        apply(it->second);
    } else {
        m_queue.push_back({key, spec, id, name, kind, uuid, apply});
        pump();
    }
    return *canvas;
}

void Icons::pump() {
    while (m_running < 4 && !m_queue.empty()) {
        Request r = std::move(m_queue.front());
        m_queue.pop_front();
        ++m_running;
        m_ctx.backend->call("icon.resolve",
                            Obj().s("icon", r.spec).s("id", r.id).s("name", r.name).s("kind", r.kind).s("uuid", r.uuid).str(),
                            [this, r](bool ok, const Json& data, const std::string&) {
                                --m_running;
                                const std::string path = ok ? data["path"].str() : std::string();
                                m_cache[r.key] = path;
                                r.done(path);
                                pump();
                            });
    }
}

}  // namespace ai
