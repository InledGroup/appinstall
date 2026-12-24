// Tiny JSON writer for backend requests (uikit::json only reads).
#pragma once

#include <cstdio>
#include <string>
#include <vector>

namespace ai {

inline std::string jquote(const std::string& s) {
    std::string out = "\"";
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof buf, "\\u%04x", c);
                    out += buf;
                } else {
                    out += static_cast<char>(c);
                }
        }
    }
    return out + "\"";
}

/// Object builder: Obj().s("query", q).b("deep", true).str()
class Obj {
public:
    Obj& s(const std::string& k, const std::string& v) { return raw(k, jquote(v)); }
    Obj& b(const std::string& k, bool v) { return raw(k, v ? "true" : "false"); }
    Obj& n(const std::string& k, double v) { return raw(k, std::to_string(v)); }
    Obj& list(const std::string& k, const std::vector<std::string>& v) {
        std::string a = "[";
        for (size_t i = 0; i < v.size(); ++i) a += (i ? "," : "") + jquote(v[i]);
        return raw(k, a + "]");
    }
    Obj& raw(const std::string& k, const std::string& json) {
        body += (body.empty() ? "" : ",") + jquote(k) + ":" + json;
        return *this;
    }
    [[nodiscard]] std::string str() const { return "{" + body + "}"; }

private:
    std::string body;
};

}  // namespace ai
