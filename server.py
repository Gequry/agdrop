#!/usr/bin/env python3
"""
AgDrop - Ayni agdaki cihazlar icin yuksek performansli, hafif dosya ve mesaj paylasim sunucusu.
Harici kutuphane gerektirmez (yalnizca Python 3 standart kutuphanesi).
"""

import atexit
import collections
import ctypes
import hashlib
import json
import mimetypes
import os
import queue
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mdns import MdnsResponder
from qr_svg import generate_qr_svg

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
TEMP_DIR = tempfile.mkdtemp(prefix="agdrop_files_")

CLOUD_PORT_ENV = os.environ.get("PORT", "").strip()
IS_CLOUD = bool(CLOUD_PORT_ENV) or os.environ.get("AGDROP_PUBLIC", "").strip() in ("1", "true", "yes")
DEFAULT_PORT = int(CLOUD_PORT_ENV or os.environ.get("AGDROP_PORT", "0"))  # 0 = once 80 dene, olmazsa 8080
MDNS_HOST = os.environ.get("AGDROP_HOST", "agdrop.local").strip(".").lower()
CHUNK_SIZE = 65536  # 64 KB streaming chunks for low RAM usage
_default_max_mb = "250" if IS_CLOUD else "2048"
MAX_FILE_BYTES = int(os.environ.get("AGDROP_MAX_FILE_MB", _default_max_mb)) * 1024 * 1024
MAX_MESSAGE_CHARS = 65536
PEER_TIMEOUT_SEC = 25.0
FILE_TTL_SEC = (10 * 60) if IS_CLOUD else (20 * 60)
SSE_HEARTBEAT_SEC = 10.0 if IS_CLOUD else 5.0

TRANSFER_ID_RE = re.compile(r"^[a-f0-9]{16,32}$")

ADJECTIVES = [
    "Mavi", "Hizli", "Sakin", "Parlak", "Gumus", "Yesil",
    "Altin", "Cesur", "Nazik", "Serin", "Kizil", "Durgun",
    "Atik", "Berrak", "Uysal", "Dinamik",
]
ANIMALS = [
    "Tilki", "Kartal", "Yunus", "Baykus", "Kedi", "Kurt",
    "Kirpi", "Sincap", "Sahin", "Geyik", "Marti", "Puma",
    "Kaplan", "Panda", "Tavsan", "Penguen",
]

# Preload tiny static files in memory? Serving from disk is already instant,
# and lets edits reflect immediately without restarting.
STATIC_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
    ".png": "image/png",
}


def cleanup_temp_dir():
    try:
        if os.path.isdir(TEMP_DIR):
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
    except Exception:
        pass


atexit.register(cleanup_temp_dir)


def detect_lan_ips():
    ips = []
    # Primary outbound interface IP (does not send actual packets)
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("10.255.255.255", 1))
        primary = s.getsockname()[0]
        s.close()
        if primary and not primary.startswith("127."):
            ips.append(primary)
    except Exception:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass

    if not ips:
        ips.append("127.0.0.1")
    return ips


def detect_device_info(user_agent):
    ua = (user_agent or "").lower()
    if "ipad" in ua or ("tablet" in ua) or ("android" in ua and "mobile" not in ua):
        dev_type = "tablet"
        if "ipad" in ua:
            label = "iPad"
        elif "android" in ua:
            label = "Android Tablet"
        else:
            label = "Tablet"
    elif "iphone" in ua or "ipod" in ua or "mobile" in ua or "android" in ua or "windows phone" in ua:
        dev_type = "phone"
        if "iphone" in ua:
            label = "iPhone"
        elif "android" in ua:
            label = "Android Telefon"
        else:
            label = "Telefon"
    else:
        dev_type = "desktop"
        if "windows" in ua:
            label = "Windows PC"
        elif "mac os" in ua or "macintosh" in ua:
            label = "Mac"
        elif "cros" in ua:
            label = "Chromebook"
        elif "linux" in ua:
            label = "Linux PC"
        else:
            label = "Bilgisayar"
    return dev_type, label


def sanitize_filename(name):
    name = (name or "dosya").strip()
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    if not name or name in (".", ".."):
        name = "dosya"
    return name[:180]


def make_content_disposition(filename):
    ascii_fallback = re.sub(r"[^\x20-\x7e]", "_", filename)
    ascii_fallback = ascii_fallback.replace('"', "'").replace("\\", "_")
    utf8_encoded = urllib.parse.quote(filename, safe="")
    return 'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (ascii_fallback, utf8_encoded)


def sanitize_room_code(raw):
    s = (raw or "").strip().lower()
    s = re.sub(r"[^a-z0-9_-]", "", s)
    return s[:24]


def resolve_room_key(room_code, client_ip):
    clean = sanitize_room_code(room_code)
    if clean:
        return "room:" + clean, clean
    if IS_CLOUD:
        digest = hashlib.sha256((client_ip or "unknown").encode("utf-8")).hexdigest()[:16]
        return "ip:" + digest, ""
    return "lan", ""


class Hub:
    """Thread-safe registry for peers (isolated by room/network), event queues, and transfers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.peers = {}      # peer_id -> dict
        self.transfers = {}  # transfer_id -> dict
        self.seq = 0

    def _random_name(self, used_names):
        for _ in range(30):
            cand = "%s %s" % (random.choice(ADJECTIVES), random.choice(ANIMALS))
            if cand not in used_names:
                return cand
        return "Cihaz %d" % random.randint(100, 999)

    def _peer_public_dict(self, p):
        return {
            "id": p["id"],
            "name": p["name"],
            "deviceType": p["device_type"],
            "deviceLabel": p["device_label"],
            "ip": "" if IS_CLOUD else p["ip"],
            "room": p["room_code"],
        }

    def _push_event_locked(self, peer, event_type, payload):
        item = {"event": event_type, "data": payload}
        dead = []
        for q in peer["streams"]:
            try:
                q.put_nowait(item)
            except queue.Full:
                dead.append(q)
        for q in dead:
            peer["streams"].discard(q)
        if not peer["streams"]:
            peer["poll_queue"].append(item)

    def _room_peers_locked(self, room_key, exclude_id=None):
        items = [
            self._peer_public_dict(x)
            for x in self.peers.values()
            if x["room_key"] == room_key and x["id"] != exclude_id
        ]
        items.sort(key=lambda x: x["name"].lower())
        return items

    def _broadcast_room_locked(self, room_key):
        room_members = [p for p in self.peers.values() if p["room_key"] == room_key]
        pub_all = [self._peer_public_dict(p) for p in room_members]
        pub_all.sort(key=lambda x: x["name"].lower())
        total = len(pub_all)
        for p in room_members:
            others = [x for x in pub_all if x["id"] != p["id"]]
            self._push_event_locked(p, "peers", {"peers": others, "total": total})

    def register(self, peer_id, custom_name, user_agent, ip, client_device_type=None, room_code=""):
        with self.lock:
            now = time.monotonic()
            room_key, clean_room = resolve_room_key(room_code, ip)
            dev_type, dev_label = detect_device_info(user_agent)
            if client_device_type in ("phone", "tablet", "desktop"):
                dev_type = client_device_type

            used_names = {
                p["name"] for pid, p in self.peers.items()
                if pid != peer_id and p["room_key"] == room_key
            }
            clean_name = (custom_name or "").strip()[:32]
            if not clean_name:
                if peer_id in self.peers:
                    clean_name = self.peers[peer_id]["name"]
                else:
                    clean_name = self._random_name(used_names)

            old_room_key = None
            if peer_id in self.peers:
                p = self.peers[peer_id]
                if p["room_key"] != room_key:
                    old_room_key = p["room_key"]
                p["name"] = clean_name
                p["device_type"] = dev_type
                p["device_label"] = dev_label
                p["ip"] = ip
                p["room_key"] = room_key
                p["room_code"] = clean_room
                p["last_seen"] = now
            else:
                p = {
                    "id": peer_id,
                    "name": clean_name,
                    "device_type": dev_type,
                    "device_label": dev_label,
                    "ip": ip,
                    "room_key": room_key,
                    "room_code": clean_room,
                    "last_seen": now,
                    "streams": set(),
                    "poll_queue": collections.deque(maxlen=64),
                }
                self.peers[peer_id] = p

            if old_room_key:
                self._broadcast_room_locked(old_room_key)
            self._broadcast_room_locked(room_key)
            others = self._room_peers_locked(room_key, exclude_id=peer_id)
            return self._peer_public_dict(p), others

    def rename(self, peer_id, new_name):
        clean_name = (new_name or "").strip()[:32]
        if not clean_name:
            return None
        with self.lock:
            p = self.peers.get(peer_id)
            if not p:
                return None
            p["name"] = clean_name
            p["last_seen"] = time.monotonic()
            self._broadcast_room_locked(p["room_key"])
            return self._peer_public_dict(p)

    def touch(self, peer_id):
        with self.lock:
            p = self.peers.get(peer_id)
            if p:
                p["last_seen"] = time.monotonic()
                return True
            return False

    def leave(self, peer_id):
        with self.lock:
            p = self.peers.pop(peer_id, None)
            if p:
                for q in list(p["streams"]):
                    try:
                        q.put_nowait(None)
                    except queue.Full:
                        pass
                p["streams"].clear()
                self._broadcast_room_locked(p["room_key"])

    def attach_stream(self, peer_id):
        with self.lock:
            p = self.peers.get(peer_id)
            if not p:
                return None, None
            p["last_seen"] = time.monotonic()
            q = queue.Queue(maxsize=128)
            p["streams"].add(q)
            while p["poll_queue"]:
                try:
                    q.put_nowait(p["poll_queue"].popleft())
                except queue.Full:
                    break
            others = self._room_peers_locked(p["room_key"], exclude_id=peer_id)
            return q, others

    def detach_stream(self, peer_id, q):
        with self.lock:
            p = self.peers.get(peer_id)
            if p:
                p["streams"].discard(q)
                p["last_seen"] = time.monotonic()

    def poll_events(self, peer_id):
        with self.lock:
            p = self.peers.get(peer_id)
            if not p:
                return None
            p["last_seen"] = time.monotonic()
            events = list(p["poll_queue"])
            p["poll_queue"].clear()
            others = self._room_peers_locked(p["room_key"], exclude_id=peer_id)
            return events, others

    def send_message(self, from_id, to_id, text):
        text = (text or "").strip()
        if not text:
            return None, "Mesaj bos olamaz."
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[:MAX_MESSAGE_CHARS]
        with self.lock:
            sender = self.peers.get(from_id)
            if not sender:
                return None, "Gonderen cihaz kayitli degil."
            sender["last_seen"] = time.monotonic()
            rk = sender["room_key"]

            if to_id == "all":
                targets = [
                    p for pid, p in self.peers.items()
                    if pid != from_id and p["room_key"] == rk
                ]
            else:
                target = self.peers.get(to_id)
                targets = [target] if (target and target["room_key"] == rk) else []

            if not targets:
                return None, "Hedef cihaz cevrimdisi."

            msg_id = uuid.uuid4().hex[:12]
            ts = int(time.time() * 1000)
            payload = {
                "id": msg_id,
                "fromId": from_id,
                "fromName": sender["name"],
                "fromDevice": sender["device_type"],
                "broadcast": (to_id == "all"),
                "text": text,
                "ts": ts,
            }
            for t in targets:
                self._push_event_locked(t, "message", payload)
            return {"id": msg_id, "ts": ts, "delivered": len(targets)}, None

    def register_transfer(self, transfer_id, from_id, to_id, filename, mime_type, size, path):
        with self.lock:
            sender = self.peers.get(from_id)
            if not sender:
                return None, "Gonderen cihaz kayitli degil."
            sender["last_seen"] = time.monotonic()
            rk = sender["room_key"]

            if to_id == "all":
                targets = [
                    p for pid, p in self.peers.items()
                    if pid != from_id and p["room_key"] == rk
                ]
            else:
                target = self.peers.get(to_id)
                targets = [target] if (target and target["room_key"] == rk) else []

            if not targets:
                return None, "Hedef cihaz cevrimdisi."

            now = time.monotonic()
            ts = int(time.time() * 1000)
            self.transfers[transfer_id] = {
                "id": transfer_id,
                "from_id": from_id,
                "from_name": sender["name"],
                "to_id": to_id,
                "room_key": rk,
                "allowed_targets": {t["id"] for t in targets},
                "filename": filename,
                "mime": mime_type or "application/octet-stream",
                "size": size,
                "path": path,
                "created": now,
                "downloads": 0,
            }
            offer = {
                "id": transfer_id,
                "fromId": from_id,
                "fromName": sender["name"],
                "fromDevice": sender["device_type"],
                "broadcast": (to_id == "all"),
                "filename": filename,
                "mime": mime_type or "application/octet-stream",
                "size": size,
                "ts": ts,
            }
            for t in targets:
                self._push_event_locked(t, "file_offer", offer)
            return {"id": transfer_id, "delivered": len(targets), "ts": ts}, None

    def get_transfer(self, transfer_id):
        with self.lock:
            tr = self.transfers.get(transfer_id)
            if not tr:
                return None
            return dict(tr)

    def notify_transfer_status(self, transfer_id, actor_peer_id, status):
        remove_path = None
        with self.lock:
            tr = self.transfers.get(transfer_id)
            if not tr:
                return
            actor = self.peers.get(actor_peer_id)
            actor_name = actor["name"] if actor else "Bir cihaz"
            sender = self.peers.get(tr["from_id"])
            if status == "downloaded":
                tr["downloads"] += 1
            if sender:
                self._push_event_locked(sender, "transfer_ack", {
                    "id": transfer_id,
                    "filename": tr["filename"],
                    "status": status,
                    "byName": actor_name,
                })
            if status == "declined" and tr["to_id"] != "all":
                remove_path = tr["path"]
                self.transfers.pop(transfer_id, None)
        if remove_path and os.path.exists(remove_path):
            try:
                os.remove(remove_path)
            except OSError:
                pass

    def janitor_sweep(self):
        now = time.monotonic()
        stale_paths = []
        with self.lock:
            expired_peers = [
                (pid, p["room_key"]) for pid, p in self.peers.items()
                if not p["streams"] and (now - p["last_seen"]) > PEER_TIMEOUT_SEC
            ]
            touched_rooms = set()
            for pid, rk in expired_peers:
                self.peers.pop(pid, None)
                touched_rooms.add(rk)
            for rk in touched_rooms:
                self._broadcast_room_locked(rk)

            expired_transfers = [
                tid for tid, tr in self.transfers.items()
                if (now - tr["created"]) > FILE_TTL_SEC
            ]
            for tid in expired_transfers:
                tr = self.transfers.pop(tid, None)
                if tr:
                    stale_paths.append(tr["path"])

        for path in stale_paths:
            if os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass


HUB = Hub()
SERVER_PORT = 8080
MDNS_ACTIVE = False


def format_url(host, port):
    return "http://%s" % host if port == 80 else "http://%s:%d" % (host, port)


def build_access_info(handler=None):
    if IS_CLOUD:
        origin = ""
        if handler is not None:
            host = (handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host") or "").strip()
            proto = (handler.headers.get("X-Forwarded-Proto") or "https").split(",")[0].strip().lower()
            if proto not in ("http", "https"):
                proto = "https"
            if host:
                origin = "%s://%s" % (proto, host)
        return {
            "port": SERVER_PORT,
            "isCloud": True,
            "ips": [],
            "primaryUrl": origin,
            "friendlyUrl": origin,
            "mdnsActive": False,
            "urls": [origin] if origin else [],
            "maxFileMB": MAX_FILE_BYTES // (1024 * 1024),
        }

    ips = detect_lan_ips()
    ip_urls = [format_url(ip, SERVER_PORT) for ip in ips]
    friendly_url = format_url(MDNS_HOST, SERVER_PORT) if MDNS_ACTIVE else ""
    urls = []
    if friendly_url:
        urls.append(friendly_url)
    try:
        pc_name = socket.gethostname().strip().lower()
        if pc_name and re.match(r"^[a-z0-9-]+$", pc_name):
            pc_url = format_url(pc_name + ".local", SERVER_PORT)
            if pc_url not in urls:
                urls.append(pc_url)
    except Exception:
        pass
    for u in ip_urls:
        if u not in urls:
            urls.append(u)
    return {
        "port": SERVER_PORT,
        "isCloud": False,
        "ips": ips,
        "primaryUrl": ip_urls[0],
        "friendlyUrl": friendly_url or ip_urls[0],
        "mdnsActive": MDNS_ACTIVE,
        "urls": urls,
        "maxFileMB": MAX_FILE_BYTES // (1024 * 1024),
    }


class AgDropHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            pass
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (10053, 10054, 10058):
                raise

    def log_message(self, format, *args):
        # Keep console output clean and fast (avoid per-request stdout locks)
        pass

    def _client_ip(self):
        if IS_CLOUD:
            xff = self.headers.get("X-Forwarded-For", "")
            if xff:
                first = xff.split(",")[0].strip()
                if first:
                    return first
            xri = self.headers.get("X-Real-IP", "").strip()
            if xri:
                return xri
        return self.client_address[0]

    def _send_json(self, obj, status=HTTPStatus.OK):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message, status=HTTPStatus.BAD_REQUEST):
        self._send_json({"ok": False, "error": message}, status=status)

    def _read_json(self, max_bytes=131072):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > max_bytes:
            raise ValueError("Payload too large")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, rel_path):
        if rel_path in ("", "/"):
            rel_path = "index.html"
        else:
            rel_path = rel_path.lstrip("/")
        # Prevent directory traversal
        norm = os.path.normpath(os.path.join(PUBLIC_DIR, rel_path))
        if not norm.startswith(os.path.abspath(PUBLIC_DIR) + os.sep) and norm != os.path.abspath(PUBLIC_DIR):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not os.path.isfile(norm):
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        ext = os.path.splitext(norm)[1].lower()
        ctype = STATIC_MIME.get(ext) or mimetypes.guess_type(norm)[0] or "application/octet-stream"
        size = os.path.getsize(norm)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with open(norm, "rb") as f:
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _handle_sse(self, query):
        peer_id = (query.get("id") or [""])[0]
        if not peer_id:
            self._send_error_json("Missing id")
            return
        q, others = HUB.attach_stream(peer_id)
        if q is None:
            self._send_error_json("Unknown peer", status=HTTPStatus.NOT_FOUND)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        def write_event(event_name, data_obj):
            payload = "event: %s\ndata: %s\n\n" % (
                event_name,
                json.dumps(data_obj, ensure_ascii=False),
            )
            self.wfile.write(payload.encode("utf-8"))
            self.wfile.flush()

        try:
            write_event("peers", {"peers": others, "total": len(others) + 1})
            tick = 0
            while True:
                try:
                    item = q.get(timeout=SSE_HEARTBEAT_SEC)
                    if item is None:
                        break
                    write_event(item["event"], item["data"])
                except queue.Empty:
                    tick += 1
                    HUB.touch(peer_id)
                    write_event("heartbeat", {"tick": tick, "ts": int(time.time() * 1000)})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            HUB.detach_stream(peer_id, q)

    def _handle_download(self, path, query):
        transfer_id = path.split("/api/download/", 1)[1].split("/", 1)[0]
        if not TRANSFER_ID_RE.match(transfer_id):
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid transfer ID")
            return
        tr = HUB.get_transfer(transfer_id)
        if not tr or not os.path.isfile(tr["path"]):
            self.send_error(HTTPStatus.NOT_FOUND, "Dosya suresi dolmus veya bulunamadi.")
            return

        peer_id = (query.get("peer") or [""])[0]
        file_size = os.path.getsize(tr["path"])

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", tr["mime"] or "application/octet-stream")
        self.send_header("Content-Length", str(file_size))
        self.send_header("Content-Disposition", make_content_disposition(tr["filename"]))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        try:
            with open(tr["path"], "rb") as f:
                while True:
                    chunk = f.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            HUB.notify_transfer_status(transfer_id, peer_id, "downloaded")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/api/events":
                self._handle_sse(query)
                return

            if path == "/api/poll":
                peer_id = (query.get("id") or [""])[0]
                res = HUB.poll_events(peer_id)
                if res is None:
                    self._send_error_json("Unknown peer", status=HTTPStatus.NOT_FOUND)
                    return
                events, others = res
                self._send_json({
                    "ok": True,
                    "events": events,
                    "peers": others,
                    "ts": int(time.time() * 1000),
                })
                return

            if path == "/healthz":
                self._send_json({"ok": True, "cloud": IS_CLOUD})
                return

            if path == "/api/info":
                self._send_json({"ok": True, **build_access_info(self)})
                return

            if path == "/api/qr.svg":
                target_url = (query.get("url") or [""])[0].strip()
                if not target_url:
                    target_url = build_access_info(self)["primaryUrl"] or "https://agdrop"
                svg = generate_qr_svg(target_url).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(svg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(svg)
                return

            if path.startswith("/api/download/"):
                self._handle_download(path, query)
                return

            self._serve_static(path)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            try:
                self._send_error_json(str(exc), status=HTTPStatus.INTERNAL_SERVER_ERROR)
            except Exception:
                pass

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/api/register":
                data = self._read_json()
                peer_id = str(data.get("id") or uuid.uuid4().hex[:16])[:32]
                peer_id = re.sub(r"[^a-zA-Z0-9_-]", "", peer_id) or uuid.uuid4().hex[:16]
                custom_name = data.get("name", "")
                room_code = data.get("room", "")
                client_dev = data.get("deviceType")
                ua = self.headers.get("User-Agent", "")
                me, others = HUB.register(
                    peer_id, custom_name, ua, self._client_ip(), client_dev, room_code=room_code
                )
                info = build_access_info(self)
                self._send_json({
                    "ok": True,
                    "me": me,
                    "room": me.get("room", ""),
                    "peers": others,
                    **info,
                })
                return

            if path == "/api/rename":
                data = self._read_json()
                me = HUB.rename(str(data.get("id", "")), data.get("name", ""))
                if not me:
                    self._send_error_json("Gecersiz cihaz veya isim.")
                    return
                self._send_json({"ok": True, "me": me})
                return

            if path == "/api/heartbeat":
                data = self._read_json()
                ok = HUB.touch(str(data.get("id", "")))
                self._send_json({"ok": ok, "ts": int(time.time() * 1000)})
                return

            if path == "/api/leave":
                try:
                    data = self._read_json()
                    peer_id = str(data.get("id", ""))
                except Exception:
                    peer_id = (query.get("id") or [""])[0]
                if peer_id:
                    HUB.leave(peer_id)
                self._send_json({"ok": True})
                return

            if path == "/api/message":
                data = self._read_json()
                res, err = HUB.send_message(
                    str(data.get("from", "")),
                    str(data.get("to", "")),
                    data.get("text", ""),
                )
                if err:
                    self._send_error_json(err, status=HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, **res})
                return

            if path == "/api/decline":
                data = self._read_json()
                tid = str(data.get("transferId", ""))
                pid = str(data.get("peerId", ""))
                if TRANSFER_ID_RE.match(tid):
                    HUB.notify_transfer_status(tid, pid, "declined")
                self._send_json({"ok": True})
                return

            if path == "/api/upload":
                from_id = (query.get("from") or [""])[0]
                to_id = (query.get("to") or [""])[0]
                raw_name = (query.get("name") or ["dosya"])[0]
                mime_type = (query.get("type") or ["application/octet-stream"])[0][:120]
                filename = sanitize_filename(raw_name)

                content_length = int(self.headers.get("Content-Length", "-1"))
                if content_length < 0:
                    self._send_error_json("Content-Length eksik.", status=HTTPStatus.LENGTH_REQUIRED)
                    return
                if content_length > MAX_FILE_BYTES:
                    self._send_error_json(
                        "Dosya boyutu siniri (%d MB) asildi." % (MAX_FILE_BYTES // (1024 * 1024)),
                        status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    )
                    return

                transfer_id = uuid.uuid4().hex[:24]
                dest_path = os.path.join(TEMP_DIR, transfer_id)
                remaining = content_length
                written = 0
                try:
                    with open(dest_path, "wb") as out:
                        while remaining > 0:
                            to_read = CHUNK_SIZE if remaining > CHUNK_SIZE else remaining
                            chunk = self.rfile.read(to_read)
                            if not chunk:
                                raise IOError("Baglanti yarida kesildi.")
                            out.write(chunk)
                            written += len(chunk)
                            remaining -= len(chunk)
                except Exception as exc:
                    if os.path.exists(dest_path):
                        try:
                            os.remove(dest_path)
                        except OSError:
                            pass
                    self._send_error_json("Yukleme kesildi: %s" % exc, status=HTTPStatus.BAD_REQUEST)
                    return

                res, err = HUB.register_transfer(
                    transfer_id, from_id, to_id, filename, mime_type, written, dest_path
                )
                if err:
                    if os.path.exists(dest_path):
                        try:
                            os.remove(dest_path)
                        except OSError:
                            pass
                    self._send_error_json(err, status=HTTPStatus.BAD_REQUEST)
                    return

                self._send_json({"ok": True, **res})
                return

            self._send_error_json("Bilinmeyen endpoint.", status=HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:
            try:
                self._send_error_json(str(exc), status=HTTPStatus.INTERNAL_SERVER_ERROR)
            except Exception:
                pass


DISCOVERY_PORT = 45808


def discovery_responder_loop(stop_event):
    """Masaustu istemcilerin (Linux/Windows) sunucuyu IP yazmadan otomatik bulmasi icin UDP yanitlayici."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", DISCOVERY_PORT))
        sock.settimeout(1.0)
    except OSError:
        return

    try:
        while not stop_event.is_set():
            try:
                data, addr = sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                break
            if data.strip() == b"AGDROP_DISCOVER":
                info = build_access_info()
                reply = json.dumps({
                    "service": "agdrop",
                    "port": SERVER_PORT,
                    "host": socket.gethostname(),
                    "url": info["primaryUrl"],
                    "urls": info["urls"],
                }).encode("utf-8")
                try:
                    sock.sendto(reply, addr)
                except OSError:
                    pass
    finally:
        try:
            sock.close()
        except OSError:
            pass


FW_RULE_HTTP = "AgDrop-Temp-HTTP"
FW_RULE_UDP = "AgDrop-Temp-UDP"
_WIN_CTRL_HANDLER_REF = None


def _is_windows_admin():
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run_netsh(args):
    kwargs = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "timeout": 5,
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        res = subprocess.run(["netsh"] + args, **kwargs)
        return res.returncode == 0
    except Exception:
        return False


class TempWindowsFirewall:
    """Windows Guvenlik Duvari'nda yalnizca yerel ag icin gecici port izni acar ve kapaninca siler."""

    def __init__(self):
        self.active = False
        self._lock = threading.Lock()

    def open_ports(self, tcp_port, udp_port):
        if not _is_windows_admin():
            return False
        with self._lock:
            # Onceki bir elektrik kesintisi/cokmeden kalan kural varsa temizle
            _run_netsh(["advfirewall", "firewall", "delete", "rule", "name=" + FW_RULE_HTTP])
            _run_netsh(["advfirewall", "firewall", "delete", "rule", "name=" + FW_RULE_UDP])

            ok_http = _run_netsh([
                "advfirewall", "firewall", "add", "rule",
                "name=" + FW_RULE_HTTP,
                "dir=in", "action=allow", "protocol=TCP",
                "localport=%d" % int(tcp_port),
                "remoteip=localsubnet", "enable=yes",
            ])
            ok_udp = _run_netsh([
                "advfirewall", "firewall", "add", "rule",
                "name=" + FW_RULE_UDP,
                "dir=in", "action=allow", "protocol=UDP",
                "localport=%d" % int(udp_port),
                "remoteip=localsubnet", "enable=yes",
            ])
            self.active = ok_http or ok_udp
            return self.active

    def cleanup(self):
        with self._lock:
            if not self.active:
                return
            self.active = False
            _run_netsh(["advfirewall", "firewall", "delete", "rule", "name=" + FW_RULE_HTTP])
            _run_netsh(["advfirewall", "firewall", "delete", "rule", "name=" + FW_RULE_UDP])


def _install_windows_close_handler(on_close_fn):
    """Pencere carpi (X) dugmesinden kapatildiginda bile temizlik calismasini saglar."""
    global _WIN_CTRL_HANDLER_REF
    if os.name != "nt":
        return
    try:
        handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

        def _handler(ctrl_type):
            # 0=CTRL_C, 1=CTRL_BREAK, 2=CTRL_CLOSE (X butonu), 5=LOGOFF, 6=SHUTDOWN
            if ctrl_type in (0, 1, 2, 5, 6):
                try:
                    on_close_fn(immediate=(ctrl_type in (2, 5, 6)))
                except Exception:
                    pass
                return 1
            return 0

        _WIN_CTRL_HANDLER_REF = handler_type(_handler)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_WIN_CTRL_HANDLER_REF, 1)
    except Exception:
        pass


def janitor_loop(stop_event):
    while not stop_event.wait(5.0):
        try:
            HUB.janitor_sweep()
        except Exception:
            pass


def main():
    global SERVER_PORT, MDNS_ACTIVE
    requested_port = DEFAULT_PORT
    use_temp_fw = False
    for arg in sys.argv[1:]:
        if arg == "--temp-firewall":
            use_temp_fw = True
        else:
            try:
                requested_port = int(arg)
            except ValueError:
                pass

    stop_event = threading.Event()
    janitor = threading.Thread(target=janitor_loop, args=(stop_event,), daemon=True)
    janitor.start()

    ThreadingHTTPServer.allow_reuse_address = True
    server = None
    if requested_port > 0:
        server = ThreadingHTTPServer(("0.0.0.0", requested_port), AgDropHandler)
        SERVER_PORT = requested_port
    else:
        # Port 80 musaitse port yazmadan (http://agdrop.local) ac, degilse 8080 kullan
        for cand_port in (80, 8080):
            try:
                server = ThreadingHTTPServer(("0.0.0.0", cand_port), AgDropHandler)
                SERVER_PORT = cand_port
                break
            except OSError:
                continue
        if server is None:
            server = ThreadingHTTPServer(("0.0.0.0", 0), AgDropHandler)
            SERVER_PORT = server.server_address[1]

    server.daemon_threads = True

    temp_fw = TempWindowsFirewall()
    fw_opened = False
    if use_temp_fw:
        fw_opened = temp_fw.open_ports(SERVER_PORT, DISCOVERY_PORT)
        atexit.register(temp_fw.cleanup)

    mdns = None
    if not IS_CLOUD:
        ips = detect_lan_ips()
        mdns = MdnsResponder(MDNS_HOST, ips[0])
        MDNS_ACTIVE = mdns.start()
        disc_thread = threading.Thread(target=discovery_responder_loop, args=(stop_event,), daemon=True)
        disc_thread.start()
    else:
        ips = []
        MDNS_ACTIVE = False

    print("=" * 60)
    print("  AgDrop - Dosya & Mesaj Paylasimi (%s)" % ("Bulut Modu" if IS_CLOUD else "Yerel Ag"))
    print("=" * 60)
    if IS_CLOUD:
        print("  Dinlenen port : 0.0.0.0:%d" % SERVER_PORT)
        print("  Oda izolasyonu: Aktif (Ayni dis IP + Ozel Oda Kodu)")
    else:
        if MDNS_ACTIVE:
            print("  Kolay adres   : %s" % format_url(MDNS_HOST, SERVER_PORT))
        print("  Bu cihazda ac : %s" % format_url("localhost", SERVER_PORT))
        for ip in ips:
            print("  IP adresi     : %s" % format_url(ip, SERVER_PORT))
    if fw_opened:
        print("  Guvenlik Duv. : Gecici yerel ag izni acildi (TCP %d, UDP %d)" % (SERVER_PORT, DISCOVERY_PORT))
        print("                  Pencere kapaninca otomatik silinecek.")
    elif use_temp_fw:
        print("  Guvenlik Duv. : Yonetici izni olmadigi icin degistirilmedi.")
    print("-" * 60)
    print("  Durdurmak icin Ctrl+C.")
    print("=" * 60)
    sys.stdout.flush()

    def graceful_stop(immediate=False):
        stop_event.set()
        temp_fw.cleanup()
        if mdns:
            mdns.stop()
        if immediate:
            cleanup_temp_dir()
            os._exit(0)
        threading.Thread(target=server.shutdown, daemon=True).start()

    def handle_sig(_signum, _frame):
        graceful_stop(immediate=False)

    signal.signal(signal.SIGINT, handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_sig)
    _install_windows_close_handler(graceful_stop)

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        stop_event.set()
        temp_fw.cleanup()
        if mdns:
            mdns.stop()
        server.server_close()
        cleanup_temp_dir()
        if fw_opened:
            print("\nGecici guvenlik duvari kurallari temizlendi. Portlar eski haline dondu.")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
