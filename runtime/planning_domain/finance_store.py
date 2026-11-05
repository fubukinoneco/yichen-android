"""SQLite transaction port of the current desktop finance store."""

from . import encode, fail
from .finance_projection import FinanceProjection
from .finance_categories import FinanceCategories
from .finance_budget_defaults import FinanceBudgetDefaults


_TABLES = {"record": ("finance_records", "record_id"), "budget": ("finance_budgets", "budget_id")}
_ACTIONS = {"planning.finance." + command: action for command, action in (
    ("settings.update", "settings_update"), ("record.create", "record_create"),
    ("record.update", "record_update"), ("budget.create", "budget_create"),
    ("budget.update", "budget_update"), ("archive", "archive"), ("restore", "restore"),
)}


class FinanceStore(FinanceCategories, FinanceBudgetDefaults, FinanceProjection):
    def _money(self, value):
        return self._domain.call("money", value)["money"]

    def _conversion(self, value):
        return self._money(value) if value is not None else None

    def _effective(self, value):
        parsed = self._domain.call("money", value.get("manual_conversion") or value["money"])
        return parsed["money"]["currency"], int(parsed["scaled"])

    def _amount(self, currency, amount):
        if not -2**127 <= amount < 2**127:
            fail("storage_integrity")
        return self._domain.call("format_amount", {"currency": currency, "scaled": str(amount)})

    def _date(self, now, value, zone="UTC"):
        return self._domain.call("record_date", {"now": now, "date": value, "time_zone": zone})

    def _settings(self, tx):
        row = tx.execute("SELECT data FROM finance_settings WHERE singleton=1").fetchone()
        settings = self._decode(row[0]) if row else {"default_currency": "CNY", "revision": 0, "updated_at_unix_ms": None}
        self._money({"currency": settings["default_currency"], "amount": "1"})
        if type(settings["revision"]) is not int or not 0 <= settings["revision"] <= 2**63-1:
            fail("storage_integrity")
        if row and (settings["revision"] == 0 or type(settings["updated_at_unix_ms"]) is not int or not 0 < settings["updated_at_unix_ms"] <= 2**63-1):
            fail("storage_integrity")
        return settings

    @staticmethod
    def _category(value):
        return value.strip() if value is not None else None

    def _validate_finance_receipt(self, receipt):
        self._domain.call("finance_validate", receipt, kind="receipt")

    def _finance_value(self, kind, row):
        value = self._decode(row[1])
        self._domain.call("finance_validate", value, kind=kind)
        if value[_TABLES[kind][1]] != row[0]:
            fail("storage_integrity")
        if kind == "record" and row[2] != int(value["archived_at_unix_ms"] is not None):
            fail("storage_integrity")
        return value

    def _load_finance(self, tx, kind, entity_id):
        table, key = _TABLES[kind]
        columns = f"{key},data,archived" if kind == "record" else f"{key},data"
        row = tx.execute(f"SELECT {columns} FROM {table} WHERE {key}=?", (entity_id,)).fetchone()
        if row is None:
            fail("not_found")
        return self._finance_value(kind, row)

    def _save_finance(self, tx, kind, value, previous=None):
        table, key = _TABLES[kind]
        self._domain.call("finance_validate", value, kind=kind)
        self._ensure_finance_category(tx, value["category"])
        if previous is not None and self._load_finance(tx, kind, value[key])["revision"] != previous:
            fail("storage_integrity")
        if kind == "record":
            archived = int(value["archived_at_unix_ms"] is not None)
            if previous is None:
                tx.execute("INSERT INTO finance_records(record_id,data,archived) VALUES(?,?,?)", (value[key], encode(value), archived))
            else:
                tx.execute("UPDATE finance_records SET data=?,archived=? WHERE record_id=?", (encode(value), archived, value[key]))
        elif previous is None:
            tx.execute(f"INSERT INTO {table}({key},data) VALUES(?,?)", (value[key], encode(value)))
        else:
            tx.execute(f"UPDATE {table} SET data=? WHERE {key}=?", (encode(value), value[key]))

    @staticmethod
    def _check_revision(value, precondition):
        if value["revision"] != precondition["expected_revision"]:
            fail("revision_conflict", current_revision=value["revision"])

    @staticmethod
    def _active(value):
        if value["archived_at_unix_ms"] is not None:
            fail("item_archived")

    def _touch(self, value, now):
        value["revision"] = self._increment(value["revision"])
        value["updated_at_unix_ms"] = max(now, value["updated_at_unix_ms"])

    def _new_entity(self, kind, now):
        prefix = {"record": "pfr", "budget": "pfb"}[kind]
        return {kind + "_id": self._id(prefix), "archived_at_unix_ms": None,
                "created_at_unix_ms": now, "updated_at_unix_ms": now, "revision": 1}

    def _finance_mutate(self, tx, operation, request, now):
        receipt = {"mutation_id": request["mutation_id"], "action": _ACTIONS[operation],
                   "record": None, "budget": None, "settings": None,
                   "committed_at_unix_ms": now, "change_cursor": 0}
        if operation == "planning.finance.settings.update":
            settings = self._settings(tx)
            if settings["revision"] != request["expected_revision"]:
                fail("revision_conflict", current_revision=settings["revision"])
            self._money({"currency": request["default_currency"], "amount": "1"})
            settings.update(default_currency=request["default_currency"], revision=self._increment(settings["revision"]),
                            updated_at_unix_ms=max(now, settings["updated_at_unix_ms"] or now))
            tx.execute("INSERT INTO finance_settings VALUES(1,?) ON CONFLICT(singleton) DO UPDATE SET data=excluded.data", (encode(settings),))
            receipt["settings"] = settings
        elif operation in ("planning.finance.record.create", "planning.finance.record.update"):
            if operation.endswith("create"):
                record = self._new_entity("record", now)
                money = {"currency": request["currency"] or self._settings(tx)["default_currency"], "amount": request["amount"]}
                date_value = self._date(now, request["date"], request["time_zone"])
                previous = None
            else:
                record = self._load_finance(tx, "record", request["precondition"]["target_id"])
                self._check_revision(record, request["precondition"])
                self._active(record)
                previous = record["revision"]
                money, date_value = request["money"], self._date(now, request["date"])
                self._touch(record, now)
            record.update(money=self._money(money), manual_conversion=self._conversion(request["manual_conversion"]), date=date_value,
                          direction=request["direction"], title=request["title"].strip(), notes=request["notes"], category=self._category(request["category"]))
            self._save_finance(tx, "record", record, previous)
            receipt["record"] = record
        elif operation in ("planning.finance.budget.create", "planning.finance.budget.update"):
            if operation.endswith("create"):
                budget = self._new_entity("budget", now)
                previous = None
            else:
                budget = self._load_finance(tx, "budget", request["precondition"]["target_id"])
                self._check_revision(budget, request["precondition"])
                self._active(budget)
                previous = budget["revision"]
                self._touch(budget, now)
            budget.update(title=request["title"].strip(), period_start_date=self._date(now, request["period_start_date"]),
                          period_end_date=self._date(now, request["period_end_date"]), limit=self._money(request["limit"]), category=self._category(request["category"]))
            self._save_finance(tx, "budget", budget, previous)
            receipt["budget"] = budget
        elif operation in ("planning.finance.archive", "planning.finance.restore"):
            self._finance_archive(tx, request, now, operation.endswith("restore"), receipt)
        else:
            fail("invalid_input", "operation")
        return receipt

    def _finance_archive(self, tx, request, now, restoring, receipt):
        kind = request["kind"]
        value = self._load_finance(tx, kind, request["precondition"]["target_id"])
        self._check_revision(value, request["precondition"])
        if restoring and value["archived_at_unix_ms"] is None:
            fail("item_not_archived")
        if not restoring:
            self._active(value)
        previous = value["revision"]
        self._touch(value, now)
        value["archived_at_unix_ms"] = None if restoring else value["updated_at_unix_ms"]
        self._save_finance(tx, kind, value, previous)
        receipt[kind] = value

    def _finance_values(self, tx, kind):
        table, key = _TABLES[kind]
        columns = f"{key},data,archived" if kind == "record" else f"{key},data"
        return [self._finance_value(kind, row) for row in tx.execute(f"SELECT {columns} FROM {table}")]

    def _finance_read(self, tx, operation, request):
        if operation == "planning.finance.budget.defaults.get":
            return {"defaults": self._budget_defaults(tx, request["currency"]), "change_cursor": self._cursor(tx)}
        if operation == "planning.finance.settings.get":
            return {"settings": self._settings(tx), "change_cursor": self._cursor(tx)}
        if operation == "planning.finance.get":
            kind = request["kind"]
            value = self._load_finance(tx, kind, request["entity_id"])
            if kind == "budget":
                value = self._budget_status(value, self._finance_facts(tx))
            return {"entity": {"kind": kind, "value": value}, "change_cursor": self._cursor(tx)}
        if operation == "planning.finance.statistics":
            return self._statistics(tx, request)
        if operation == "planning.finance.categories":
            return self._finance_categories(tx, request)
        if operation == "planning.finance.projection":
            return self._finance_projection(tx, request)
        kind = {"planning.finance.records.list": "record", "planning.finance.budgets.list": "budget"}.get(operation)
        if kind is None:
            fail("invalid_input", "operation")
        return self._finance_list(tx, request, kind)
