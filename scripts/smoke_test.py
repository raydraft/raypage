"""Exercise a fresh disposable container. Refuses any already configured archive."""
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
import http.cookiejar
import http.client

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import __version__

def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(path, data=None, headers=None):
        req = urllib.request.Request(base + path, data=data, headers=headers or {})
        with opener.open(req, timeout=30) as response:
            return response.read()

    for attempt in range(30):
        try:
            health = json.loads(request("/api/health"))
            break
        except (OSError, http.client.HTTPException):
            if attempt == 29:
                raise
            time.sleep(1)
    assert health["ok"] and health["version"] == __version__
    assert json.loads(request("/api/auth/status"))["setup_required"], "Use a fresh disposable archive"
    assert "Raypage" in request("/").decode()
    assert b"GNU AFFERO GENERAL PUBLIC LICENSE" in request("/api/license")
    try:
        request("/api/source")
    except urllib.error.HTTPError as error:
        assert error.code == 404
    else:
        raise AssertionError("Removed source download must return 404")
    request("/api/auth/setup", json.dumps({"email": "smoke@example.test", "password": "synthetic-smoke-password"}).encode(),
            {"Content-Type": "application/json"})
    workspaces = json.loads(request("/api/workspaces"))
    headers = {"X-Workspace-ID": workspaces[0]["id"]}
    pdf = (Path(__file__).resolve().parents[1] / "assets/raypage-trennblatt.pdf").read_bytes()
    boundary = "raypage-smoke-boundary"
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="title"\r\n\r\nSynthetic smoke document\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="separator.pdf"\r\n'
            f'Content-Type: application/pdf\r\n\r\n').encode() + pdf + f"\r\n--{boundary}--\r\n".encode()
    uploaded = json.loads(request("/api/documents", body, {**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"}))
    file_url = f'/api/versions/{uploaded["version"]["id"]}/file?workspace_id={workspaces[0]["id"]}'
    assert request(file_url).startswith(b"%PDF")
    assert len(json.loads(request("/api/documents", headers=headers))) == 1
    print("Container smoke passed: license, removed source endpoint, fresh setup, persistent upload and original-file access")


if __name__ == "__main__":
    main()
