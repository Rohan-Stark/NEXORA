"""Shared output capture for execution engines: a bounded tail and a line assembler."""

import codecs
from collections import deque
from collections.abc import Iterator

MAX_LINE_CHARS = 8192


class TailBuffer:
    """Keeps the most recent output up to a byte limit."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._parts: deque[str] = deque()
        self._size = 0
        self.truncated = False

    def append(self, text: str) -> None:
        size = len(text.encode())
        if self._limit == 0:
            self.truncated = self.truncated or size > 0
            return
        self._parts.append(text)
        self._size += size
        while self._size > self._limit and len(self._parts) > 1:
            self._size -= len(self._parts.popleft().encode())
            self.truncated = True
        if self._size > self._limit:
            only = self._parts.pop().encode()[-self._limit :].decode(errors="ignore")
            self._parts.append(only)
            self._size = len(only.encode())
            self.truncated = True

    @property
    def text(self) -> str:
        return "".join(self._parts)


def split_line(line: str, limit: int = MAX_LINE_CHARS) -> Iterator[str]:
    """Cut an over-long line into pieces of at most `limit` characters (an empty line stays one)."""
    for start in range(0, max(len(line), 1), limit):
        yield line[start : start + limit]


class LineAssembler:
    """Turns byte chunks into complete lines, keeping partial lines and split characters."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._pending = ""

    def feed(self, chunk: bytes, *, final: bool = False) -> list[str]:
        self._pending += self._decoder.decode(chunk, final=final)
        *lines, self._pending = self._pending.split("\n")
        out = [line.rstrip("\r") for line in lines]
        while len(self._pending) > MAX_LINE_CHARS:
            out.append(self._pending[:MAX_LINE_CHARS])
            self._pending = self._pending[MAX_LINE_CHARS:]
        if final and self._pending:
            out.append(self._pending.rstrip("\r"))
            self._pending = ""
        return out
