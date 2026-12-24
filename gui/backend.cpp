#include "backend.hpp"

#include "jsonw.hpp"

#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cstdlib>
#include <cstring>
#include <sstream>
#include <vector>

namespace ai {

namespace {

std::vector<std::string> bridgeCommand() {
    // APPINSTALL_BRIDGE overrides the command (tests use a private tree), words separated by spaces.
    if (const char* env = std::getenv("APPINSTALL_BRIDGE"); env && *env) {
        std::vector<std::string> words;
        std::istringstream in(env);
        for (std::string w; in >> w;) words.push_back(w);
        return words;
    }
    return {"python3", "/usr/share/appinstall/start.py", "--bridge"};
}

}  // namespace

void Call::cancel() {
    if (!m_finished) m_be.write(Obj().raw("cancel", std::to_string(m_id)).str());
}

void Call::answer(bool yes) {
    if (!m_finished) m_be.write(Obj().raw("answer", std::to_string(m_id)).b("value", yes).str());
}

Backend::Backend(uikit::App& app) : m_app(app) { start(); }

Backend::~Backend() {
    *m_lifetime = false;
    m_closing = true;
    if (m_in >= 0) close(m_in);  // EOF: the bridge exits its main loop
    if (m_pid > 0) {
        for (int i = 0; i < 20; ++i) {
            if (waitpid(m_pid, nullptr, WNOHANG) != 0) { m_pid = -1; break; }
            usleep(50 * 1000);
        }
        if (m_pid > 0) {
            kill(m_pid, SIGTERM);
            waitpid(m_pid, nullptr, 0);
        }
    }
    if (m_reader.joinable()) m_reader.join();
    if (m_out >= 0) close(m_out);
}

bool Backend::start() {
    int toChild[2], fromChild[2];
    if (pipe(toChild) != 0 || pipe(fromChild) != 0) return false;
    const auto words = bridgeCommand();
    std::vector<char*> argv;
    for (const auto& w : words) argv.push_back(const_cast<char*>(w.c_str()));
    argv.push_back(nullptr);
    const pid_t pid = fork();
    if (pid < 0) return false;
    if (pid == 0) {
        dup2(toChild[0], 0);
        dup2(fromChild[1], 1);
        close(toChild[0]); close(toChild[1]); close(fromChild[0]); close(fromChild[1]);
        setenv("PYTHONUNBUFFERED", "1", 1);
        execvp(argv[0], argv.data());
        _exit(127);
    }
    close(toChild[0]);
    close(fromChild[1]);
    m_in = toChild[1];
    m_out = fromChild[0];
    m_pid = pid;
    m_alive = true;
    m_reader = std::thread([this] { readerLoop(); });
    return true;
}

void Backend::write(const std::string& line) {
    std::lock_guard<std::mutex> lock(m_writeMutex);
    if (m_in < 0 || !m_alive) return;
    const std::string data = line + "\n";
    size_t off = 0;
    while (off < data.size()) {
        const ssize_t n = ::write(m_in, data.data() + off, data.size() - off);
        if (n <= 0) break;
        off += static_cast<size_t>(n);
    }
}

void Backend::readerLoop() {
    std::string buf;
    char chunk[16384];
    while (true) {
        const ssize_t n = read(m_out, chunk, sizeof chunk);
        if (n <= 0) break;
        buf.append(chunk, static_cast<size_t>(n));
        size_t nl;
        while ((nl = buf.find('\n')) != std::string::npos) {
            std::string line = buf.substr(0, nl);
            buf.erase(0, nl + 1);
            if (line.empty()) continue;
            auto life = m_lifetime;
            m_app.post([this, life, line = std::move(line)] {
                if (*life) dispatch(line);
            });
        }
    }
    m_alive = false;
    if (!m_closing) {
        auto life = m_lifetime;
        m_app.post([this, life] {
            if (*life) failAll("backend_down");
        });
    }
}

std::shared_ptr<Call> Backend::call(const std::string& op, const std::string& argsJson, Handlers h) {
    auto c = std::make_shared<Call>(*this, m_nextId++);
    c->m_h = std::move(h);
    if (!m_alive) {
        auto done = c->m_h.done;
        c->m_finished = true;
        if (done) m_app.post([done] { done(false, Json(), "backend_down"); });
        return c;
    }
    m_calls[c->m_id] = c;
    write(Obj().raw("id", std::to_string(c->m_id)).s("op", op).raw("args", argsJson.empty() ? "{}" : argsJson).str());
    return c;
}

std::shared_ptr<Call> Backend::call(const std::string& op, const std::string& argsJson,
                                    std::function<void(bool, const Json&, const std::string&)> done) {
    Handlers h;
    h.done = std::move(done);
    return call(op, argsJson, std::move(h));
}

void Backend::failAll(const std::string& why) {
    auto calls = std::move(m_calls);
    m_calls.clear();
    for (auto& [id, c] : calls) {
        c->m_finished = true;
        if (c->m_h.done) c->m_h.done(false, Json(), why);
    }
}

void Backend::dispatch(const std::string& line) {
    const Json msg = Json::parse(line);
    const std::string type = msg["t"].str();
    if (!msg["id"].isNull()) {
        const long id = static_cast<long>(msg["id"].number());
        auto it = m_calls.find(id);
        if (it == m_calls.end()) return;
        auto call = it->second;
        const Handlers& h = call->m_h;
        if (type == "progress") {
            if (h.progress) h.progress(msg["v"].number());
        } else if (type == "log") {
            if (h.log) h.log(msg["line"].str());
        } else if (type == "status") {
            if (h.status) h.status(msg["text"].str());
        } else if (type == "item") {
            if (h.item) h.item(msg["data"]);
        } else if (type == "question") {
            if (h.question) h.question(msg["text"].str(), msg["default_yes"].boolean(true));
            else call->answer(msg["default_yes"].boolean(true));
        } else if (type == "done") {
            m_calls.erase(id);
            call->m_finished = true;
            if (h.done) h.done(msg["ok"].boolean(), msg["data"], msg["error"].str());
        }
    }
}

}  // namespace ai
