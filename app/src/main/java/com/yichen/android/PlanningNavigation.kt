package com.yichen.android

import org.json.JSONObject
import java.time.LocalDate

/** Read navigation only; occurrence data comes from the authenticated projection, not the caller. */
internal object PlanningNavigation {
    fun resolve(request: JSONObject, snapshot: JSONObject?): JSONObject {
        val keys = request.keys().asSequence().toSet()
        fun identifier(value: Any?): String {
            require(value is String && Regex("[A-Za-z0-9_.:-]{1,128}").matches(value))
            return value
        }
        return when {
            keys == setOf("view") || keys == setOf("view", "financeSection") -> {
                val view = request.getString("view")
                require(view in setOf("calendar", "tasks", "plans", "finance", "archive", "settings"))
                JSONObject().put("view", if (view == "settings") "calendar" else view).apply {
                    if (request.has("financeSection")) {
                        val section = request.getString("financeSection")
                        require(view == "finance" && section in setOf("records", "budgets", "overview", "purchases"))
                        put("financeSection", if (section == "purchases" || section == "overview") "records" else section)
                    }
                }
            }
            keys == setOf("itemId", "view") -> {
                val view = request.getString("view")
                require(view in setOf("tasks", "plans"))
                JSONObject().put("itemId", identifier(request.opt("itemId"))).put("view", view)
            }
            keys == setOf("date") -> {
                val date = request.getString("date")
                require(LocalDate.parse(date).toString() == date)
                JSONObject().put("date", date)
            }
            keys == setOf("seriesId", "occurrenceId") -> {
                val series = identifier(request.opt("seriesId"))
                val occurrence = identifier(request.opt("occurrenceId"))
                val rows = snapshot?.getJSONObject("recurrences")?.getJSONArray("occurrences")
                    ?: throw IllegalArgumentException()
                val value = (0 until rows.length()).map { rows.getJSONObject(it) }.firstOrNull {
                    it.getString("series_id") == series && it.getString("occurrence_id") == occurrence
                } ?: throw IllegalArgumentException()
                JSONObject().put("occurrence", JSONObject(value.toString()))
            }
            keys == setOf("budgetId") -> JSONObject().put("finance", JSONObject()
                .put("kind", "budget").put("entityId", identifier(request.opt("budgetId"))))
            keys == setOf("purchaseId") -> {
                identifier(request.opt("purchaseId"))
                JSONObject().put("view", "finance").put("financeSection", "records")
            }
            else -> throw IllegalArgumentException()
        }
    }

    fun normalizeLegacyTarget(target: JSONObject): JSONObject {
        if (target.optString("view") == "settings") return JSONObject().put("view", "calendar")
        if ((target.optString("view") == "finance" && target.optString("financeSection") in setOf("purchases", "overview")) ||
            target.optJSONObject("finance")?.optString("kind") == "purchase") {
            return JSONObject().put("view", "finance").put("financeSection", "records")
        }
        return JSONObject(target.toString())
    }

    fun analysisText(request: JSONObject): String {
        require(request.keys().asSequence().toSet() == setOf("text"))
        val value = request.opt("text")
        require(value is String && value.isNotBlank() && value.length <= 28_000)
        return value
    }
}
