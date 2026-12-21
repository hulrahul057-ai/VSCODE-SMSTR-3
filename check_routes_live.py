"""
Jalankan: python check_routes_live.py
Cek semua route bermasalah di server live (port 5000) mode lokal.
"""
import urllib.request
import urllib.error
import http.cookiejar

BASE = "http://127.0.0.1:5000"

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

routes = [
    "/",
    "/pemeriksaan",
    "/laboratorium",
    "/resep",
    "/admin/laboratorium",
    "/pasien",
    "/kunjungan",
]

for route in routes:
    url = BASE + route
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "check/1.0"})
        with opener.open(req, timeout=5) as r:
            status = r.status
            final_url = r.url
        print(f"[{status}] {route}  →  {final_url}")
    except urllib.error.HTTPError as e:
        print(f"[{e.code}] {route}  ERROR: {e.reason}")
    except Exception as e:
        print(f"[ERR] {route}  {type(e).__name__}: {e}")
