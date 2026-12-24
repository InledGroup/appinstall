"""Protocol and dispatcher of the AppInstall bridge.

Request  (stdin) : {"id": 7, "op": "search", "args": {...}}
                   {"cancel": 7}                      stop a running operation
                   {"answer": 7, "value": true}       reply to a "question" event
Events   (stdout): {"id": 7, "t": "progress", "v": 0.4}
                   {"id": 7, "t": "log", "line": "..."}
                   {"id": 7, "t": "question", "text": "...", "default_yes": true, "yes": "y", "no": "n"}
                   {"id": 7, "t": "item", "data": {...}}       partial results (batches)
                   {"id": 7, "t": "done", "ok": true, "data": ...}   always last
                   {"id": 7, "t": "done", "ok": false, "error": "..."}

The services written for the GTK window schedule their callbacks with GLib.idle_add, so the bridge runs a
GLib main loop on the main thread; requests are read on a separate thread and run on a worker pool.
"""
import concurrent.futures
import json
import os
import sys
import threading
import traceback

from gi.repository import GLib

from src.application import prompt_engine

_OPS = {}
_out_lock = threading.Lock()
_proto_out = sys.stdout  # the protocol channel; stray print() calls of the services go to stderr (see run)
_ctx_lock = threading.Lock()
_contexts = {}


def op(name):
    """Registers an operation: fn(ctx, args) -> result data (or None)."""
    def deco(fn):
        _OPS[name] = fn
        return fn
    return deco


def send(obj):
    line = json.dumps(obj, ensure_ascii=False, default=str)
    with _out_lock:
        _proto_out.write(line + "\n")
        _proto_out.flush()


class Context:
    """What an operation sees: event emitters, its cancel token and the question channel."""

    def __init__(self, req_id):
        self.id = req_id
        self.token = prompt_engine.CancelToken()
        self._answer = None
        self._answered = threading.Event()
        self._finished = False

    def progress(self, value):
        send({"id": self.id, "t": "progress", "v": max(0.0, min(1.0, float(value)))})

    def log(self, line):
        send({"id": self.id, "t": "log", "line": str(line)})

    def item(self, data):
        send({"id": self.id, "t": "item", "data": data})

    def status(self, text):
        send({"id": self.id, "t": "status", "text": str(text)})

    def ask(self, text, default_yes, yes_letter, no_letter, timeout=60):
        self._answer = None
        self._answered.clear()
        send({"id": self.id, "t": "question", "text": text, "default_yes": bool(default_yes),
              "yes": yes_letter, "no": no_letter})
        if not self._answered.wait(timeout=timeout):
            return None
        return self._answer

    def answer(self, value):
        self._answer = bool(value)
        self._answered.set()

    def done(self, ok=True, data=None, error=""):
        """Ends the request. Callable once; later calls are ignored."""
        with _ctx_lock:
            if self._finished:
                return
            self._finished = True
            _contexts.pop(self.id, None)
        if ok:
            send({"id": self.id, "t": "done", "ok": True, "data": data})
        else:
            send({"id": self.id, "t": "done", "ok": False, "error": str(error), "data": data})


class AsyncResult:
    """Returned by operations that finish later through service callbacks (they call ctx.done themselves)."""


ASYNC = AsyncResult()


def _question_router(question, default_yes, yes_letter, no_letter):
    """prompt_engine asks from the thread running the package manager; route it to the owning request."""
    with _ctx_lock:
        ctxs = [c for c in _contexts.values() if getattr(c, "wants_questions", False)]
    if not ctxs:
        return None
    return ctxs[-1].ask(question, default_yes, yes_letter, no_letter)


def _run(req):
    req_id = req.get("id")
    name = req.get("op")
    ctx = Context(req_id)
    with _ctx_lock:
        _contexts[req_id] = ctx
    fn = _OPS.get(name)
    if fn is None:
        ctx.done(False, error=f"unknown op: {name}")
        return
    try:
        result = fn(ctx, req.get("args") or {})
        if result is not ASYNC:
            ctx.done(True, result)
    except Exception as exc:  # noqa: BLE001 - report to the front-end, never die
        traceback.print_exc(file=sys.stderr)
        ctx.done(False, error=str(exc) or exc.__class__.__name__)


def _reader(pool, loop):
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except ValueError:
            continue
        if "cancel" in req:
            with _ctx_lock:
                ctx = _contexts.get(req["cancel"])
            if ctx:
                ctx.token.cancel()
            continue
        if "answer" in req:
            with _ctx_lock:
                ctx = _contexts.get(req["answer"])
            if ctx:
                ctx.answer(req.get("value"))
            continue
        pool.submit(_run, req)
    GLib.idle_add(loop.quit)  # stdin closed: the front-end is gone


def run():
    from src.bridge import ops_catalog, ops_system, ops_extra, ops_icons  # noqa: F401  (register operations)

    sys.stdout = sys.stderr
    prompt_engine.set_prompt_handler(_question_router)
    loop = GLib.MainLoop()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=12)
    threading.Thread(target=_reader, args=(pool, loop), daemon=True).start()
    send({"t": "ready", "version": 1})
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    pool.shutdown(wait=False, cancel_futures=True)
    return 0
