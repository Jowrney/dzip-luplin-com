"""Existing Cloudflare Tunnel ingress -> validated loopback engine and site. No key or payload logging.

When DZIP_SITE_PORT is set, the public site and admin console (app/dzip_site.py) own "/", "/admin",
static assets and the /api/public, /api/admin and /api/chat routes; the consultation app moves to
"/consult". Without DZIP_SITE_PORT every route behaves exactly as before.
"""
import http.client
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ENGINE_POST=("/kakao/skill","/api/search","/api/profile","/api/answer","/api/deep")
ENGINE_GET=("/app.js","/style.css","/health","/api/catalog")
SITE_PORT=os.environ.get("DZIP_SITE_PORT")
ENGINE_HEADERS=("Host","Origin","Range","Content-Type","X-Dzip-Skill-Key")
SITE_HEADERS=("Host","Origin","Content-Type","Cookie","Accept","Sec-Fetch-Site","CF-Connecting-IP","CF-Visitor",
              "X-Forwarded-Proto","X-Forwarded-Host","If-None-Match","If-Modified-Since")

def site_route(method,path):
    if not SITE_PORT: return False
    if method=="POST":
        return path=="/api/chat/message" or bool(re.fullmatch(r"/api/admin/[a-z/]{2,40}",path))
    return (path in ("/","/index.html","/admin","/admin/") or path.startswith("/api/public/") or path.startswith("/api/admin/")
            or bool(re.fullmatch(r"/(assets|brand)/[A-Za-z0-9][A-Za-z0-9._-]{0,80}",path)))

class PublicHandler(BaseHTTPRequestHandler):
    server_version="Dzip"
    def log_message(self,*args):
        pass
    def relay(self):
        parts=urlsplit(self.path)
        path=parts.path
        to_site=site_route(self.command,path)
        target=path
        if to_site:
            target=path+("?"+parts.query if parts.query else "")
        elif SITE_PORT and path=="/consult" and self.command!="POST":
            target="/"
        elif self.command=="POST":
            if path not in ENGINE_POST: return self.send_error(404)
        else:
            allowed=(path in ENGINE_GET or (path=="/" and not SITE_PORT)
                     or re.fullmatch(r"/original/n[a-f0-9]+/[1-9]\d*",path))
            if not allowed:
                return self.send_error(404)
        try:
            length=int(self.headers.get("Content-Length","0"))
        except ValueError:
            return self.send_error(400)
        if length<0 or length>65536 or self.headers.get("Transfer-Encoding"):
            return self.send_error(400)
        body=self.rfile.read(length) if length else None
        names=SITE_HEADERS if to_site else ENGINE_HEADERS
        forward={k:self.headers[k] for k in names if self.headers.get(k)}
        if body is not None: forward["Content-Length"]=str(len(body))
        port=int(SITE_PORT) if to_site else int(os.environ.get("DZIP_PORT","18766"))
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=240 if path=="/api/deep" else 80)
        sent=False
        try:
            conn.request(self.command,target,body,forward)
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
