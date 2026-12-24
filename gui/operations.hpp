// Bottom bar with the operations in progress: progress, log, cancel, package-manager questions and failures.
#pragma once

#include "context.hpp"

#include <list>

namespace ai {

class Operations {
public:
    explicit Operations(Context& ctx);
    [[nodiscard]] uikit::Element view() const { return m_root; }
    void start(OperationSpec spec);
    [[nodiscard]] bool busy() const { return !m_ops.empty(); }
    /// Failure window with the raw log (copy, open in terminal).
    void showFailure(const std::string& title, const std::string& message, const std::string& log, bool canTerminal);

private:
    struct Op;
    void finish(Op& op, bool ok, const Json& data, const std::string& error);
    void remove(Op* op);

    Context& m_ctx;
    uikit::VStack m_root;
    std::list<std::shared_ptr<Op>> m_ops;
};

}  // namespace ai
