"""Persistent Playwright contexts owned by a single worker thread."""
import atexit
import queue
import threading
import time
import uuid
import contextvars
from concurrent.futures import Future
from pathlib import Path
from tools.toolkit_support import schema, prop, result, DATA_DIR
from tools.url_guard import validate_public_url
from tools import execution_control as execution

SCHEMA = schema("browser", "Persistent headless Chromium: open/navigate, inspect text and controls, click, type, press, screenshot, evaluate JavaScript, wait, tabs, close. Reuse returned session ID. Use selectors observed on the page.", {
    "action": prop(enum=["open", "navigate", "inspect", "click", "type", "press", "screenshot", "evaluate", "wait", "tabs", "select_tab", "close"]),
    "session": prop(), "url": prop(), "selector": prop(), "text": prop(), "key": prop(),
    "script": prop(description="JavaScript expression, e.g. document.title or (() => 1)()"), "seconds": prop("number"),
    "timeout_ms": prop("integer"), "path": prop(), "tab": prop("integer"), "full_page": prop("boolean"),
}, ["action"])


class BrowserWorker:
    def __init__(self):
        self.queue = queue.Queue(maxsize=32)
        self.sessions = {}
        self.pw = self.browser = None
        self.thread = threading.Thread(target=self._loop, daemon=True, name="verna-browser")
        self.thread.start()

    def _loop(self):
        while True:
            item = self.queue.get()
            if item is None:
                break
            args, future, context = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                def execute():
                    execution.check()
                    return self._execute(args)
                future.set_result(context.run(execute))
            except Exception as exc:
                future.set_exception(exc)
        if self.browser:
            self.browser.close()
        if self.pw:
            self.pw.stop()

    def call(self, args):
        future = Future()
        self.queue.put((args, future, contextvars.copy_context()), timeout=5)
        from concurrent.futures import TimeoutError
        try:
            while True:
                execution.check()
                try:
                    return future.result(timeout=.05)
                except TimeoutError:
                    if future.done():
                        raise
        except execution.OperationStopped:
            if not future.cancel():
                # Keep the operation lease until an already started browser
                # action finishes; it must not outlive its protected resource.
                try:
                    future.result()
                except Exception:
                    pass
            raise

    def close(self):
        self.queue.put(None)
        self.thread.join(timeout=5)

    def _launch(self):
        if self.browser and self.browser.is_connected():
            return
        from playwright.sync_api import sync_playwright
        if self.pw:
            self.pw.stop()
        self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.launch(headless=True)
        except Exception:
            self.pw.stop()
            self.pw = None
            raise RuntimeError("Chromium unavailable. Run: python -m playwright install chromium")
        self.sessions.clear()

    @staticmethod
    def _route(route):
        url = route.request.url
        if url.startswith(("data:", "blob:", "about:")):
            route.continue_()
        elif validate_public_url(url):
            route.abort()
        else:
            route.continue_()

    def _execute(self, args):
        action = args["action"]
        if action == "open":
            error = validate_public_url(args.get("url", ""))
            if error:
                raise ValueError(error)
            self._launch()
            assert self.browser is not None
            for key, session in list(self.sessions.items()):
                if time.monotonic() - session["used"] > 1800:
                    session["context"].close()
                    del self.sessions[key]
            if len(self.sessions) >= 8:
                raise ValueError("8 sessions already open; close a session first")
            context = self.browser.new_context(service_workers="block", accept_downloads=False)
            context.route("**/*", self._route)
            if hasattr(context, "route_web_socket"):
                context.route_web_socket("**/*", lambda ws: ws.close())
            page = context.new_page()
            session_id = uuid.uuid4().hex[:12]
            self.sessions[session_id] = {"context": context, "page": page, "used": time.monotonic()}
        else:
            session_id = args.get("session", "")
            if session_id not in self.sessions:
                raise ValueError("unknown session; call browser open first")
            session = self.sessions[session_id]
            context, page = session["context"], session["page"]
            session["used"] = time.monotonic()
        timeout = max(100, min(60000, int(args.get("timeout_ms", 15000))))
        if execution.current():
            timeout = max(1, int(execution.current().remaining(timeout / 1000) * 1000))
        page.set_default_timeout(timeout)
        page.set_default_navigation_timeout(timeout)
        if action in {"open", "navigate"}:
            error = validate_public_url(args["url"])
            if error:
                raise ValueError(error)
            try:
                page.goto(args["url"], wait_until="domcontentloaded", timeout=timeout)
            except Exception:
                if action == "open":
                    context.close()
                    del self.sessions[session_id]
                raise
        elif action == "click":
            page.locator(args["selector"]).click()
        elif action == "type":
            page.locator(args["selector"]).fill(args["text"])
        elif action == "press":
            if args.get("selector"):
                page.locator(args["selector"]).press(args["key"])
            else:
                page.keyboard.press(args["key"])
        elif action == "evaluate":
            # CDP interrupts even a synchronous infinite loop in evaluated JS.
            cdp = context.new_cdp_session(page)
            try:
                evaluated = cdp.send("Runtime.evaluate", {"expression": args["script"], "awaitPromise": True,
                    "returnByValue": True, "timeout": timeout})
                if evaluated.get("exceptionDetails"):
                    raise ValueError(str(evaluated["exceptionDetails"])[:2000])
                encoded = result(evaluated.get("result", {}))
                return result({"session": session_id, "evaluation": encoded[:20000], "truncated": len(encoded) > 20000})
            finally:
                cdp.detach()
        elif action == "wait":
            if args.get("selector"):
                page.locator(args["selector"]).wait_for(state="visible")
            else:
                seconds = float(args.get("seconds", 1))
                if not 0 <= seconds <= 60:
                    raise ValueError("seconds must be 0..60")
                execution.wait(threading.Event(), seconds)
        elif action == "screenshot":
            path = Path(args.get("path") or DATA_DIR / "screenshots" / f"{session_id}-{time.time_ns()}.png").expanduser().absolute()
            if path.exists():
                raise ValueError("screenshot destination already exists")
            path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(path), full_page=bool(args.get("full_page", False)), timeout=timeout)
            return result({"session": session_id, "path": str(path)})
        elif action == "tabs":
            return result({"session": session_id, "tabs": [{"tab": i, "url": p.url} for i, p in enumerate(context.pages)]})
        elif action == "select_tab":
            index = int(args["tab"])
            if index < 0 or index >= len(context.pages):
                raise ValueError("invalid tab index")
            page = context.pages[index]
            self.sessions[session_id]["page"] = page
        elif action == "close":
            context.close()
            del self.sessions[session_id]
            return result({"closed": session_id})
        elif action != "inspect":
            raise ValueError("unknown action")
        execution.check()
        controls = page.locator("a,button,input,textarea,select,[role=button]").evaluate_all("""els => els.slice(0,100).map(e => ({tag:e.tagName, id:e.id, name:e.name, type:e.type, text:(e.innerText || e.getAttribute('aria-label') || e.placeholder || '').slice(0,160), href:e.href}))""")
        return result({"session": session_id, "url": page.url, "title": page.title(),
                       "text": page.locator("body").inner_text()[:12000], "controls": controls})


_worker = None
_lock = threading.Lock()


def run(args):
    global _worker
    with _lock:
        if _worker is None:
            _worker = BrowserWorker()
            atexit.register(_worker.close)
    return _worker.call(args)
