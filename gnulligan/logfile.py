"""Split Arena's Player.log into entries and follow it as it grows.

An entry starts at a line beginning with ``[UnityCrossThreadLogger]`` or
``[Client GRE]`` and runs until the next such line. Its JSON payload is either on
the header line itself (``==> EventJoin {...}``) or on the following lines
(``<== EventJoin(id)`` responses, GRE messages), sometimes followed by unrelated
Unity output.
"""

import json
import os
import re
import time

# "DETAILED LOGS: ENABLED" sits near the top of the file, before any header.
HEADER_PREFIXES = ("[UnityCrossThreadLogger]", "[Client GRE]", "DETAILED LOGS:")
# Arena's per-session copies (UTC_Log - <date>.log) put "[<ms>] " before each header.
ARCHIVE_PREFIX = re.compile(r"\[\d+\] (?=\[UnityCrossThreadLogger\]|\[Client GRE\]|DETAILED LOGS:)")
_decoder = json.JSONDecoder(strict=False)


class Entry:
    __slots__ = ("header", "lines")

    def __init__(self, header):
        self.header = header
        self.lines = []

    @property
    def text(self):
        return self.header + "\n" + "".join(self.lines)

    def json(self):
        """The first JSON object in the entry, or None."""
        text = self.text
        start = text.find("{")
        if start < 0:
            return None
        try:
            obj, _ = _decoder.raw_decode(text, start)
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None


class EntrySplitter:
    def __init__(self):
        self.current = None

    def feed(self, line):
        """Feed one full line; returns the entry it completed, if any."""
        prefix = ARCHIVE_PREFIX.match(line)
        if prefix:
            line = line[prefix.end():]
        if line.startswith(HEADER_PREFIXES):
            done = self.current
            self.current = Entry(line.rstrip("\n"))
            return done
        if self.current is not None:
            self.current.lines.append(line)
        return None

    def flush(self):
        done, self.current = self.current, None
        return done


def read_entries(path):
    """All entries of a finished log file."""
    splitter = EntrySplitter()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            entry = splitter.feed(line)
            if entry is not None:
                yield entry
    entry = splitter.flush()
    if entry is not None:
        yield entry


class Follower:
    """Reads entries from a log that is still being written.

    Arena moves Player.log to Player-prev.log on start and begins a new file, so a
    changed inode or a file shorter than our offset means start again from 0
    (after reading whatever the old file gained since the last poll).
    """

    def __init__(self, path, prev_path=None, offset=0):
        self.path = path
        self.prev_path = prev_path
        self.offset = offset
        self.inode = None
        self.partial = b""
        self.splitter = EntrySplitter()
        self.last_data = time.monotonic()

    def _finish_rotated(self):
        """Read what was written to the old file after our last poll, if it was
        renamed to prev_path rather than truncated."""
        entries = []
        try:
            if self.prev_path and os.stat(self.prev_path).st_ino == self.inode:
                with open(self.prev_path, "rb") as f:
                    f.seek(self.offset)
                    data = self.partial + f.read()
                for line in data.split(b"\n"):
                    entry = self.splitter.feed(line.decode("utf-8", errors="replace") + "\n")
                    if entry is not None:
                        entries.append(entry)
        except FileNotFoundError:
            pass
        entry = self.splitter.flush()
        if entry is not None:
            entries.append(entry)
        return entries

    def _reset(self):
        self.offset = 0
        self.partial = b""
        self.splitter = EntrySplitter()

    def poll(self, idle_flush=0.5):
        """Entries completed since the last poll.

        The last entry of a burst has no following header to close it, so after
        ``idle_flush`` seconds without new data it is emitted if its JSON parses.
        Returns (entries, restarted); restarted says the file was replaced and the
        entries are the old file's last ones.
        """
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            return [], False
        entries = []
        if self.inode is not None and (st.st_ino != self.inode or st.st_size < self.offset):
            # Return the old file's last entries on their own; the new file is
            # read from the next poll on.
            entries = self._finish_rotated()
            self._reset()
            self.inode = st.st_ino
            return entries, True
        self.inode = st.st_ino
        if st.st_size > self.offset:
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read(st.st_size - self.offset)
            self.offset += len(data)
            self.last_data = time.monotonic()
            # Split on bytes so a UTF-8 character cut by the read stays whole.
            lines = (self.partial + data).split(b"\n")
            self.partial = lines.pop()
            for line in lines:
                entry = self.splitter.feed(line.decode("utf-8", errors="replace") + "\n")
                if entry is not None:
                    entries.append(entry)
        elif (
            self.splitter.current is not None
            and time.monotonic() - self.last_data > idle_flush
            and (self.splitter.current.lines or "{" in self.splitter.current.header)
            and self.splitter.current.json() is not None
        ):
            entries.append(self.splitter.flush())
        return entries, False
