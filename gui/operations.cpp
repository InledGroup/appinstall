#include "operations.hpp"

#include "jsonw.hpp"

#include <deque>

using namespace uikit;

namespace ai {

struct Operations::Op {
    OperationSpec spec;
    std::shared_ptr<Call> call;
    VStack row{{}};
    Label title;
    Label status;
    ProgressBar bar;
    Button cancel{"Cancel"};
    HStack questionRow{{}};
    Label questionText;
    std::deque<std::string> log;
    bool cancelled = false;
};

Operations::Operations(Context& ctx) : m_ctx(ctx), m_root(VStack({}).spacing(6).padding(Insets(0, 12, 10, 12))) {}

void Operations::start(OperationSpec spec) {
    auto op = std::make_shared<Op>();
    op->spec = std::move(spec);
    op->title = Label(op->spec.title).font(TextStyle::Subheadline).weight(FontWeight::Semibold).lineLimit(1);
    op->status = Label("Working…").secondary().font(TextStyle::Caption).lineLimit(1);
    op->bar = ProgressBar();
    op->questionText = Label({}).font(TextStyle::Subheadline).lineLimit(3).maxWidth(520);

    auto yes = Button("Yes").style(ButtonStyle::Prominent);
    auto no = Button("No");
    op->questionRow = HStack({op->questionText, Spacer(), no, yes}).spacing(8).align(Alignment::Center);
    op->questionRow.setHidden(true);
    Op* raw = op.get();
    yes.onClick([raw] {
        raw->questionRow.setHidden(true);
        if (raw->call) raw->call->answer(true);
    });
    no.onClick([raw] {
        raw->questionRow.setHidden(true);
        if (raw->call) raw->call->answer(false);
    });
    op->cancel.onClick([raw] {
        raw->cancelled = true;
        raw->status.setText("Cancelling…");
        if (raw->call) raw->call->cancel();
    });
    op->cancel.setHidden(!op->spec.cancellable);

    auto head = HStack({ProgressSpinner(), VStack({op->title, op->status}).spacing(1), Spacer(), op->cancel})
                    .spacing(10).align(Alignment::Center);
    op->row = VStack({head, op->bar, op->questionRow}).spacing(6).padding(Insets(10, 14)).background(Material::Glass)
                  .cornerRadius(CornerRadii(14));
    m_root.add(op->row);
    m_ops.push_back(op);

    Handlers h;
    h.progress = [raw](double v) { raw->bar.setValue(static_cast<float>(v)); };
    h.status = [raw](const std::string& s) { raw->status.setText(s); };
    h.log = [raw](const std::string& line) {
        raw->log.push_back(line);
        if (raw->log.size() > 600) raw->log.pop_front();
        std::string shown = line;
        if (shown.size() > 120) shown.resize(120);
        if (!shown.empty()) raw->status.setText(shown);
    };
    h.question = [raw](const std::string& text, bool) {
        raw->questionText.setText(text);
        raw->questionRow.setHidden(false);
    };
    h.done = [this, raw](bool ok, const Json& data, const std::string& error) { finish(*raw, ok, data, error); };
    op->call = m_ctx.backend->call(op->spec.op, op->spec.args, std::move(h));
}

void Operations::finish(Op& op, bool ok, const Json& data, const std::string& error) {
    const bool cancelled = op.cancelled || data["cancelled"].boolean();
    if (!ok && !cancelled) {
        std::string log = data["stderr"].str();
        if (log.empty()) {
            for (const auto& l : op.log) log += l + "\n";
        }
        if (log.empty()) log = error;
        std::string message = error == "backend_down" ? uikit::i18n::tr("The AppInstall service stopped unexpectedly.")
                                                       : uikit::i18n::tr("The operation could not be completed. The log below has the details.");
        const std::string blocked = data["blocked"].str();
        if (!blocked.empty()) message = blocked;
        showFailure(op.spec.title, message, log, data["can_terminal"].boolean());
    }
    if (ok && !cancelled && !op.spec.doneText.empty()) notifyDesktop(uikit::i18n::tr("AppInstall"), op.spec.doneText);
    if (op.spec.onFinish) op.spec.onFinish(ok && !cancelled, data);
    Op* p = &op;
    remove(p);
}

void Operations::remove(Op* op) {
    for (auto it = m_ops.begin(); it != m_ops.end(); ++it) {
        if (it->get() == op) {
            m_root.remove(op->row);
            auto keep = *it;  // the handler that called us is still on the stack
            m_ops.erase(it);
            m_ctx.app->post([keep] {});
            return;
        }
    }
}

void Operations::showFailure(const std::string& title, const std::string& message, const std::string& log,
                             bool canTerminal) {
    auto& win = m_ctx.app->createWindow({.title = uikit::i18n::tr("Something went wrong"), .width = 640, .height = 460,
                                         .minWidth = 420, .minHeight = 300});
    std::string text = log.empty() ? message : log;
    if (text.size() > 20000) text = "…" + text.substr(text.size() - 20000);
    auto body = Label(text).font(TextStyle::Caption).verbatim().lineLimit(0);
    auto copy = Button(Icon::DocOnDoc, "Copy log");
    auto terminal = Button(Icon::Terminal, "Open in terminal");
    terminal.setHidden(!canTerminal);
    auto close = Button("Close").style(ButtonStyle::Prominent);
    auto anchor = ui::Anchor(copy);
    copy.onClick([this, text] { m_ctx.copyToClipboard(text); });
    terminal.onClick([this] { m_ctx.backend->call("open_terminal", "{}", [](bool, const Json&, const std::string&) {}); });
    Window* w = &win;
    close.onClick([w] { w->close(); });
    win.setContent(VStack({Label(title).font(TextStyle::Title3).weight(FontWeight::Semibold).verbatim(),
                           Label(message).secondary().verbatim().lineLimit(4),
                           ScrollView(VStack({body}).padding(10)).flex(1),
                           HStack({copy, terminal, Spacer(), close}).spacing(8)})
                       .spacing(10).padding(16));
}

}  // namespace ai
