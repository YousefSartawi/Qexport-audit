"""Serve the export checker on this computer only."""

from contextlib import ExitStack
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
import json
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock
from time import monotonic

from .audit import _unique_object, audit, read_contract

HOST = "127.0.0.1"
MAX_FILE = 64 * 1024 * 1024
MAX_MANIFEST = 32 * 1024
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}
ASSETS.update({"/static" + key: value for key, value in list(ASSETS.items()) if key != "/"})
ASSETS["/favicon.svg"] = ASSETS["/mark.svg"]
DEMOS = {
    "correct": (1, "correct_reordered.nc"),
    "wrong": (1, "wrong_association.nc"),
    "missing": (1, "missing_point.nc"),
    "repeat": (2, "ambiguous_repeat.nc"),
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'"
)


class LocalDashboard(ThreadingHTTPServer):
    """Always bind to literal loopback and start with a fresh private link."""

    daemon_threads = False
    block_on_close = True
    allow_reuse_address = False

    def __init__(self, port=0):
        super().__init__((HOST, port), Handler)
        self.authority = f"{HOST}:{self.server_port}"
        self.origin = "http://" + self.authority
        self.launch = token_urlsafe(32)
        self.key = token_urlsafe(32)
        self.session_lock = Lock()
        self.audit_lock = Lock()
        self.request_slots = BoundedSemaphore(8)

    def process_request(self, request, address):
        if not self.request_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.request_slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.request_slots.release()

    def handle_error(self, request, client_address):
        # Avoid logging filesystem paths, experiment details or request data.
        return

    @property
    def launch_url(self):
        return f"{self.origin}/#launch={self.launch}"


def _matches(value, expected):
    return (isinstance(value, str) and bool(expected) and 1 <= len(value) <= 128
            and value.isascii() and compare_digest(value, expected))


def _demo(obj):
    variant = obj.get("case")
    if set(obj) != {"case"} or not isinstance(variant, str) or variant not in DEMOS:
        raise ValueError("Choose a bundled demo case.")
    run, name = DEMOS[variant]
    folder = resources.files("qexport_audit").joinpath("demo_data")
    with ExitStack() as stack:
        db, exported, contract = [
            stack.enter_context(resources.as_file(folder.joinpath(key)))
            for key in ("runs.db", name, "contract.json")
        ]
        report = audit(db, run, exported, read_contract(contract), show_details=True)
    report.update(demo=True, demo_case=variant)
    return report


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(20)
        self.read_deadline = monotonic() + 60

    def log_message(self, format, *args):
        # Do not retain requests, paths, headers, or uploaded file data.
        return

    def _single(self, name):
        fields = self.headers.get_all(name, [])
        return fields[0] if len(fields) == 1 else None

    def _respond(self, status, media, payload):
        try:
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(payload)))
            for key, value in {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "X-Frame-Options": "DENY",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Security-Policy": CSP,
            }.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            return

    def _json(self, status, value):
        body = json.dumps(value, allow_nan=False, separators=(",", ":")).encode()
        return self._respond(status, "application/json; charset=utf-8", body)

    def _error(self, status, reason):
        return self._json(status, {"error": reason})

    def _host_ok(self):
        return self._single("Host") == self.server.authority

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "Open the private link printed by QExport Audit.")
        if self.path not in ASSETS:
            return self._error(404, "This dashboard page does not exist.")
        name, mime = ASSETS[self.path]
        try:
            data = resources.files("qexport_audit").joinpath("static", name).read_bytes()
        except OSError:
            return self._error(404, "Dashboard assets are missing. Reinstall QExport Audit.")
        return self._respond(200, mime, data)

    def _length(self, limit):
        val = self._single("Content-Length")
        if (not val or not val.isascii() or not val.isdecimal() or len(val) > 10
                or self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Content-Encoding")):
            raise ValueError("An ordinary bounded local request is required.")
        n = int(val)
        if not 1 <= n <= limit:
            raise ValueError("Request exceeds the dashboard limit. For larger files, use the command line.")
        return n

    def _exact(self, n):
        data = bytearray()
        while len(data) < n:
            remaining = self.read_deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            self.connection.settimeout(min(20, remaining))
            block = self.rfile.read1(n - len(data))
            if not block:
                raise ValueError("The local request ended before the files were received.")
            data.extend(block)
        return bytes(data)

    def _read_json(self, n):
        try:
            value = json.loads(self._exact(n).decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise ValueError("Invalid local request data.") from exc
        if not isinstance(value, dict):
            raise ValueError("Invalid local request data.")
        return value

    def do_POST(self):
        if not self._host_ok() or self._single("Origin") != self.server.origin:
            return self._error(403, "Requests must come from this local dashboard.")
        if self.path not in {"/api/session", "/api/audit", "/api/demo"}:
            return self._error(404, "Unknown local operation.")
        raw = self.path == "/api/audit"
        media = (self._single("Content-Type") or "").split(";", 1)[0].strip().lower()
        if media != ("application/x-qexport-audit" if raw else "application/json"):
            return self._error(415, "Unexpected request format.")
        if self.path != "/api/session" and not _matches(self._single("X-QExport-Key"), self.server.key):
            return self._error(403, "The private dashboard session is not available. Restart for a fresh link.")
        try:
            size = self._length((4 + MAX_MANIFEST + 2 * MAX_FILE) if raw else 4096)
            if self.path == "/api/session":
                obj = self._read_json(size)
                with self.server.session_lock:
                    if set(obj) != {"launch"} or not _matches(obj["launch"], self.server.launch):
                        return self._error(403, "The private link is no longer available. Restart for a fresh link.")
                    self.server.launch = ""
                return self._json(200, {"key": self.server.key})
            if not self.server.audit_lock.acquire(blocking=False):
                return self._error(409, "An audit is already running. Try again after it finishes.")
            try:
                report = self._audit(size) if raw else _demo(self._read_json(size))
            finally:
                self.server.audit_lock.release()
            return self._json(200, report)
        except TimeoutError:
            return self._error(408, "The local request took too long.")
        except ValueError as exc:
            return self._error(400, str(exc))
        except OSError:
            return self._error(500, "Couldn't read an input file or create temporary space.")
        except ImportError:
            return self._error(500, "A required reader is missing. Reinstall the package with dependencies.")

    def _copy(self, path, size):
        with path.open("xb") as file:
            while size:
                data = self._exact(min(size, 1024 * 1024))
                file.write(data)
                size -= len(data)

    def _audit(self, content_length):
        if content_length < 6:
            raise ValueError("The audit request is incomplete.")
        n = int.from_bytes(self._exact(4), "big")
        if not 1 <= n <= MAX_MANIFEST or n + 4 >= content_length:
            raise ValueError("Invalid audit settings length.")
        settings = self._read_json(n)
        if (set(settings) != {"run_id", "db_size", "export_size", "snapshot", "details", "contract"}
                or settings["snapshot"] is not True or type(settings["details"]) is not bool):
            raise ValueError("Confirm you selected a closed standalone database snapshot.")
        run, db_size, export_size = (settings[key] for key in ("run_id", "db_size", "export_size"))
        if type(run) is not int or not 0 < run < 2**63:
            raise ValueError("Enter a positive QCoDeS run number.")
        if (type(db_size) is not int or type(export_size) is not int
                or not 0 < db_size <= MAX_FILE or not 0 < export_size <= MAX_FILE
                or 4 + n + db_size + export_size != content_length):
            raise ValueError("Choose two nonempty local files of at most 64 MiB each.")
        with TemporaryDirectory(prefix="qexport-local-") as tmp:
            directory = Path(tmp)
            contract = directory / "contract.json"
            contract.write_text(json.dumps(settings["contract"], allow_nan=False), encoding="utf-8")
            specs = read_contract(contract)
            db_path, export_path = directory / "snapshot.db", directory / "export.nc"
            self._copy(db_path, db_size)
            self._copy(export_path, export_size)
            report = audit(db_path, run, export_path, specs, show_details=settings["details"])
        report["demo"] = False
        return report


def run_dashboard(port=0, *, open_browser=False):
    if type(port) is not int or not (port == 0 or 1024 <= port <= 65535):
        raise ValueError("Use port 0 (automatic) or a port from 1024 to 65535.")
    with LocalDashboard(port) as server:
        print("Open the private local dashboard link in your browser (do not share):", flush=True)
        print(server.launch_url, flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        if open_browser:
            from threading import Thread
            import webbrowser

            Thread(target=webbrowser.open, args=(server.launch_url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
