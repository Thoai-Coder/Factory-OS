"""Tiny HTTP bridge, executed only inside the isolated worker mount/network namespaces."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
import subprocess
import sys

class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(60)
        self.sock.connect("/gateway/gateway.sock")

class Bridge(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self): self.forward()
    def do_POST(self): self.forward()
    def forward(self):
        conn=UnixHTTP("localhost",timeout=60)
        try:
            n=int(self.headers.get("Content-Length","0"))
            if n<0 or n>262144 or self.headers.get("Transfer-Encoding"):
                self.send_error(413);return
            conn.request(self.command,self.path,body=self.rfile.read(n) if n else None,
                         headers={"Content-Type":"application/json"})
            r=conn.getresponse()
            self.send_response(r.status)
            self.send_header("Content-Type",r.getheader("Content-Type","application/json"))
            self.end_headers()
            while True:
                x=r.read1(16384)
                if not x: break
                self.wfile.write(x);self.wfile.flush()
        except (OSError,ValueError,http.client.HTTPException):
            pass
        finally:
            conn.close()
            self.close_connection=True

if __name__=="__main__":
    server=ThreadingHTTPServer(("127.0.0.1",8765),Bridge)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        with open("/gateway/prompt.txt","rb") as prompt:
            raise SystemExit(subprocess.call(sys.argv[1:],stdin=prompt))
    finally:
        server.shutdown()
        server.server_close()
