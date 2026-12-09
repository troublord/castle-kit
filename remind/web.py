"""待辦管理頁的 API：只聽 127.0.0.1，由 tailscale serve 把 :8443/api 接過來（/api/remind/… → /remind/…）。

POST 只收 Content-Type: application/json，而且有 Origin 時必須是 castle.site.ORIGIN，擋跨站網頁偷送。
實際的處理在 remind.http()；這裡只負責 HTTP。啟動時順便重寫一次管理頁。
  python3 remind/web.py            常駐（systemd castle-remind-web）
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import remind  # noqa: E402
from castle.site import ORIGIN  # noqa: E402

PORT = 8472


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/remind"):
            return remind.http(self, "GET")
        return self._send(404, {"error": "沒有這個功能"})

    def do_POST(self):
        origin = self.headers.get("Origin")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if (origin is not None and origin != ORIGIN) or ctype != "application/json":
            remind.log(f"API {self.path.split('?')[0]} 擋掉：Origin={origin} Content-Type={ctype}")
            return self._send(403, {"error": "不收這個來源的請求"})
        if self.path.startswith("/remind"):
            return remind.http(self, "POST")
        return self._send(404, {"error": "沒有這個功能"})

    def _send(self, code: int, obj: dict):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def main() -> None:
    remind.write_page()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    remind.log(f"管理頁 API 在 127.0.0.1:{PORT}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
