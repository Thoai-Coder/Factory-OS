"""Read only owner-registered public HTTPS sources; no arbitrary model-directed URLs."""
from html.parser import HTMLParser
import hashlib
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit

class Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]; self.hide=0
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","noscript"): self.hide+=1
    def handle_endtag(self,tag):
        if tag in ("script","style","noscript") and self.hide: self.hide-=1
    def handle_data(self,data):
        if not self.hide: self.parts.append(data)
    def text(self):
        return " ".join(" ".join(self.parts).split())[:12000]

def validate_url(url):
    p=urlsplit(url)
    if p.scheme!="https" or p.username or p.password or not p.hostname or p.port not in (None,443) or p.fragment or len(url)>1000:
        raise ValueError("invalid_public_source")
    return p

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,ip):
        super().__init__(host,443,timeout=15,context=ssl.create_default_context())
        self.ip=ip
    def connect(self):
        sock=socket.create_connection((self.ip,443),timeout=15)
        try: self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except BaseException:
            sock.close()
            raise

def fetch(url):
    p=validate_url(url)
    addresses=sorted({r[4][0] for r in socket.getaddrinfo(p.hostname,443,type=socket.SOCK_STREAM)})
    if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError("nonpublic_address")
    conn=PinnedHTTPS(p.hostname,addresses[0])
    try:
        conn.request("GET",(p.path or "/")+("?" + p.query if p.query else ""),
                     headers={"User-Agent":"AI-Factory-Research/0.1","Accept":"text/html,text/plain,application/json",
                              "Accept-Encoding":"identity"})
        r=conn.getresponse()
        if r.status!=200: raise ValueError("source_unavailable_no_redirect")
        mime=r.getheader("Content-Type","").split(";")[0]
        if mime not in ("text/html","text/plain","application/json","text/markdown"):
            raise ValueError("unsupported_source_type")
        data=r.read(262145)
        if len(data)>262144: raise ValueError("source_too_large")
        text=data.decode("utf-8",errors="replace")
        if mime=="text/html":
            reader=Reader()
            reader.feed(text)
            text=reader.text()
        return text[:12000]
    finally: conn.close()

def collect(store,project,fetcher=fetch):
    rows=store.read("SELECT url FROM sources WHERE project_id=? ORDER BY id LIMIT 4",(project,))
    result=[]
    for row in rows:
        try: body=fetcher(row["url"])
        except (ValueError,OSError,http.client.HTTPException):
            with store.tx() as c: store.event(c,None,"research_source_unavailable","source fetch failed")
            continue
        digest=hashlib.sha256(body.encode()).hexdigest()
        with store.tx() as c:
            c.execute("INSERT OR IGNORE INTO research_notes(project_id,source,digest,body,created) VALUES(?,?,?,?,?)",
                      (project,row["url"],digest,body,store.clock()))
        result.append({"url":row["url"],"sha256":digest,"excerpt":body[:3000]})
    return result
