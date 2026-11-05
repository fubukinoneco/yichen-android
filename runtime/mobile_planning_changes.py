"""Bounded notification metadata, never an alternative planning fact store."""
from __future__ import annotations


class MobilePlanningChanges:
    def __init__(self, scope):
        scope.validate()
        self._scope_key = f"{scope.auth_session_id}:{scope.auth_generation}"
        self._cursor = None
        self._closed = False

    def publish(self, cursor):
        if self._closed:
            return
        if type(cursor) is not int or not 0 <= cursor <= 2 ** 63 - 1:
            raise ValueError("planning.change_cursor_invalid")
        if self._cursor is None or cursor > self._cursor:
            self._cursor = cursor

    def latest(self):
        if self._closed or self._cursor is None:
            return None
        return {"scope_key": self._scope_key, "change_cursor": self._cursor}

    def close(self):
        self._closed = True
        self._cursor = None

