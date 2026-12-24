// Client of the Python bridge (`start.py --bridge`): JSON lines over a pipe. Every callback runs on the UI thread.
#pragma once

#include <uikit/app.hpp>
#include <uikit/json.hpp>

#include <atomic>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>

namespace ai {

using Json = uikit::json::Value;

struct Handlers {
    std::function<void(double)> progress;
    std::function<void(const std::string&)> log;
    std::function<void(const std::string&)> status;
    std::function<void(const Json&)> item;
    /// text, default_yes, yes letter, no letter; answer with Call::answer.
    std::function<void(const std::string&, bool)> question;
    /// ok, data, error message
    std::function<void(bool, const Json&, const std::string&)> done;
};

class Backend;

class Call {
public:
    Call(Backend& be, long id) : m_be(be), m_id(id) {}
    void cancel();
    void answer(bool yes);
    [[nodiscard]] long id() const { return m_id; }
    [[nodiscard]] bool finished() const { return m_finished; }

private:
    friend class Backend;
    Backend& m_be;
    long m_id;
    bool m_finished = false;
    Handlers m_h;
};

class Backend {
public:
    explicit Backend(uikit::App& app);
    ~Backend();
    Backend(const Backend&) = delete;
    Backend& operator=(const Backend&) = delete;

    /// Starts `op` with a JSON object of arguments. The returned call stays valid until `done` was delivered.
    std::shared_ptr<Call> call(const std::string& op, const std::string& argsJson, Handlers h);
    /// Shortcut: only the final result.
    std::shared_ptr<Call> call(const std::string& op, const std::string& argsJson,
                               std::function<void(bool, const Json&, const std::string&)> done);

    [[nodiscard]] bool alive() const { return m_alive; }

private:
    friend class Call;
    bool start();
    void write(const std::string& line);
    void readerLoop();
    void dispatch(const std::string& line);
    void failAll(const std::string& why);

    uikit::App& m_app;
    int m_in = -1;   // our write end
    int m_out = -1;  // our read end
    int m_pid = -1;
    std::atomic<bool> m_alive{false};
    std::atomic<bool> m_closing{false};
    std::thread m_reader;
    std::mutex m_writeMutex;
    long m_nextId = 1;
    std::map<long, std::shared_ptr<Call>> m_calls;  // UI thread only
    std::shared_ptr<bool> m_lifetime = std::make_shared<bool>(true);
};

}  // namespace ai
