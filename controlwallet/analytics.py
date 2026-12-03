"""Financial analytics and savings opportunity engine for ControlWallet."""

from __future__ import annotations

import calendar
import sqlite3
from collections import defaultdict
from datetime import date
from typing import Any

from .db import list_budgets, list_goals, list_transactions

MONTH_NAMES_ES = {
    1: "Ene",
    2: "Feb",
    3: "Mar",
    4: "Abr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Ago",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dic",
}


def shift_month(month_str: str, delta: int) -> str:
    """Shift a YYYY-MM string by delta months."""
    year_s, month_s = month_str.split("-")
    year = int(year_s)
    month = int(month_s) + delta
    while month <= 0:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return f"{year:04d}-{month:02d}"


def format_month_label(month_str: str) -> str:
    """Format YYYY-MM into a short Spanish label like 'Dic 26'."""
    year_s, month_s = month_str.split("-")
    return f"{MONTH_NAMES_ES[int(month_s)]} {year_s[-2:]}"


def _month_totals(conn: sqlite3.Connection, month: str) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT
            t.type,
            c.bucket,
            COALESCE(SUM(t.amount), 0.0) AS total,
            COUNT(*) AS cnt
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE substr(t.date, 1, 7) = ?
        GROUP BY t.type, c.bucket
        """,
        (month,),
    ).fetchall()

    income = 0.0
    needs = 0.0
    wants = 0.0
    explicit_savings = 0.0
    tx_count = 0

    for row in rows:
        total = float(row["total"])
        tx_count += int(row["cnt"])
        if row["type"] == "income":
            income += total
        elif row["bucket"] == "needs":
            needs += total
        elif row["bucket"] == "wants":
            wants += total
        elif row["bucket"] == "savings":
            explicit_savings += total

    real_expenses = round(needs + wants, 2)
    income = round(income, 2)
    explicit_savings = round(explicit_savings, 2)
    net_saved = round(income - real_expenses, 2)
    cash_remaining = round(income - real_expenses - explicit_savings, 2)
    savings_rate = round((net_saved / income) * 100, 1) if income > 0 else 0.0

    return {
        "month": month,
        "income": income,
        "expenses": real_expenses,
        "needs": round(needs, 2),
        "wants": round(wants, 2),
        "explicit_savings": explicit_savings,
        "net_saved": net_saved,
        "cash_remaining": cash_remaining,
        "savings_rate": savings_rate,
        "tx_count": tx_count,
    }


def _pct_delta(current: float, previous: float) -> float | None:
    if previous <= 0:
        return None
    return round(((current - previous) / previous) * 100, 1)


def _compute_month_forecast(
    conn: sqlite3.Connection,
    month: str,
    summary: dict[str, Any],
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Project end-of-month expenses/savings separating recurring vs variable spend."""
    today = reference_date or date.today()
    year_s, month_s = month.split("-")
    year = int(year_s)
    month_num = int(month_s)
    days_in_month = calendar.monthrange(year, month_num)[1]

    row = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN t.is_recurring = 1 THEN t.amount ELSE 0 END), 0.0) AS fixed_exp,
            COALESCE(SUM(CASE WHEN t.is_recurring = 0 THEN t.amount ELSE 0 END), 0.0) AS var_exp
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.type = 'expense'
          AND c.bucket != 'savings'
          AND substr(t.date, 1, 7) = ?
        """,
        (month,),
    ).fetchone()
    fixed_exp = round(float(row["fixed_exp"]), 2)
    var_exp = round(float(row["var_exp"]), 2)

    current_ym = today.strftime("%Y-%m")
    is_current = month == current_ym
    if is_current:
        days_elapsed = max(1, today.day)
        days_remaining = max(1, days_in_month - today.day + 1)
        daily_var_avg = round(var_exp / days_elapsed, 2)
        projected_expenses = round(fixed_exp + daily_var_avg * days_in_month, 2)
        projected_savings = round(summary["income"] - projected_expenses, 2)
        target_20 = round(summary["income"] * 0.20, 2)
        room_for_20 = summary["income"] - summary["expenses"] - target_20
        daily_allowance_20 = round(max(0.0, room_for_20) / days_remaining, 2)
        daily_allowance_breakeven = round(
            max(0.0, summary["income"] - summary["expenses"]) / days_remaining, 2
        )
    else:
        days_elapsed = days_in_month if month < current_ym else 0
        days_remaining = 0
        daily_var_avg = round(var_exp / days_in_month, 2)
        projected_expenses = summary["expenses"]
        projected_savings = summary["net_saved"]
        daily_allowance_20 = 0.0
        daily_allowance_breakeven = 0.0

    return {
        "is_current_month": is_current,
        "days_in_month": days_in_month,
        "days_elapsed": days_elapsed,
        "days_remaining": days_remaining,
        "fixed_expenses": fixed_exp,
        "variable_expenses": var_exp,
        "daily_variable_avg": daily_var_avg,
        "projected_expenses": projected_expenses,
        "projected_savings": projected_savings,
        "daily_allowance_20pct": daily_allowance_20,
        "daily_allowance_breakeven": daily_allowance_breakeven,
    }


def get_dashboard_data(
    conn: sqlite3.Connection,
    month: str,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Build complete dashboard payload for a given YYYY-MM month."""
    current = _month_totals(conn, month)
    prev_month = shift_month(month, -1)
    previous = _month_totals(conn, prev_month)

    current["income_delta_pct"] = _pct_delta(current["income"], previous["income"])
    current["expenses_delta_pct"] = _pct_delta(current["expenses"], previous["expenses"])
    current["prev_month"] = prev_month

    # 6-month trend ending at `month`
    trend: list[dict[str, Any]] = []
    for offset in range(-5, 1):
        m = shift_month(month, offset)
        totals = _month_totals(conn, m)
        trend.append(
            {
                "month": m,
                "label": format_month_label(m),
                "income": totals["income"],
                "expenses": totals["expenses"],
                "savings": max(0.0, totals["net_saved"]),
            }
        )

    # Category breakdown for real consumption expenses
    cat_rows = conn.execute(
        """
        SELECT
            c.id AS category_id,
            c.name,
            c.color,
            c.icon,
            c.bucket,
            ROUND(SUM(t.amount), 2) AS total,
            COUNT(*) AS count
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.type = 'expense'
          AND c.bucket != 'savings'
          AND substr(t.date, 1, 7) = ?
        GROUP BY c.id
        ORDER BY total DESC
        """,
        (month,),
    ).fetchall()

    total_exp = current["expenses"]
    categories_breakdown: list[dict[str, Any]] = []
    for r in cat_rows:
        item = dict(r)
        val = float(item["total"])
        item["percentage"] = round((val / total_exp) * 100, 1) if total_exp > 0 else 0.0
        categories_breakdown.append(item)

    recent_transactions = list_transactions(conn, month=month)[:6]
    budgets = list_budgets(conn, month=month)
    goals = list_goals(conn)

    total_transactions_ever = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    forecast = _compute_month_forecast(conn, month, current, reference_date=reference_date)

    return {
        "month": month,
        "summary": current,
        "forecast": forecast,
        "trend": trend,
        "category_breakdown": categories_breakdown,
        "recent_transactions": recent_transactions,
        "budgets": budgets,
        "goals": goals,
        "has_any_data": total_transactions_ever > 0,
    }


def get_savings_insights(
    conn: sqlite3.Connection,
    month: str,
    small_expense_threshold: float = 15.0,
) -> dict[str, Any]:
    """Analyze spending habits and surface concrete savings opportunities."""
    totals = _month_totals(conn, month)
    income = totals["income"]
    needs = totals["needs"]
    wants = totals["wants"]
    effective_savings = max(0.0, totals["net_saved"])

    # 1. 50/30/20 rule breakdown
    base = income if income > 0 else (needs + wants)
    rule_50_30_20 = {
        "base_amount": round(base, 2),
        "has_income": income > 0,
        "needs": {
            "amount": needs,
            "percentage": round((needs / base) * 100, 1) if base > 0 else 0.0,
            "target_pct": 50.0,
            "ideal_amount": round(income * 0.50, 2),
        },
        "wants": {
            "amount": wants,
            "percentage": round((wants / base) * 100, 1) if base > 0 else 0.0,
            "target_pct": 30.0,
            "ideal_amount": round(income * 0.30, 2),
        },
        "savings": {
            "amount": round(effective_savings, 2),
            "percentage": round((effective_savings / income) * 100, 1) if income > 0 else 0.0,
            "target_pct": 20.0,
            "ideal_amount": round(income * 0.20, 2),
        },
    }

    # 2. Gastos hormiga (small non-recurring discretionary purchases <= threshold)
    small_rows = conn.execute(
        """
        SELECT
            t.id, t.description, t.amount, t.date,
            c.name AS category_name, c.icon AS category_icon, c.color AS category_color
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.type = 'expense'
          AND t.is_recurring = 0
          AND t.amount <= ?
          AND c.bucket IN ('wants', 'needs')
          AND c.name NOT IN ('Vivienda y Hogar', 'Suministros y Facturas', 'Salud y Farmacia')
          AND substr(t.date, 1, 7) = ?
        ORDER BY t.date DESC, t.amount DESC
        """,
        (small_expense_threshold, month),
    ).fetchall()

    small_items = [dict(r) for r in small_rows]
    small_total = round(sum(float(r["amount"]) for r in small_items), 2)
    small_count = len(small_items)
    small_avg = round(small_total / small_count, 2) if small_count > 0 else 0.0

    # Group small expenses by normalized description prefix or category
    by_desc: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "total": 0.0})
    for item in small_items:
        key = item["description"].strip()
        by_desc[key]["count"] += 1
        by_desc[key]["total"] = round(by_desc[key]["total"] + float(item["amount"]), 2)

    gastos_hormiga = {
        "threshold": small_expense_threshold,
        "total": small_total,
        "count": small_count,
        "average": small_avg,
        "annual_projection": round(small_total * 12, 2),
        "potential_monthly_save_30pct": round(small_total * 0.30, 2),
        "items": small_items[:12],
    }

    # 3. Recurring expenses & subscriptions
    rec_rows = conn.execute(
        """
        SELECT
            t.id, t.description, t.amount, t.date, t.payment_method,
            c.name AS category_name, c.icon AS category_icon, c.bucket
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.type = 'expense'
          AND t.is_recurring = 1
          AND c.bucket != 'savings'
          AND substr(t.date, 1, 7) = ?
        ORDER BY t.amount DESC
        """,
        (month,),
    ).fetchall()

    recurring_items = [dict(r) for r in rec_rows]
    recurring_total = round(sum(float(r["amount"]) for r in recurring_items), 2)
    subscriptions_only = [
        r for r in recurring_items if r["category_name"] in ("Suscripciones", "Ocio y Entretenimiento")
    ]
    subscriptions_total = round(sum(float(r["amount"]) for r in subscriptions_only), 2)

    recurring_summary = {
        "total_monthly": recurring_total,
        "total_annual": round(recurring_total * 12, 2),
        "subscriptions_monthly": subscriptions_total,
        "subscriptions_annual": round(subscriptions_total * 12, 2),
        "income_share_pct": round((recurring_total / income) * 100, 1) if income > 0 else 0.0,
        "items": recurring_items,
    }

    # 4. Adjustable categories for interactive What-If simulator
    sim_rows = conn.execute(
        """
        SELECT
            c.id AS category_id,
            c.name,
            c.icon,
            c.color,
            c.bucket,
            ROUND(SUM(t.amount), 2) AS monthly_spent
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.type = 'expense'
          AND c.bucket != 'savings'
          AND c.name != 'Vivienda y Hogar'
          AND substr(t.date, 1, 7) = ?
        GROUP BY c.id
        ORDER BY monthly_spent DESC
        LIMIT 6
        """,
        (month,),
    ).fetchall()

    simulator_categories = []
    for r in sim_rows:
        item = dict(r)
        item["suggested_cut_pct"] = 20 if item["bucket"] == "wants" else 10
        simulator_categories.append(item)

    # 5. Actionable savings opportunities sorted by annual impact
    opportunities: list[dict[str, Any]] = []

    if small_count >= 3 and small_total >= 15:
        save_m = round(small_total * 0.35, 2)
        opportunities.append(
            {
                "id": "hormiga",
                "tag": "Gastos hormiga",
                "priority": "alta" if small_total >= 50 else "media",
                "title": f"Reduce un 35% tus {small_count} compras pequeñas",
                "description": (
                    f"Llevas {small_total:.2f} € en gastos de hasta {small_expense_threshold:.0f} € "
                    f"(media de {small_avg:.2f} €). Llevar café o snacks de casa puede recortarlo fácilmente."
                ),
                "monthly_savings": save_m,
                "annual_savings": round(save_m * 12, 2),
            }
        )

    if subscriptions_total >= 20:
        save_m = round(subscriptions_total * 0.25, 2)
        opportunities.append(
            {
                "id": "subscriptions",
                "tag": "Suscripciones",
                "priority": "media",
                "title": "Audita tus suscripciones activas",
                "description": (
                    f"Pagas {subscriptions_total:.2f} €/mes ({subscriptions_total * 12:.2f} €/año) en suscripciones y ocio recurrente. "
                    "Cancelar o compartir solo una o dos plataformas reduce este gasto fijo al instante."
                ),
                "monthly_savings": save_m,
                "annual_savings": round(save_m * 12, 2),
            }
        )

    if income > 0 and wants > income * 0.30:
        excess = round(wants - income * 0.30, 2)
        opportunities.append(
            {
                "id": "rule_30",
                "tag": "Regla 50/30/20",
                "priority": "alta",
                "title": "Ajusta tus caprichos al 30% recomendado",
                "description": (
                    f"Tus gastos discrecionales son el {(wants / income) * 100:.1f}% de tus ingresos "
                    f"({wants:.2f} € frente a {income * 0.30:.2f} € recomendados)."
                ),
                "monthly_savings": excess,
                "annual_savings": round(excess * 12, 2),
            }
        )

    # Check exceeded or high budgets
    for b in list_budgets(conn, month):
        if b["spent"] > b["monthly_limit"]:
            over = round(b["spent"] - b["monthly_limit"], 2)
            opportunities.append(
                {
                    "id": f"budget_{b['category_id']}",
                    "tag": "Presupuesto superado",
                    "priority": "alta",
                    "title": f"Vuelve al límite en {b['category_name']}",
                    "description": (
                        f"Has gastado {b['spent']:.2f} € frente a tu presupuesto de {b['monthly_limit']:.2f} €."
                    ),
                    "monthly_savings": over,
                    "annual_savings": round(over * 12, 2),
                }
            )

    # Check top discretionary category compared to previous month
    prev_month = shift_month(month, -1)
    top_wants = conn.execute(
        """
        SELECT c.id, c.name, ROUND(SUM(t.amount), 2) AS total
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.type = 'expense' AND c.bucket = 'wants' AND substr(t.date, 1, 7) = ?
        GROUP BY c.id
        ORDER BY total DESC
        LIMIT 1
        """,
        (month,),
    ).fetchone()
    if top_wants and float(top_wants["total"]) >= 40:
        prev_val_row = conn.execute(
            """
            SELECT COALESCE(SUM(t.amount), 0.0) AS total
            FROM transactions t
            WHERE t.type = 'expense' AND t.category_id = ? AND substr(t.date, 1, 7) = ?
            """,
            (top_wants["id"], prev_month),
        ).fetchone()
        prev_val = float(prev_val_row["total"]) if prev_val_row else 0.0
        cur_val = float(top_wants["total"])
        if prev_val > 0 and cur_val > prev_val * 1.15:
            diff = round(cur_val - prev_val, 2)
            opportunities.append(
                {
                    "id": f"spike_{top_wants['id']}",
                    "tag": "Subida mensual",
                    "priority": "media",
                    "title": f"Repunte en {top_wants['name']}",
                    "description": (
                        f"Este mes llevas {cur_val:.2f} €, un {((cur_val - prev_val) / prev_val) * 100:.0f}% más "
                        f"que el mes pasado ({prev_val:.2f} €)."
                    ),
                    "monthly_savings": diff,
                    "annual_savings": round(diff * 12, 2),
                }
            )

    opportunities.sort(key=lambda x: x["annual_savings"], reverse=True)
    potential_total_monthly = round(sum(o["monthly_savings"] for o in opportunities[:3]), 2)

    return {
        "month": month,
        "summary": totals,
        "rule_50_30_20": rule_50_30_20,
        "gastos_hormiga": gastos_hormiga,
        "recurring": recurring_summary,
        "simulator_categories": simulator_categories,
        "opportunities": opportunities,
        "potential_monthly_savings": potential_total_monthly,
        "potential_annual_savings": round(potential_total_monthly * 12, 2),
    }
