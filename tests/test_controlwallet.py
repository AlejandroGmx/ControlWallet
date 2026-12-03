"""Automated tests for ControlWallet database, analytics, and HTTP handler."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any

from controlwallet.analytics import get_dashboard_data, get_savings_insights
from controlwallet.db import (
    contribute_to_goal,
    create_goal,
    create_transaction,
    delete_transaction,
    get_connection,
    init_db,
    list_budgets,
    list_categories,
    list_transactions,
    seed_demo_data,
    update_transaction,
    upsert_budget,
)
from controlwallet.server import STATIC_DIR, ControlWalletHandler


class ControlWalletUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test.db"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_transactions_crud_and_budgets(self) -> None:
        month = "2026-12"
        with get_connection(self.db_path) as conn:
            cats = {c["name"]: c["id"] for c in list_categories(conn)}
            tx = create_transaction(
                conn,
                {
                    "type": "expense",
                    "amount": 42.5,
                    "category_id": cats["Supermercado"],
                    "description": "Compra semanal",
                    "date": "2026-12-02",
                    "is_recurring": False,
                },
            )
            self.assertEqual(tx["amount"], 42.5)
            self.assertEqual(len(list_transactions(conn, month=month)), 1)

            updated = update_transaction(
                conn,
                tx["id"],
                {
                    "type": "expense",
                    "amount": 90.0,
                    "category_id": cats["Supermercado"],
                    "description": "Compra grande",
                    "date": "2026-12-02",
                    "is_recurring": False,
                },
            )
            self.assertIsNotNone(updated)
            self.assertEqual(updated["amount"], 90.0)

            upsert_budget(conn, cats["Supermercado"], 100.0)
            budgets = list_budgets(conn, month)
            self.assertEqual(budgets[0]["spent"], 90.0)
            self.assertEqual(budgets[0]["status"], "warning")

            self.assertTrue(delete_transaction(conn, tx["id"]))
            self.assertEqual(len(list_transactions(conn, month=month)), 0)

    def test_savings_insights_and_demo_data(self) -> None:
        ref = date(2026, 12, 3)
        month = "2026-12"
        with get_connection(self.db_path) as conn:
            seed_demo_data(conn, reference_date=ref)
            dash = get_dashboard_data(conn, month)
            self.assertTrue(dash["has_any_data"])
            self.assertGreater(dash["summary"]["income"], 2000)
            self.assertGreater(dash["summary"]["expenses"], 1000)
            self.assertEqual(len(dash["trend"]), 6)

            insights = get_savings_insights(conn, month, small_expense_threshold=15.0)
            self.assertGreater(insights["gastos_hormiga"]["count"], 0)
            self.assertGreater(insights["recurring"]["total_monthly"], 0)
            self.assertGreater(len(insights["opportunities"]), 0)
            self.assertGreater(insights["potential_annual_savings"], 0)

    def test_goals_creation_and_contribution(self) -> None:
        with get_connection(self.db_path) as conn:
            goal = create_goal(
                conn,
                {"name": "Fondo", "target_amount": 1000.0, "current_amount": 200.0},
            )
            self.assertEqual(goal["percentage"], 20.0)
            updated = contribute_to_goal(conn, goal["id"], 300.0)
            self.assertIsNotNone(updated)
            self.assertEqual(updated["current_amount"], 500.0)
            self.assertEqual(updated["percentage"], 50.0)


class _DummyHandler(ControlWalletHandler):
    """In-memory test harness for ControlWalletHandler without opening a TCP socket."""

    def __init__(self, db_path: Path, method: str, path: str, body: dict[str, Any] | None = None) -> None:
        self.db_path = db_path
        self.static_dir = STATIC_DIR
        self.command = method
        self.path = path
        self.request_version = "HTTP/1.1"
        self.client_address = ("127.0.0.1", 0)
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        self.rfile = io.BytesIO(raw_body)
        self.wfile = io.BytesIO()
        self.headers = {"Content-Length": str(len(raw_body))}
        self.status_code = 0
        self.response_headers: dict[str, str] = {}

    def send_response(self, code: int, message: str | None = None) -> None:
        self.status_code = int(code)

    def send_header(self, keyword: str, value: str) -> None:
        self.response_headers[keyword] = value

    def end_headers(self) -> None:
        pass


class ControlWalletHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "api.db"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _call(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> tuple[int, bytes, dict[str, str]]:
        handler = _DummyHandler(self.db_path, method, path, body)
        getattr(handler, f"do_{method}")()
        return handler.status_code, handler.wfile.getvalue(), handler.response_headers

    def _call_json(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        status, raw, _ = self._call(method, path, body)
        return status, json.loads(raw.decode("utf-8"))

    def test_static_and_full_api_flow(self) -> None:
        # Static index served
        status, raw_html, headers = self._call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn(b"ControlWallet", raw_html)

        # Health & sync endpoints
        status, health = self._call_json("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")

        status, sync0 = self._call_json("GET", "/api/sync")
        self.assertEqual(status, 200)
        v0 = sync0["version"]

        # Load demo data & inspect dashboard + savings
        status, _ = self._call_json("POST", "/api/demo-data", {})
        self.assertEqual(status, 200)

        status, sync1 = self._call_json("GET", "/api/sync")
        self.assertEqual(status, 200)
        self.assertGreater(sync1["version"], v0)

        month = date.today().strftime("%Y-%m")
        status, dash = self._call_json("GET", f"/api/dashboard?month={month}")
        self.assertEqual(status, 200)
        self.assertTrue(dash["has_any_data"])

        status, insights = self._call_json("GET", f"/api/savings-insights?month={month}&threshold=15")
        self.assertEqual(status, 200)
        self.assertGreater(len(insights["opportunities"]), 0)

        # CSV export & import roundtrip
        status, csv_bytes, _ = self._call("GET", f"/api/export.csv?month={month}")
        self.assertEqual(status, 200)
        csv_text = csv_bytes.decode("utf-8")
        self.assertIn("Nómina mensual", csv_text)

        status, imp = self._call_json("POST", "/api/import.csv", {"csv": csv_text})
        self.assertEqual(status, 200)
        self.assertGreater(imp["imported"], 0)
        self.assertEqual(imp["error_count"], 0)

        # Create, update, delete transaction + validation error
        status, cats_res = self._call_json("GET", "/api/categories?type=expense")
        self.assertEqual(status, 200)
        cat_id = cats_res["categories"][0]["id"]

        status, created = self._call_json(
            "POST",
            "/api/transactions",
            {
                "type": "expense",
                "amount": 19.95,
                "category_id": cat_id,
                "description": "Prueba API",
                "date": f"{month}-03",
                "is_recurring": False,
            },
        )
        self.assertEqual(status, 201)
        tx_id = created["transaction"]["id"]

        status, updated = self._call_json(
            "PUT",
            f"/api/transactions/{tx_id}",
            {
                "type": "expense",
                "amount": 25.00,
                "category_id": cat_id,
                "description": "Prueba API editada",
                "date": f"{month}-03",
                "is_recurring": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["transaction"]["amount"], 25.0)

        status, deleted = self._call_json("DELETE", f"/api/transactions/{tx_id}")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])

        status, err = self._call_json(
            "POST",
            "/api/transactions",
            {
                "type": "expense",
                "amount": -5,
                "category_id": cat_id,
                "description": "Bad",
                "date": f"{month}-01",
            },
        )
        self.assertEqual(status, 400)
        self.assertIn("error", err)

    def test_forecast_clone_recurring_categories_csv_auto_and_backup(self) -> None:
        # 1. Seed a recurring transaction in 2026-11 and clone it to 2026-12
        status, cats_res = self._call_json("GET", "/api/categories?type=expense")
        self.assertEqual(status, 200)
        cat_id = cats_res["categories"][0]["id"]

        status, _ = self._call_json(
            "POST",
            "/api/transactions",
            {
                "type": "expense",
                "amount": 500.0,
                "category_id": cat_id,
                "description": "Alquiler mensual",
                "date": "2026-11-05",
                "is_recurring": True,
            },
        )
        self.assertEqual(status, 201)

        status, cloned = self._call_json(
            "POST", "/api/recurring/clone", {"month": "2026-12"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(cloned["cloned"], 1)

        # Second clone skips duplicate
        status, cloned_again = self._call_json(
            "POST", "/api/recurring/clone", {"month": "2026-12"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(cloned_again["cloned"], 0)
        self.assertEqual(cloned_again["skipped"], 1)

        # 2. Forecast data present in dashboard
        status, dash = self._call_json("GET", "/api/dashboard?month=2026-12")
        self.assertEqual(status, 200)
        self.assertIn("forecast", dash)
        self.assertEqual(dash["forecast"]["fixed_expenses"], 500.0)

        # 3. Bank-style CSV with DD/MM/YYYY and auto-categorization
        bank_csv = (
            "fecha;concepto;importe\n"
            "03/12/2026;Compra Mercadona;-45,60\n"
            "03/12/2026;Suscripcion Netflix;-13,99\n"
            "01/12/2026;Nomina empresa;1.500,00\n"
        )
        status, imp = self._call_json("POST", "/api/import.csv", {"csv": bank_csv})
        self.assertEqual(status, 200)
        self.assertEqual(imp["imported"], 3)
        self.assertEqual(imp["auto_categorized"], 3)
        self.assertEqual(imp["error_count"], 0)

        # 4. Custom category create & delete
        status, created_cat = self._call_json(
            "POST",
            "/api/categories",
            {"name": "Mascotas", "type": "expense", "bucket": "needs", "icon": "🐶", "color": "#f59e0b"},
        )
        self.assertEqual(status, 201)
        new_cat_id = created_cat["category"]["id"]

        status, del_cat = self._call_json("DELETE", f"/api/categories/{new_cat_id}")
        self.assertEqual(status, 200)
        self.assertTrue(del_cat["deleted"])

        # 5. Binary SQLite backup download
        status, raw_db, headers = self._call("GET", "/api/backup.db")
        self.assertEqual(status, 200)
        self.assertTrue(raw_db.startswith(b"SQLite format 3"))
        self.assertIn("controlwallet-backup-", headers.get("Content-Disposition", ""))

        # 6. Smart product & category parser + client rules
        status, rules_res = self._call_json("GET", "/api/classifier-rules")
        self.assertEqual(status, 200)
        self.assertGreater(len(rules_res["rules"]), 5)

        status, p1 = self._call_json("POST", "/api/parse-entry", {"text": "Café Starbucks 3,80"})
        self.assertEqual(status, 200)
        self.assertEqual(p1["amount"], 3.8)
        self.assertEqual(p1["product"], "Café Starbucks")
        self.assertEqual(p1["category_name"], "Restaurantes y Cafés")
        self.assertEqual(p1["type"], "expense")

        status, p2 = self._call_json("POST", "/api/parse-entry", {"text": "100 montaditos 18,50"})
        self.assertEqual(status, 200)
        self.assertEqual(p2["amount"], 18.5)
        self.assertEqual(p2["product"], "100 montaditos")
        self.assertEqual(p2["category_name"], "Restaurantes y Cafés")

        status, p3 = self._call_json("POST", "/api/parse-entry", {"text": "Netflix 13,99"})
        self.assertEqual(status, 200)
        self.assertEqual(p3["category_name"], "Suscripciones")
        self.assertTrue(p3["is_recurring"])

        status, p4 = self._call_json("POST", "/api/parse-entry", {"text": "Ingreso nómina 1500"})
        self.assertEqual(status, 200)
        self.assertEqual(p4["type"], "income")
        self.assertEqual(p4["amount"], 1500.0)
        self.assertEqual(p4["category_name"], "Nómina / Salario")


if __name__ == "__main__":
    unittest.main()
