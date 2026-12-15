#!/usr/bin/env python3
"""MattoPhoto receiver: saves photos that an iOS Shortcut uploads over Wi-Fi.

Run it on the laptop, then run the "Send new photos" Shortcut on the iPhone
(see README.md in this folder). Uses only Python's standard library.

    python3 mattophoto_receiver.py [--folder PATH] [--port 8765] [--first-days 30]
"""

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

STATE_DIR = ".mattophoto"
CHUNK = 1024 * 1024

lock = threading.Lock()
config = {}   # folder, state_dir, token, first_days
state = {}    # last_sync, hashes {sha256: filename}
session = {"saved": 0, "skipped": 0}


# ---------------------------------------------------------------- state

def load_state():
    path = config["state_dir"] / "state.json"
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    state["last_sync"] = data.get("last_sync")
    state["hashes"] = data.get("hashes", {})


def save_state():
    path = config["state_dir"] / "state.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), "utf-8")
    os.replace(tmp, path)


def load_token():
    path = config["state_dir"] / "token.txt"
    try:
        token = path.read_text("utf-8").strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(12)
    path.write_text(token + "\n", "utf-8")
    return token


# ---------------------------------------------------------------- files

SAFE = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def clean_name(raw):
    name = unquote(raw or "").replace("\\", "/").split("/")[-1]
    name = SAFE.sub("_", name).strip(" .")
    return name[:180] or "photo"


def sniff_ext(head):
    """File extension from the first bytes, for names sent without one."""
    if head[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"):
            return ".heic"
        if brand == b"qt  ":
            return ".mov"
        return ".mp4"
    return ""


def unique_path(folder, name):
    path = folder / name
    stem, ext = os.path.splitext(name)
    n = 2
    while path.exists():
        path = folder / f"{stem} ({n}){ext}"
        n += 1
    return path


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "MattoPhotoReceiver/1"

    def log_message(self, fmt, *args):  # quiet default access log
        pass

    def reply(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self, query):
        given = self.headers.get("X-Token") or (query.get("token") or [""])[0]
        if hmac.compare_digest(given.strip().encode(), config["token"].encode()):
            return True
        self.reply(403, {"error": "wrong or missing token"})
        print("  ! refused a request with a wrong token from", self.client_address[0])
        return False

    def body_chunks(self):
        """Yield the request body, plain or chunked."""
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                        pass
                    return
                while size:
                    data = self.rfile.read(min(size, CHUNK))
                    if not data:
                        raise ConnectionError("upload cut off")
                    size -= len(data)
                    yield data
                self.rfile.readline()
        else:
            left = int(self.headers.get("Content-Length") or 0)
            while left:
                data = self.rfile.read(min(left, CHUNK))
                if not data:
                    raise ConnectionError("upload cut off")
                left -= len(data)
                yield data

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path == "/":
            return self.reply(200, "MattoPhoto receiver is running.\n", "text/plain")
        if not self.authorized(query):
            return
        if url.path == "/last":
            last = state.get("last_sync")
            if not last:
                since = dt.datetime.now().astimezone() - dt.timedelta(days=config["first_days"])
                last = since.isoformat(timespec="seconds")
            return self.reply(200, last, "text/plain")
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if not self.authorized(query):
            return
        if url.path == "/upload":
            return self.upload(query)
        if url.path == "/done":
            return self.done()
        self.reply(404, {"error": "not found"})

    def upload(self, query):
        name = clean_name(self.headers.get("X-Filename") or (query.get("name") or [""])[0])
        folder = config["folder"]
        tmp = config["state_dir"] / f"incoming-{secrets.token_hex(6)}.part"
        sha = hashlib.sha256()
        size = 0
        head = b""
        try:
            with open(tmp, "wb") as out:
                for data in self.body_chunks():
                    if len(head) < 16:
                        head += data[:16]
                    sha.update(data)
                    out.write(data)
                    size += len(data)
        except Exception as e:
            tmp.unlink(missing_ok=True)
            print(f"  ! {name}: upload failed ({e})")
            return self.reply(400, {"error": str(e)})
        if size == 0:
            tmp.unlink(missing_ok=True)
            return self.reply(400, {"error": "empty upload"})

        if not os.path.splitext(name)[1]:
            name += sniff_ext(head)
        digest = sha.hexdigest()
        with lock:
            existing = folder / name
            if digest in state["hashes"] or (existing.exists() and existing.stat().st_size == size):
                tmp.unlink(missing_ok=True)
                state["hashes"].setdefault(digest, name)
                save_state()
                session["skipped"] += 1
                print(f"  = {name}: already have it, skipped")
                return self.reply(200, {"status": "skipped", "name": name})
            path = unique_path(folder, name)
            os.replace(tmp, path)
            state["hashes"][digest] = path.name
            save_state()
            session["saved"] += 1
        print(f"  + {path.name} ({size / 1e6:.1f} MB)")
        self.reply(200, {"status": "saved", "name": path.name})

    def done(self):
        raw = b"".join(self.body_chunks()).decode("utf-8", "replace").strip()
        since = raw
        try:
            since = str(json.loads(raw).get("since", "")).strip()
        except (ValueError, AttributeError):
            pass
        if not since or len(since) > 100:
            return self.reply(400, {"error": "send the start time as {\"since\": \"...\"}"})
        with lock:
            state["last_sync"] = since
            save_state()
            result = dict(session, since=since)
            session["saved"] = session["skipped"] = 0
        print(f"Sync finished: {result['saved']} saved, {result['skipped']} skipped. "
              f"Next run sends photos added after {since}.")
        self.reply(200, result)


# ---------------------------------------------------------------- main

def lan_addresses():
    addrs = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent; picks the outgoing interface
        addrs.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    host = socket.gethostname().split(".")[0]
    return addrs, host + ".local"


def main():
    p = argparse.ArgumentParser(description="Receive photos from the MattoPhoto iOS Shortcut.")
    p.add_argument("--folder", default=str(Path.home() / "Pictures" / "MattoPhoto"),
                   help="where photos are saved (default: ~/Pictures/MattoPhoto)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--first-days", type=int, default=30,
                   help="on the very first run, send photos from this many days back (default 30)")
    p.add_argument("--reset", action="store_true",
                   help="forget the last sync time, so the next run goes back --first-days again")
    args = p.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    state_dir = folder / STATE_DIR
    state_dir.mkdir(parents=True, exist_ok=True)
    for leftover in state_dir.glob("*.part"):
        leftover.unlink(missing_ok=True)
    config.update(folder=folder, state_dir=state_dir, first_days=args.first_days)
    config["token"] = load_token()
    load_state()
    if args.reset:
        state["last_sync"] = None
        save_state()

    try:
        server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    except OSError as e:
        sys.exit(f"Couldn't listen on port {args.port}: {e}. Is the receiver already running?")

    ips, mdns = lan_addresses()
    print("MattoPhoto receiver")
    print(f"  Saving into: {folder}")
    print(f"  Token:       {config['token']}")
    print("  Laptop address for the Shortcut (use whichever works on your Wi-Fi):")
    for addr in ips + [mdns]:
        print(f"    http://{addr}:{args.port}")
    last = state.get("last_sync")
    print(f"  Last sync:   {last or f'never (first run sends the last {args.first_days} days)'}")
    print("Waiting for the iPhone. Press Ctrl+C to stop.\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
