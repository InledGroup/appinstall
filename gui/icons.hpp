// Unified icon widget: theme names, local files or remote URLs (downloaded by the backend and cached).
#pragma once

#include "context.hpp"

#include <deque>
#include <map>

namespace ai {

class Icons {
public:
    explicit Icons(Context& ctx) : m_ctx(ctx) {}
    /// An icon that fills in when the file arrives. `spec` is a URL, an absolute path or a theme icon name.
    uikit::Element make(const std::string& spec, const std::string& id, const std::string& name, float size,
                        const std::string& kind = {}, const std::string& uuid = {});

private:
    void pump();
    Context& m_ctx;
    struct Request {
        std::string key, spec, id, name, kind, uuid;
        std::function<void(const std::string&)> done;
    };
    std::deque<Request> m_queue;
    std::map<std::string, std::string> m_cache;  // spec -> local path ("" = none)
    int m_running = 0;
};

}  // namespace ai
