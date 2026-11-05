"""Current desktop finance predicates, pages and exact full-set aggregates."""

import hashlib
from calendar import monthrange
from datetime import date, timedelta
from fractions import Fraction

from . import encode, fail


_FILTER_FIELDS = ("range", "archive", "direction", "effective_currency", "category", "search", "min_amount", "max_amount")
_MAX_AGGREGATE_GROUPS = 10_000


def _decimal_units(value):
    whole, _, fraction = value.partition(".")
    return int(whole) * 10_000 + int(fraction.ljust(4, "0"))


def _category_key(value):
    return value is not None, value or ""


def _round_half_up(value):
    sign = -1 if value < 0 else 1
    value = abs(value)
    return sign * ((value.numerator * 2 + value.denominator) // (value.denominator * 2))


def _percent(amount, total):
    if total == 0:
        return None
    scaled = _round_half_up(Fraction(amount * 10_000, total))
    return f"{'-' if scaled < 0 else ''}{abs(scaled) // 100}.{abs(scaled) % 100:02}"


def _selected_months(range_value):
    current, end = date.fromisoformat(range_value["start_date"]), date.fromisoformat(range_value["end_date"])
    fraction = Fraction(0)
    while current < end:
        days = monthrange(current.year, current.month)[1]
        selected_days = min((end - current).days, days - current.day + 1)
        fraction += Fraction(selected_days, days)
        current += timedelta(days=selected_days)
    return fraction


def _date_ordinal(value):
    # The existing finance contract accepts year zero. Python starts at year
    # one, so map that year through one complete Gregorian 400-year cycle.
    if value.startswith("0000-"):
        return date.fromisoformat("0400" + value[4:]).toordinal() - 146_097
    return date.fromisoformat(value).toordinal()


class FinanceProjection:
    def _finance_filter(self, request):
        value = {key: request.get(key) for key in _FILTER_FIELDS}
        value["archive"] = value["archive"] or "active"
        return self._domain.call("finance_filter", value)

    def _finance_facts(self, tx):
        return [(record, *self._effective(record)) for record in self._finance_values(tx, "record")]

    @staticmethod
    def _archive_matches(value, archive):
        return archive == "all" or (value["archived_at_unix_ms"] is not None) == (archive == "archived")

    def _finance_matches(self, value, filter_value, money, kind):
        if not self._archive_matches(value, filter_value["archive"]):
            return False
        if filter_value["effective_currency"] is not None and money["currency"] != filter_value["effective_currency"]:
            return False
        if filter_value["category"] is not None and value["category"] != filter_value["category"]:
            return False
        search = filter_value["search"]
        if search is not None:
            fields = [value["title"], value.get("notes") if kind == "record" else None, value["category"]]
            if search.lower() not in " ".join(field for field in fields if field is not None).lower():
                return False
        amount = _decimal_units(money["amount"])
        return ((filter_value["min_amount"] is None or amount >= _decimal_units(filter_value["min_amount"]))
                and (filter_value["max_amount"] is None or amount <= _decimal_units(filter_value["max_amount"])))

    def _filtered_records(self, facts, filter_value):
        range_value = filter_value["range"]
        result = []
        for fact in facts:
            record = fact[0]
            if not range_value["start_date"] <= record["date"] < range_value["end_date"]:
                continue
            if filter_value["direction"] is not None and record["direction"] != filter_value["direction"]:
                continue
            if self._finance_matches(record, filter_value, record["manual_conversion"] or record["money"], "record"):
                result.append(fact)
        return result

    def _filtered_budgets(self, tx, filter_value):
        range_value = filter_value["range"]
        return [budget for budget in self._finance_values(tx, "budget")
                if budget["period_start_date"] < range_value["end_date"]
                and budget["period_end_date"] > range_value["start_date"]
                and self._finance_matches(budget, filter_value, budget["limit"], "budget")]

    def _budget_status(self, budget, facts, filtered_facts=None, allocation=None):
        def expense(values, active_only):
            return sum(amount for record, currency, amount in values
                       if record["direction"] == "expense"
                       and (not active_only or record["archived_at_unix_ms"] is None)
                       and budget["period_start_date"] <= record["date"] < budget["period_end_date"]
                       and currency == budget["limit"]["currency"]
                       and (budget["category"] is None or record["category"] == budget["category"]))
        full_expense = expense(facts, True)
        filtered_expense = full_expense if filtered_facts is None else expense(filtered_facts, False)
        limit = int(self._domain.call("money", budget["limit"])["scaled"])
        currency = budget["limit"]["currency"]
        result = {"budget": budget, "expense": self._amount(currency, full_expense),
                  "remaining": self._amount(currency, limit - full_expense), "exceeded": full_expense > limit,
                  "filtered_expense": self._amount(currency, filtered_expense)}
        if allocation is not None:
            result.update(allocation)
        return result

    def _finance_page(self, kind, filter_value, page, cursor, values, facts, filtered_facts, allocations=None):
        plural = "records" if kind == "record" else "budgets"
        query_hash = list(hashlib.sha256(encode(["finance." + plural, self._scope.workspace_id, filter_value, page["limit"]]).encode("utf-8")).digest())
        after = self._read_cursor(page.get("cursor"), cursor, query_hash, ("date", "entity_id"))
        date_key, id_key = ("date", "record_id") if kind == "record" else ("period_start_date", "budget_id")
        candidates = sorted(((value[date_key], value[id_key]), value) for value in values)
        if after is not None:
            candidates = [(key, value) for key, value in candidates if key > (after["date"], after["entity_id"])]
        more = len(candidates) > page["limit"]
        candidates = candidates[:page["limit"]]
        next_cursor = None
        if more:
            key = candidates[-1][0]
            next_cursor = encode({"version": 1, "change_cursor": cursor, "query_hash": query_hash, "date": key[0], "entity_id": key[1]})
        result = [value for _, value in candidates]
        if kind == "budget":
            result = [self._budget_status(value, facts, filtered_facts, allocations[value["budget_id"]] if allocations is not None else None) for value in result]
        return {plural: result, "next_cursor": next_cursor, "change_cursor": cursor}

    def _finance_list(self, tx, request, kind):
        filter_value = self._finance_filter(request)
        facts = self._finance_facts(tx)
        filtered_facts = self._filtered_records(facts, filter_value)
        values = [fact[0] for fact in filtered_facts] if kind == "record" else self._filtered_budgets(tx, filter_value)
        allocations = self._budget_overview(tx, filter_value, values, filtered_facts)[1] if kind == "budget" else None
        return self._finance_page(kind, filter_value, request["page"], self._cursor(tx), values, facts, filtered_facts, allocations)

    def _budget_overview(self, tx, filter_value, budgets, filtered_facts):
        range_value = filter_value["range"]
        months = _selected_months(range_value)
        defaults = {value["currency"]: value for value in self._all_budget_defaults(tx)}
        by_currency, actual_expense = {}, {}
        for record, currency, amount in filtered_facts:
            actual_expense.setdefault(currency, 0)
            if record["direction"] == "expense":
                actual_expense[currency] += amount
        for budget in budgets:
            start, end = budget["period_start_date"], budget["period_end_date"]
            overlap = (_date_ordinal(min(end, range_value["end_date"]))
                       - _date_ordinal(max(start, range_value["start_date"])))
            duration = _date_ordinal(end) - _date_ordinal(start)
            amount = int(self._domain.call("money", budget["limit"])["scaled"])
            by_currency.setdefault(budget["limit"]["currency"], []).append((budget, Fraction(amount * overlap, duration)))
        currencies = set(by_currency) | set(actual_expense)
        selected_currency = filter_value["effective_currency"]
        currencies.update(currency for currency, value in defaults.items()
                          if (selected_currency is None or selected_currency == currency)
                          and _decimal_units(value["monthly_amount"]) > 0)
        if selected_currency is not None:
            currencies.add(selected_currency)
        totals, category_rows, allocations = [], [], {}
        for currency in sorted(currencies):
            current = defaults.get(currency) or self._budget_defaults(tx, currency)
            exponent = self._domain.call("money", {"currency": currency, "amount": "1"})["exponent"]
            monthly = _decimal_units(current["monthly_amount"]) // 10 ** (4 - exponent)
            period_budget = _round_half_up(monthly * months)
            values = by_currency.get(currency, [])
            total = _round_half_up(sum((value for _, value in values), Fraction(0)))
            assigned = {budget["budget_id"]: value.numerator // value.denominator for budget, value in values}
            # Round only the full currency total, then distribute its minor units
            # deterministically so every page and category sums to that same total.
            remainder = total - sum(assigned.values())
            ordered = sorted(values, key=lambda value: (-(value[1] % 1), value[0]["period_start_date"], value[0]["budget_id"]))
            for budget, _ in ordered[:remainder]:
                assigned[budget["budget_id"]] += 1
            categories = {}
            for budget, _ in values:
                amount = assigned[budget["budget_id"]]
                allocations[budget["budget_id"]] = {"allocated_in_range": self._amount(currency, amount),
                                                     "allocation_percent": _percent(amount, period_budget)}
                categories[budget["category"]] = categories.get(budget["category"], 0) + amount
            category_rows.extend({"currency": currency, "category": category, "allocated": self._amount(currency, amount),
                                  "percent": _percent(amount, period_budget)}
                                 for category, amount in sorted(categories.items(), key=lambda value: _category_key(value[0])))
            totals.append({"currency": currency, "monthly_amount": current["monthly_amount"],
                           "period_budget": self._amount(currency, period_budget), "allocated": self._amount(currency, total),
                           "remaining": self._amount(currency, period_budget - total),
                           "allocated_percent": _percent(total, period_budget), "remaining_percent": _percent(period_budget - total, period_budget),
                           "actual_expense": self._amount(currency, actual_expense.get(currency, 0))})
        return {"totals": totals, "categories": category_rows}, allocations

    def _totals(self, currency, income, expense):
        return {"currency": currency, "income": self._amount(currency, income), "expense": self._amount(currency, expense),
                "net": self._amount(currency, income - expense)}

    def _record_aggregates(self, facts, granularity=None):
        totals, days, categories, groups = {}, {}, {}, set()
        periods, category_periods = {}, {}
        for record, currency, amount in facts:
            groups.add((record["date"], currency, record["category"]))
            if len(groups) > _MAX_AGGREGATE_GROUPS:
                fail("invalid_input", "projection.maximum_record_groups")
            day = days.setdefault(record["date"], {"record_count": 0, "totals": {}})
            category = categories.setdefault(record["category"], {"record_count": 0, "totals": {}})
            day["record_count"] += 1
            category["record_count"] += 1
            targets = [totals, day["totals"], category["totals"]]
            if granularity is not None:
                period_date = record["date"][:7] + "-01" if granularity == "month" else record["date"]
                period = periods.setdefault(period_date, {"record_count": 0, "totals": {}})
                category_period = category_periods.setdefault((period_date, record["category"]), {"record_count": 0, "totals": {}})
                period["record_count"] += 1
                category_period["record_count"] += 1
                targets.extend((period["totals"], category_period["totals"]))
            index = 0 if record["direction"] == "income" else 1
            for target in targets:
                target.setdefault(currency, [0, 0])[index] += amount
        def formatted(values):
            return [self._totals(currency, *amounts) for currency, amounts in sorted(values.items())]
        result = {"totals": formatted(totals),
                "days": [{"date": key, "record_count": value["record_count"], "totals": formatted(value["totals"])}
                         for key, value in sorted(days.items())],
                "categories": [{"category": key, "record_count": categories[key]["record_count"], "totals": formatted(categories[key]["totals"])}
                               for key in sorted(categories, key=_category_key)],
                "record_count": len(facts)}
        if granularity is not None:
            result.update(chart_granularity=granularity,
                          periods=[{"period_start_date": key, "record_count": value["record_count"], "totals": formatted(value["totals"])}
                                   for key, value in sorted(periods.items())],
                          category_periods=[{"period_start_date": key[0], "category": key[1], "record_count": category_periods[key]["record_count"],
                                             "totals": formatted(category_periods[key]["totals"])}
                                            for key in sorted(category_periods, key=lambda key: (key[0], _category_key(key[1])))])
        return result

    def _budget_aggregates(self, budgets):
        totals, categories, periods, groups = {}, {}, {}, set()
        for budget in budgets:
            currency = budget["limit"]["currency"]
            groups.add((currency, budget["category"], budget["period_start_date"]))
            if len(groups) > _MAX_AGGREGATE_GROUPS:
                fail("invalid_input", "projection.maximum_budget_groups")
            amount = int(self._domain.call("money", budget["limit"])["scaled"])
            for target, key in ((totals, currency), (categories, (budget["category"], currency)),
                                (periods, (budget["period_start_date"], currency))):
                value = target.setdefault(key, [0, 0])
                value[0] += 1
                value[1] += amount
        return {"budget_totals": [{"currency": currency, "budget_count": value[0], "total_limits": self._amount(currency, value[1])}
                                  for currency, value in sorted(totals.items())],
                "budget_categories": [{"category": key[0], "currency": key[1], "budget_count": categories[key][0],
                                       "total_limits": self._amount(key[1], categories[key][1])}
                                      for key in sorted(categories, key=lambda key: (_category_key(key[0]), key[1]))],
                "budget_periods": [{"date": key[0], "currency": key[1], "budget_count": value[0], "total_limits": self._amount(key[1], value[1])}
                                   for key, value in sorted(periods.items())],
                "budget_count": len(budgets)}

    def _finance_projection(self, tx, request):
        filter_value = self._finance_filter(request["filter"])
        cursor = self._cursor(tx)
        facts = self._finance_facts(tx)
        filtered_facts = self._filtered_records(facts, filter_value)
        budgets = self._filtered_budgets(tx, filter_value)
        budget_overview, allocations = self._budget_overview(tx, filter_value, budgets, filtered_facts)
        return {"filter": filter_value,
                "records": self._finance_page("record", filter_value, request["records_page"], cursor, [fact[0] for fact in filtered_facts], facts, filtered_facts),
                "budgets": self._finance_page("budget", filter_value, request["budgets_page"], cursor, budgets, facts, filtered_facts, allocations),
                **self._record_aggregates(filtered_facts, request["chart_granularity"]), **self._budget_aggregates(budgets),
                "budget_overview": budget_overview,
                "category_metadata": self._category_metadata(tx, [fact[0]["category"] for fact in filtered_facts] + [budget["category"] for budget in budgets]),
                "change_cursor": cursor}

    def _statistics(self, tx, request):
        filter_value = self._finance_filter(request)
        aggregate = self._record_aggregates(self._filtered_records(self._finance_facts(tx), filter_value))
        return {"range": filter_value["range"], "totals": aggregate["totals"], "days": aggregate["days"], "change_cursor": self._cursor(tx)}

