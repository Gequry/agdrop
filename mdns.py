"""
Sifir bagimlilikli saf Python mDNS (RFC 6762) yanitlayici.
Ayni agdaki cihazlarin IP yazmadan 'agdrop.local' adresiyle erismesini saglar.
"""

import socket
import struct
import threading
import time

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353


def _encode_dns_name(name):
    parts = [p for p in name.strip(".").split(".") if p]
    out = bytearray()
    for part in parts:
        b = part.encode("ascii", "ignore")
        out.append(len(b))
        out.extend(b)
    out.append(0)
    return bytes(out)


def _decode_dns_name(packet, offset):
    labels = []
    jumped = False
    orig_offset = offset
    seen = 0
    while offset < len(packet) and seen < 64:
        seen += 1
        length = packet[offset]
        if length == 0:
            offset += 1
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(packet):
                return "", len(packet)
            ptr = ((length & 0x3F) << 8) | packet[offset + 1]
            if not jumped:
                orig_offset = offset + 2
                jumped = True
            offset = ptr
        else:
            offset += 1
            if offset + length > len(packet):
                return "", len(packet)
            labels.append(packet[offset:offset + length].decode("ascii", "ignore"))
            offset += length
    return ".".join(labels).lower(), (orig_offset if jumped else offset)


def build_a_response(hostname, ip_str, ttl=120):
    # DNS Header: ID=0, Flags=0x8400 (Response + Authoritative), QD=0, AN=1, NS=0, AR=0
    header = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0)
    name_bytes = _encode_dns_name(hostname)
    rdata = socket.inet_aton(ip_str)
    # TYPE=A(1), CLASS=IN(1)|CacheFlush(0x8000)=0x8001, TTL, RDLENGTH=4
    answer = name_bytes + struct.pack("!HHIH", 1, 0x8001, ttl, 4) + rdata
    return header + answer


def parse_queries(packet):
    if len(packet) < 12:
        return []
    _txid, flags, qdcount, _anc, _nsc, _arc = struct.unpack("!HHHHHH", packet[:12])
    # Yalnizca sorgulari (QR=0) isle
    if (flags & 0x8000) != 0 or qdcount == 0:
        return []
    offset = 12
    queries = []
    for _ in range(min(qdcount, 16)):
        qname, offset = _decode_dns_name(packet, offset)
        if offset + 4 > len(packet):
            break
        qtype, qclass = struct.unpack("!HH", packet[offset:offset + 4])
        offset += 4
        unicast = bool(qclass & 0x8000)
        cls = qclass & 0x7FFF
        queries.append((qname, qtype, cls, unicast))
    return queries


class MdnsResponder:
    """Arka planda agdrop.local icin mDNS A kaydi yaniti verir."""

    def __init__(self, hostname, ip_str):
        self.hostname = hostname.strip(".").lower()
        self.ip_str = ip_str
        self.sock = None
        self.stop_event = threading.Event()
        self.thread = None
        self.active = False

    def start(self):
        if not self.ip_str or self.ip_str.startswith("127."):
            return False
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            sock.bind(("", MDNS_PORT))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            try:
                sock.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_MULTICAST_IF,
                    socket.inet_aton(self.ip_str),
                )
            except OSError:
                pass
            mreq = struct.pack(
                "4s4s",
                socket.inet_aton(MDNS_GROUP),
                socket.inet_aton(self.ip_str),
            )
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except OSError:
                mreq_any = struct.pack(
                    "4s4s",
                    socket.inet_aton(MDNS_GROUP),
                    socket.inet_aton("0.0.0.0"),
                )
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq_any)

            sock.settimeout(1.0)
            self.sock = sock
            self.active = True
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
            return True
        except OSError:
            self.active = False
            if self.sock:
                try:
                    self.sock.close()
                except OSError:
                    pass
                self.sock = None
            return False

    def _announce(self):
        if not self.sock:
            return
        resp = build_a_response(self.hostname, self.ip_str, ttl=120)
        for _ in range(2):
            try:
                self.sock.sendto(resp, (MDNS_GROUP, MDNS_PORT))
            except OSError:
                break
            if self.stop_event.wait(0.4):
                break

    def _run(self):
        self._announce()
        resp = build_a_response(self.hostname, self.ip_str, ttl=120)
        while not self.stop_event.is_set():
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break

            queries = parse_queries(data)
            for qname, qtype, cls, unicast in queries:
                if qname == self.hostname and qtype in (1, 255) and cls in (1, 255):
                    try:
                        if unicast or addr[1] != MDNS_PORT:
                            self.sock.sendto(resp, addr)
                        self.sock.sendto(resp, (MDNS_GROUP, MDNS_PORT))
                    except OSError:
                        pass
                    break

    def stop(self):
        self.stop_event.set()
        if self.sock:
            try:
                # Goodbye packet (TTL=0)
                bye = build_a_response(self.hostname, self.ip_str, ttl=0)
                self.sock.sendto(bye, (MDNS_GROUP, MDNS_PORT))
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        self.active = False
