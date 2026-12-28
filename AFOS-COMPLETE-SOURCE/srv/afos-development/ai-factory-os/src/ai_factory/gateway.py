"""One task-scoped unix socket. The real API key stays in the controller."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingMixIn, UnixStreamServer
import json
import os
from pathlib import Path
import tempfile
import threading
import socket
import time
from .provider import ProviderError

CONTEXT_BOUNDARY={"context_rotate","provider_context","payload"}
QUEUE_WAIT_SECONDS=20

class Gateway(ThreadingMixIn,UnixStreamServer):
    daemon_threads=False
    block_on_close=True
    allow_reuse_address=False

    def __init__(self,path,provider,task,session):
        self.provider=provider
        self.task=task
        self.session=session
        self.failure=""
        self.rotation_reason=""
        self.guard=threading.Lock()
        self.stats_lock=threading.Lock()
        self.http_status_counts={}
        self.concurrent_denied=0
        self.wait_slot=threading.BoundedSemaphore(1)
        self.closing=threading.Event()
        self.queued_requests=0
        self.queue_timeouts=0
        super().__init__(str(path),Handler)
        os.chmod(path,0o600)

    def payload_limit(self):
        """Return the smallest validated byte boundary available."""
        limit = self.provider.cfg.max_request_bytes
        adaptive = getattr(self.provider, "limits", None)
        candidate = getattr(adaptive, "max_payload_bytes", None)
        if type(candidate) is int and 1 <= candidate < limit:
            limit = candidate
        return limit

    def context_limits(self):
        """Expose validated provider limits to token accounting."""
        return getattr(self.provider, "limits", None)

    def acquire_request(self, client_alive):
        if self.closing.is_set() or not client_alive():
            return "cancelled"

        if self.guard.acquire(blocking=False):
            return "acquired"

        if not self.wait_slot.acquire(blocking=False):
            return "queue_full"

        try:
            with self.stats_lock:
                self.queued_requests += 1

            deadline = time.monotonic() + QUEUE_WAIT_SECONDS

            while True:
                if self.closing.is_set() or not client_alive():
                    return "cancelled"

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    with self.stats_lock:
                        self.queue_timeouts += 1
                    return "timeout"

                if self.guard.acquire(timeout=min(0.2, remaining)):
                    return "acquired"
        finally:
            self.wait_slot.release()

    def diagnostic_snapshot(self):
        with self.stats_lock:
            return {
                "http_status_counts": dict(self.http_status_counts),
                "concurrent_denied": self.concurrent_denied,
                "queued_requests": self.queued_requests,
                "queue_timeouts": self.queue_timeouts
            }

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"

    def send_response(self, code, message=None):
        with self.server.stats_lock:
            counts = self.server.http_status_counts
            counts[code] = counts.get(code, 0) + 1

        return super().send_response(code, message)
    def setup(self):
        self.request.settimeout(50)
        super().setup()
    def log_message(self,*args): pass

    def send_json(self,status,body):
        payload=json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path=="/v1/models":
            self.send_json(200,{"object":"list","data":[{"id":self.server.provider.cfg.model,"object":"model"}]})
        else:
            self.send_json(404,{"error":{"code":"unsupported"}})

    def client_alive(self):
        previous_timeout = self.connection.gettimeout()

        try:
            self.connection.setblocking(False)

            data = self.connection.recv(
                1, socket.MSG_PEEK
            )

            return bool(data)

        except BlockingIOError:
            return True

        except OSError:
            return False

        finally:
            self.connection.settimeout(previous_timeout)

    def do_POST(self):
        if self.path!="/v1/responses":
            self.send_json(404,{"error":{"code":"unsupported"}}); return
        try: size=int(self.headers.get("Content-Length","-1"))
        except ValueError: size=-1
        payload_limit = getattr(self.server, "payload_limit", None)
        if not callable(payload_limit):
            # Keep lightweight route fixtures and older embedders compatible
            # while the real Gateway continues to use its validated boundary.
            provider = getattr(self.server, "provider", None)
            config = getattr(provider, "cfg", None)
            payload_limit = lambda: getattr(config, "max_request_bytes", 0)
        if (self.headers.get("Transfer-Encoding")
                or not 0 <= size <= payload_limit()):
            self.server.failure="payload"
            self.server.rotation_reason="payload"
            self.send_json(413,{"error":{"code":"payload"}});return
        try:
            raw=self.rfile.read(size)
            payload=json.loads(raw)
        except (ValueError,UnicodeError):
            self.send_json(400,{"error":{"code":"invalid_json"}});return
        began=False
        def chunk(data,kind,status):
            nonlocal began
            if data is None:
                self.send_response(status)
                self.send_header("Content-Type",kind)
                self.end_headers()
                began=True
            else:
                self.wfile.write(data)
                self.wfile.flush()
        admission = self.server.acquire_request(self.client_alive)

        if admission == "cancelled":
            return

        if admission != "acquired":
            with self.server.stats_lock:
                self.server.concurrent_denied += 1
            self.send_json(
                429, {"error":{"code":"concurrent_request_denied"}}
            )
            return

        try:
            if self.server.closing.is_set() or not self.client_alive():
                return
            if self.server.rotation_reason:
                self.send_json(413,{"error":{"code":self.server.rotation_reason}})
                return
            # Observe durable provider usage, never convert bytes or cached tokens
            # into a supposed model context size. No upstream call at a boundary.
            if self.server.provider.store.session_boundary(
                    self.server.provider.cfg,
                    self.server.session,
                    self.server.context_limits(),
            ):
                raise ProviderError("context_rotate")
            self.server.provider.send(payload,self.server.task,self.server.session,"codex",on_chunk=chunk)
            # A rejected request can be followed by a successful reduced request
            # in the same Codex session. Report the final outcome, not a stale error.
            self.server.failure=""
        except ProviderError as exc:
            self.server.failure=exc.category
            if exc.category in CONTEXT_BOUNDARY:
                # Sticky for this session: retries must use a fresh worker/context.
                self.server.rotation_reason=exc.category
            if not began:
                status={"context_rotate":413,"provider_context":400,"quota":402,"auth":401,
                        "rate_limit":429,"task_request_limit":429,"daily_request_limit":429,
                        "payload":413}.get(exc.category,400)
                self.send_json(status,{"error":{"code":exc.category,"message":exc.category}})
        except (OSError,ValueError):
            self.server.failure="gateway_transport"
        finally:
            self.server.guard.release()
            self.close_connection=True

@contextmanager
def serve(root,provider,task,session):
    with tempfile.TemporaryDirectory(prefix="af-gw-",dir=root) as directory:
        path=Path(directory)/"gateway.sock"
        # Linux Unix socket paths are limited to ~108 bytes.
        if len(os.fsencode(path))>=104:
            raise ValueError("state_path_too_long_for_gateway")
        server=Gateway(path,provider,task,session)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try: yield Path(directory),server
        finally:
            server.closing.set()
            server.shutdown(); server.server_close();thread.join(timeout=2)
