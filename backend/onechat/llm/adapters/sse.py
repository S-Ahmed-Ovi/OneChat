"""Incremental Server-Sent Events parser for provider streams (pure, no I/O)."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class SseEvent:
    event: str
    data: str


class SseParser:
    def __init__(self) -> None:
        self._buf = ""
        self._event = ""
        self._data: list[str] = []

    def feed(self, chunk: str) -> Iterator[SseEvent]:
        self._buf += chunk
        while True:
            idx = self._buf.find("\n")
            if idx < 0:
                return
            line = self._buf[:idx].rstrip("\r")
            self._buf = self._buf[idx + 1:]
            if line == "":
                if self._data:
                    yield SseEvent(self._event or "message", "\n".join(self._data))
                self._event, self._data = "", []
                continue
            if line.startswith(":"):
                continue
            field, _, value = line.partition(":")
            if value.startswith(" "):
                value = value[1:]
            if field == "event":
                self._event = value
            elif field == "data":
                self._data.append(value)

    def flush(self) -> Iterator[SseEvent]:
        yield from self.feed("\n\n")
