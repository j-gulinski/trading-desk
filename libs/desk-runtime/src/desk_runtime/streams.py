import http.client
import json
import queue
import socket
import threading
import urllib.parse

from desk_runtime import lifecycle
from desk_runtime.serialization import to_json

_OVERFLOW = object()
_CLOSED = object()
HEARTBEAT_SECONDS = 5
CONNECT_TIMEOUT_SECONDS = 3
# Upstream pings every HEARTBEAT_SECONDS; three missed pings count as a lost connection.
READ_TIMEOUT_SECONDS = 3 * HEARTBEAT_SECONDS


def _frame(event_type, data, event_id=None):
    frame = f"event: {event_type}\ndata: {to_json(data)}\n\n"
    return frame if event_id is None else f"id: {event_id}\n{frame}"


class EventHub:
    """Server-sent events fanned out to every connected client of one service."""

    def __init__(self, log, queue_size=500):
        self._log = log
        self._queue_size = queue_size
        self._lock = threading.Lock()
        self._clients = set()
        lifecycle.on_stop(self.close)

    def publish(self, event_type, data, event_id=None):
        frame = _frame(event_type, data, event_id)
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.put_nowait((event_id, frame))
            except queue.Full:
                self._replace_backlog(client, _OVERFLOW)
                self._log.warning("stream_client_overflow_reconnect_required", event_type=event_type)

    def subscribe(self, first_frame=": connected\n\n", backlog=None, after_id=None):
        """Registers a client and returns its frames.

        backlog() yields records (event_id, event_type, payload) after after_id in event_id
        order. It runs after the client is registered, so nothing published meanwhile is
        lost; live frames up to after_id or the last backlog id are skipped.
        """
        client = queue.Queue(maxsize=self._queue_size)
        with self._lock:
            self._clients.add(client)
        self._log.info("stream_client_connected")
        return self._frames(client, first_frame, backlog, after_id)

    def close(self):
        """Ends every open stream so the server can finish its responses."""
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            self._replace_backlog(client, _CLOSED)

    def _frames(self, client, first_frame, backlog, after_id):
        try:
            yield first_frame
            replayed = after_id
            if backlog is not None:
                for record in backlog():
                    if lifecycle.stopping():
                        return
                    yield _frame(record.event_type, record.payload, record.event_id)
                    replayed = record.event_id
            # A client that subscribed after close() never receives the sentinel.
            while not lifecycle.stopping():
                try:
                    item = client.get(timeout=HEARTBEAT_SECONDS)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                if item is _OVERFLOW or item is _CLOSED:
                    break
                event_id, frame = item
                if replayed is not None and event_id is not None and event_id <= replayed:
                    continue
                yield frame
        finally:
            with self._lock:
                self._clients.discard(client)
            self._log.info("stream_client_disconnected")

    @staticmethod
    def _replace_backlog(client, sentinel):
        try:
            while True:
                client.get_nowait()
        except queue.Empty:
            pass
        try:
            client.put_nowait(sentinel)
        except queue.Full:
            pass


def read_events(lines):
    """Yields (event, data) for each data event; stops when the process is stopping."""
    event, data = "message", []
    for raw in lines:
        if lifecycle.stopping():
            return
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            if data:
                yield event, json.loads("\n".join(data))
            event, data = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))


class _OpenStream:
    """The socket of the current upstream response, shut down on stop to end a blocked read."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sock = None
        lifecycle.on_stop(self.interrupt)

    def attach(self, sock):
        with self._lock:
            self._sock = sock
        # A stop between connect and attach would otherwise leave the read blocked.
        if lifecycle.stopping():
            self.interrupt()

    def detach(self):
        with self._lock:
            self._sock = None

    def interrupt(self):
        with self._lock:
            sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _open(url):
    parts = urllib.parse.urlsplit(url)
    connection_class = (
        http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    )
    connection = connection_class(parts.netloc, timeout=CONNECT_TIMEOUT_SECONDS)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    connection.request("GET", path, headers={"Accept": "text/event-stream"})
    return connection


def follow_stream(url, reconcile, handle, on_state, log, ready, retry_seconds=5, *, resume_after=None):
    """Hold one SSE connection open for a background thread, reconnecting until stop.

    Replayable streams supply a cursor before connecting. For live streams,
    reconcile() loads a snapshot after connecting and returns a checkpoint that is
    passed to handle(event_type, data, checkpoint). on_state(connected) runs only when
    the connection state changes, except at stop. ready (a threading.Event) is set while
    the stream is connected and reconciled.
    """
    current = _OpenStream()
    connected = False
    while not lifecycle.stopping():
        log.info("stream_connecting", url=url)
        connection = None
        try:
            target = f"{url}?after={resume_after()}" if resume_after else url
            connection = _open(target)
            # http.client may hand the socket to the response and clear connection.sock.
            sock = connection.sock
            current.attach(sock)
            response = connection.getresponse()
            if response.status != 200:
                raise ConnectionError(f"HTTP {response.status}")
            sock.settimeout(READ_TIMEOUT_SECONDS)
            connected = True
            on_state(True)
            checkpoint = reconcile() if reconcile else None
            ready.set()
            for event_type, data in read_events(response):
                handle(event_type, data, checkpoint)
        except (OSError, http.client.HTTPException) as error:
            if not lifecycle.stopping():
                log.warning("stream_failed", error=str(error) or type(error).__name__)
        except Exception:
            if not lifecycle.stopping():
                log.exception("stream_error")
        finally:
            ready.clear()
            current.detach()
            if connection is not None:
                connection.close()
        if connected and not lifecycle.stopping():
            connected = False
            try:
                on_state(False)
            except Exception:
                log.exception("stream_state_update_failed")
        lifecycle.wait_for_stop(retry_seconds)
