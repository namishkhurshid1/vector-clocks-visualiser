"""Run one node per terminal or per laptop, talking over TCP.

Every node listens on its own address and opens one connection to each peer.
No node starts its events until all peers have connected to it and said hello.
Without this barrier a fast node could finish and close before a slow one connects.
A frame is a 4-byte length followed by JSON. JSON is used and not pickle because
unpickling data from the network can run code sent by someone else.
There is no password or encryption: use it on a network you trust.
"""
from __future__ import annotations

import json
import queue
import socket
import struct
import threading
import time
from dataclasses import asdict

from .simulate import Node
from .trace import Event, Trace

CONNECT_TIMEOUT = 120           # seconds to wait for the other laptops to start
MAX_FRAME = 50_000_000


class Peer:
    """Looks like a queue to Node: put() sends the item over a socket."""

    def __init__(self, address):
        self.address, self.sock = address, None

    def connect(self):
        deadline = time.monotonic() + CONNECT_TIMEOUT
        while True:
            try:
                self.sock = socket.create_connection(self.address, timeout=5)
                if self.sock.getsockname() == self.sock.getpeername():
                    self.sock.close()       # TCP quirk: connected to itself, nobody is listening yet
                    raise OSError("not started yet")
                self.sock.settimeout(None)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return
            except OSError as e:
                if time.monotonic() > deadline:
                    raise SystemExit(f"cannot reach {self.address[0]}:{self.address[1]} ({e}). "
                                     "Check the address, the Wi-Fi and the firewall.") from None
                time.sleep(0.3)

    def put(self, item):
        data = json.dumps(item).encode()
        self.sock.sendall(struct.pack("!I", len(data)) + data)


def _read_exactly(conn, size):
    data = b""
    while len(data) < size:
        part = conn.recv(min(65536, size - len(data)))
        if not part:
            return None
        data += part
    return data


def _reader(conn, inbox, hellos):
    with conn:
        while True:
            head = _read_exactly(conn, 4)
            if head is None:
                return
            size = struct.unpack("!I", head)[0]
            body = _read_exactly(conn, size) if size <= MAX_FRAME else None
            if body is None:
                return
            item = json.loads(body)
            if item["type"] == "hello":
                hellos.release()
            else:
                inbox.put(item)


def _listen(server, inbox, hellos):
    while True:
        try:
            conn, _ = server.accept()
        except OSError:                 # the server socket was closed
            return
        threading.Thread(target=_reader, args=(conn, inbox, hellos), daemon=True).start()


def parse_peers(text: str) -> list:
    out = []
    for part in text.split(","):
        host, _, port = part.strip().rpartition(":")
        if not host or not port.isdigit():
            raise ValueError(f"'{part}' is not of the form address:port")
        out.append((host, int(port)))
    return out


def run_node(me: int, addresses: list, runner, args, causal=False, on_event=None) -> Trace | None:
    """Run node `me`. Node 0 collects all logs and returns the trace; the others return None."""
    inbox, hellos = queue.Queue(), threading.Semaphore(0)
    host, port = addresses[me]
    # On one machine listen on that machine only; between laptops listen on every network.
    server = socket.create_server((host if host in ("127.0.0.1", "localhost") else "", port))
    threading.Thread(target=_listen, args=(server, inbox, hellos), daemon=True).start()
    peers = [Peer(a) for a in addresses]
    try:
        for q, peer in enumerate(peers):
            if q != me:
                peer.connect()
                peer.put({"type": "hello"})
        for _ in range(len(peers) - 1):         # the barrier
            if not hellos.acquire(timeout=CONNECT_TIMEOUT):
                raise SystemExit("another node did not connect to this one. Check the addresses and the firewall.")
        node = Node(me, peers, inbox, causal, on_event)
        runner(node, *args)
        if me != 0:
            peers[0].put({"type": "log", "events": [asdict(e) for e in node.log]})
            return None
        events = list(node.log)
        for log in node.mail.wait_for_logs(len(peers) - 1):
            events += [Event(**{**e, "clock": tuple(e["clock"])}) for e in log["events"]]
        return Trace(len(peers), events)
    finally:
        server.close()
        for peer in peers:
            if peer.sock:
                peer.sock.close()
