"""Buffer passive journal reads without changing the canonical journal contract."""
from __future__ import annotations

from io import BufferedReader

from core.yichen_llm_workbench.v2.business_journal import BusinessJournal, JournalError


READ_BUFFER_BYTES = 64 * 1024


class AndroidBusinessJournal(BusinessJournal):
    def _open(self, name, *, create=False):
        stream = super()._open(name, create=create)
        if create:
            return stream
        try:
            # The canonical opener has already pinned and validated this leaf.
            # Only its independent read-only handle may acquire read-ahead.
            if not stream.readable() or stream.writable() or not stream.seekable():
                raise JournalError("passive journal handle must be read-only and seekable")
            return BufferedReader(stream, buffer_size=READ_BUFFER_BYTES)
        except BaseException:
            stream.close()
            raise
