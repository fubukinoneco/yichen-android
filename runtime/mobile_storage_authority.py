"""Live identity guard with the identity-before-SQLite lock order.

The captured scope is established by the formal governance bootstrap. This
port does not perform a nested governance SQL query inside a store transaction.
It is an identity binding, not a replacement for tool-effect authorization.
"""
from contextlib import contextmanager

from xingshi_contracts import XingshiAccessDenied


class MobileStorageAuthority:
    def __init__(self, identity, scope):
        scope.validate()
        self.identity = identity
        self.scope = scope

    def authorize(self, scope, *, action):
        if scope != self.scope:
            raise XingshiAccessDenied("mobile.storage.scope_mismatch")
        self.identity.authorize(scope, action=action)

    @contextmanager
    def authenticated_operation(self):
        with self.identity.authenticated_operation():
            self.authorize(self.scope, action="mobile.storage.transaction")
            yield
