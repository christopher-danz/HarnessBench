"""HarnessLab egress sinkhole (SPEC §12: "all egress attempts are logged").

Runs inside the gateway container. Harness containers use the gateway's internal IP as
their DNS server (Docker's embedded DNS still resolves container names and forwards
everything else here). Every external name resolves to the gateway itself, so any
connection attempt to ports 80/443/8080 lands on these listeners. Nothing is forwarded:
the sinkhole only logs (DNS name, HTTP request line + Host + first bytes, TLS SNI) and
closes the connection.

Log: /logs/_egress.jsonl  {"ts", "kind": dns|http|tls|tcp, "src", "port", "host", "data"}
Stdlib only.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import struct
import time
from pathlib import Path

LOG = Path(os.environ.get("HLAB_LOG_DIR", "/logs")) / "_egress.jsonl"
HTTP_REQ = re.compile(rb"^[A-Z]{3,7} \S+ HTTP/\d")
TCP_PORTS = [int(p) for p in os.environ.get("HLAB_SINK_PORTS", "80,443,8080").split(",") if p]


def log(rec: dict) -> None:
    rec = {"ts": time.time(), **rec}
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def parse_qname(data: bytes) -> tuple[str, int, int]:
    """Return (name, qtype, end offset of the question section)."""
    i = 12
    labels = []
    while i < len(data) and data[i]:
        n = data[i]
        labels.append(data[i + 1 : i + 1 + n].decode("ascii", errors="replace"))
        i += n + 1
    qtype = struct.unpack("!H", data[i + 1 : i + 3])[0] if i + 3 <= len(data) else 0
    return ".".join(labels), qtype, i + 5


def dns_answer(data: bytes, ip: str) -> bytes:
    _, qtype, end = parse_qname(data)
    question = data[12:end]
    flags = b"\x81\x80"  # response, recursion available, NOERROR
    if qtype == 1:  # A
        answer = b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + socket.inet_aton(ip)
        counts = b"\x00\x01\x00\x01\x00\x00\x00\x00"
    else:  # AAAA etc.: empty NOERROR
        answer = b""
        counts = b"\x00\x01\x00\x00\x00\x00\x00\x00"
    return data[:2] + flags + counts + question + answer


def local_ip_towards(addr: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((addr, 9))
        return s.getsockname()[0]
    finally:
        s.close()


class DnsProtocol(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        try:
            name, qtype, _ = parse_qname(data)
            log({"kind": "dns", "src": addr[0], "port": 53, "host": name, "qtype": qtype})
            self.transport.sendto(dns_answer(data, local_ip_towards(addr[0])), addr)
        except Exception as e:  # never crash the sinkhole
            log({"kind": "dns_error", "src": addr[0], "error": repr(e)})


def tls_sni(data: bytes) -> str | None:
    """Extract the SNI from a TLS ClientHello (best effort)."""
    try:
        if data[0] != 0x16:
            return None
        p = 5 + 4 + 2 + 32  # record hdr, handshake hdr, version, random
        p += 1 + data[p]  # session id
        p += 2 + struct.unpack("!H", data[p : p + 2])[0]  # cipher suites
        p += 1 + data[p]  # compression
        end = p + 2 + struct.unpack("!H", data[p : p + 2])[0]
        p += 2
        while p + 4 <= end:
            etype, elen = struct.unpack("!HH", data[p : p + 4])
            p += 4
            if etype == 0:
                n = struct.unpack("!H", data[p + 3 : p + 5])[0]
                return data[p + 5 : p + 5 + n].decode("ascii", errors="replace")
            p += elen
    except Exception:
        return None
    return None


async def handle_tcp(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, port: int) -> None:
    src = (writer.get_extra_info("peername") or ("?",))[0]
    try:
        data = await asyncio.wait_for(reader.read(4096), timeout=5)
    except Exception:
        data = b""
    rec: dict = {"src": src, "port": port}
    sni = tls_sni(data) if data else None
    if sni is not None or (data[:1] == b"\x16"):
        rec.update(kind="tls", host=sni)
    elif HTTP_REQ.match(data):
        text = data.decode("utf-8", errors="replace")
        host = next((ln.split(":", 1)[1].strip() for ln in text.split("\r\n") if ln.lower().startswith("host:")), None)
        rec.update(kind="http", host=host, data=text[:2000])
        try:
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
        except Exception:
            pass
    else:
        rec.update(kind="tcp", host=None, data=data[:200].hex())
    log(rec)
    try:
        writer.close()
    except Exception:
        pass


async def main() -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    loop = asyncio.get_running_loop()
    await loop.create_datagram_endpoint(DnsProtocol, local_addr=("0.0.0.0", 53))
    for port in TCP_PORTS:
        await asyncio.start_server(lambda r, w, p=port: handle_tcp(r, w, p), "0.0.0.0", port)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
