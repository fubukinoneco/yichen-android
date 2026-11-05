"""Android-owned per-currency monthly defaults, separate from legacy budget limits."""

from . import PlanningError, fail


class FinanceBudgetDefaults:
    def _budget_defaults_value(self, value, *, persisted=False):
        if (not isinstance(value, dict)
                or set(value) != {"currency", "monthly_amount", "revision", "updated_at_unix_ms"}
                or type(value["revision"]) is not int
                or (value["updated_at_unix_ms"] is not None and type(value["updated_at_unix_ms"]) is not int)
                or (persisted and value["revision"] == 0)):
            fail("storage_integrity")
        try:
            canonical = self._domain.call("budget_defaults_validate", value)
        except PlanningError:
            fail("storage_integrity")
        if canonical != value:
            fail("storage_integrity")
        return value

    def _budget_defaults(self, tx, currency):
        row = tx.execute("SELECT currency,monthly_amount,revision,updated_at_unix_ms FROM finance_budget_defaults WHERE currency=?", (currency,)).fetchone()
        if row is not None:
            return self._budget_defaults_value(dict(row), persisted=True)
        return self._budget_defaults_value({"currency": currency, "monthly_amount": self._amount(currency, 0),
                                            "revision": 0, "updated_at_unix_ms": None})

    def _all_budget_defaults(self, tx):
        return [self._budget_defaults_value(dict(row), persisted=True)
                for row in tx.execute("SELECT currency,monthly_amount,revision,updated_at_unix_ms FROM finance_budget_defaults ORDER BY currency")]

    def _finance_budget_defaults_save(self, tx, request, now):
        current = self._budget_defaults(tx, request["currency"])
        if current["revision"] != request["expected_revision"]:
            fail("revision_conflict", current_revision=current["revision"])
        defaults = {"currency": request["currency"], "monthly_amount": request["monthly_amount"],
                    "revision": self._increment(current["revision"]),
                    "updated_at_unix_ms": max(now, current["updated_at_unix_ms"] or now)}
        self._budget_defaults_value(defaults, persisted=True)
        tx.execute("""INSERT INTO finance_budget_defaults VALUES(?,?,?,?) ON CONFLICT(currency) DO UPDATE SET
            monthly_amount=excluded.monthly_amount,revision=excluded.revision,updated_at_unix_ms=excluded.updated_at_unix_ms""",
            (defaults["currency"], defaults["monthly_amount"], defaults["revision"], defaults["updated_at_unix_ms"]))
        return {"mutation_id": request["mutation_id"], "action": "budget_defaults_save", "defaults": defaults,
                "change_cursor": 0, "committed_at_unix_ms": defaults["updated_at_unix_ms"]}

    def _validate_budget_defaults_receipt(self, receipt):
        if (set(receipt) != {"mutation_id", "action", "defaults", "change_cursor", "committed_at_unix_ms"}
                or receipt["action"] != "budget_defaults_save"
                or type(receipt["committed_at_unix_ms"]) is not int):
            fail("storage_integrity")
        defaults = self._budget_defaults_value(receipt["defaults"], persisted=True)
        if receipt["committed_at_unix_ms"] != defaults["updated_at_unix_ms"]:
            fail("storage_integrity")
