"""Existing Cloudflare Tunnel ingress -> validated loopback engine. No key or payload logging."""
import http.client
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

class PublicHandler(BaseHTTPRequestHandler):
    server_version="Dzip"
    def log_message(self,*args):
        pass
    def relay(self):
        path=urlsplit(self.path).path
        if self.command=="POST":
            allowed=path in ("/kakao/skill","/api/search","/api/profile","/api/answer","/api/deep")
        else:
            allowed=path in ("/","/app.js","/style.css","/health","/api/catalog") or re.fullmatch(r"/original/n[a-f0-9]+/[1-9]\d*",path)
        if not allowed:
            return self.send_error(404)
        try:
            length=int(self.headers.get("Content-Length","0"))
        except ValueError:
            return self.send_error(400)
        if length<0 or length>65536 or self.headers.get("Transfer-Encoding"):
            return self.send_error(400)
        body=self.rfile.read(length) if length else None
        forward={k:self.headers[k] for k in ("Host","Origin","Range","Content-Type","X-Dzip-Skill-Key") if self.headers.get(k)}
        conn=http.client.HTTPConnection("127.0.0.1", int(os.environ.get("DZIP_PORT","18766")), timeout=240 if path=="/api/deep" else 80)
        sent=False
        try:
            conn.request(self.command,path,body,forward)
            r=conn.getresponse()
            public_json=None
            if path=="/api/search" and r.status==200:
                public=json.loads(r.read())
                public.pop("source",None)
                public_json=json.dumps(public,ensure_ascii=False).encode("utf8")
            self.send_response(r.status)
            for name,value in r.getheaders():
                if name.lower()=="content-length" and public_json is not None:
                    value=str(len(public_json))
                if name.lower() not in ("connection","transfer-encoding","server","date","keep-alive"):
                    self.send_header(name,value)
            self.end_headers()
            sent=True
            if public_json is not None:
                self.wfile.write(public_json)
            elif self.command!="HEAD":
                while chunk:=r.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError):
            pass
        except (TimeoutError,ConnectionError,OSError,http.client.HTTPException):
            if not sent and not self.wfile.closed:
                self.send_error(502)
        finally:
            conn.close()
    do_GET=relay
    do_HEAD=relay
    do_POST=relay

if __name__=="__main__":
    with ThreadingHTTPServer(("127.0.0.1",int(os.environ.get("DZIP_INGRESS_PORT","8767"))),PublicHandler) as server:
        server.serve_forever()
