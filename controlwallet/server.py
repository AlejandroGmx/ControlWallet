"""Local HTTP server and REST API for ControlWallet."""

from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .analytics import get_dashboard_data, get_savings_insights
from .classifier import classify_text, export_rules_for_client, parse_quick_entry
from .db import (
    clear_all_user_data,
    clone_recurring_from_previous_month,
    contribute_to_goal,
    create_category,
    create_db_backup_bytes,
    create_goal,
    create_transaction,
    delete_budget,
    delete_category,
    delete_goal,
    delete_transaction,
    get_connection,
    get_sync_version,
    init_db,
    list_budgets,
    list_categories,
    list_goals,
    list_transactions,
    seed_demo_data,
    update_transaction,
    upsert_budget,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _current_month() -> str:
    return date.today().strftime("%Y-%m")


def _export_transactions_csv(transactions: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "fecha",
            "tipo",
            "categoria",
            "descripcion",
            "importe",
            "recurrente",
            "metodo_pago",
            "notas",
        ]
    )
    for tx in transactions:
        writer.writerow(
            [
                tx["date"],
                "ingreso" if tx["type"] == "income" else "gasto",
                tx["category_name"],
                tx["description"],
                f"{float(tx['amount']):.2f}",
                "si" if tx["is_recurring"] else "no",
                tx["payment_method"],
                tx["notes"],
            ]
        )
    return "\ufeff" + buf.getvalue()


def _normalize_csv_date(raw: str) -> str:
    val = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
        return val
    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", val)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return date(year, month, day).isoformat()
    raise ValueError("La fecha debe tener formato YYYY-MM-DD o DD/MM/YYYY.")


def _parse_csv_amount(raw: str) -> float:
    cleaned = raw.replace("€", "").replace("EUR", "").replace(" ", "").strip()
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    return float(cleaned)


def _import_transactions_csv(conn: Any, csv_text: str) -> dict[str, Any]:
    cleaned = csv_text.lstrip("\ufeff").strip()
    if not cleaned:
        raise ValueError("El archivo CSV está vacío.")

    sample = cleaned[:2048]
    delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(cleaned), delimiter=delimiter)
    if not reader.fieldnames:
        raise ValueError("No se encontraron cabeceras en el CSV.")

    categories = list_categories(conn)
    cat_by_key = {(c["name"].strip().lower(), c["type"]): c["id"] for c in categories}
    fallback_income = cat_by_key.get(("otros ingresos", "income"))
    fallback_expense = cat_by_key.get(("otros gastos", "expense"))

    def pick(row: dict[str, str], keys: tuple[str, ...], default: str = "") -> str:
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        for key in keys:
            if key in norm and norm[key] != "":
                return norm[key]
        return default

    imported = 0
    auto_categorized = 0
    errors: list[str] = []

    for idx, raw_row in enumerate(reader, start=2):
        try:
            raw_date = _normalize_csv_date(pick(raw_row, ("fecha", "date", "f. valor", "fecha operación")))
            raw_type = pick(raw_row, ("tipo", "type")).lower()
            raw_amount = pick(raw_row, ("importe", "amount", "cantidad", "monto"))
            raw_desc = pick(raw_row, ("descripcion", "descripción", "description", "concepto", "movimiento"))
            raw_cat = pick(raw_row, ("categoria", "categoría", "category"))
            raw_rec = pick(raw_row, ("recurrente", "is_recurring", "fijo")).lower()
            raw_method = pick(raw_row, ("metodo_pago", "metodo", "payment_method"), "Tarjeta")
            raw_notes = pick(raw_row, ("notas", "notes"))

            amount_val = _parse_csv_amount(raw_amount)
            if raw_type in ("ingreso", "income", "in", "abono"):
                tx_type = "income"
            elif raw_type in ("gasto", "expense", "out", "cargo"):
                tx_type = "expense"
            else:
                tx_type = "income" if amount_val > 0 and raw_type == "" else "expense"
                if amount_val < 0:
                    tx_type = "expense"
                    amount_val = abs(amount_val)

            cat_id = cat_by_key.get((raw_cat.lower(), tx_type))
            if cat_id is None:
                classified = classify_text(raw_desc, categories, forced_type=tx_type)
                cat_id = classified["category_id"]
                if classified["confidence"] == "high":
                    auto_categorized += 1
            if cat_id is None:
                raise ValueError("No hay categoría disponible.")

            is_rec = raw_rec in ("1", "si", "sí", "true", "yes")
            create_transaction(
                conn,
                {
                    "type": tx_type,
                    "amount": abs(amount_val),
                    "category_id": cat_id,
                    "description": raw_desc or raw_cat or "Movimiento importado",
                    "date": raw_date,
                    "is_recurring": is_rec,
                    "payment_method": raw_method,
                    "notes": raw_notes,
                },
            )
            imported += 1
        except Exception as exc:
            errors.append(f"Fila {idx}: {exc}")

    return {
        "imported": imported,
        "auto_categorized": auto_categorized,
        "errors": errors[:10],
        "error_count": len(errors),
    }


class ControlWalletHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving the SPA and JSON API."""

    db_path: Path | None = None
    static_dir: Path = STATIC_DIR

    def log_message(self, format: str, *args: Any) -> None:
        # Quiet concise console output during normal use
        pass

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Cuerpo JSON inválido.") from exc
        if not isinstance(data, dict):
            raise ValueError("Se esperaba un objeto JSON.")
        return data

    def _serve_static(self, rel_path: str) -> None:
        clean = unquote(rel_path.lstrip("/")) or "index.html"
        target = (self.static_dir / clean).resolve()
        static_root = self.static_dir.resolve()
        if not str(target).startswith(str(static_root)) or not target.is_file():
            target = static_root / "index.html"
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Archivo no encontrado")
            return

        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        month = (qs.get("month") or [_current_month()])[0]

        try:
            with get_connection(self.db_path) as conn:
                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"status": "ok"})
                    return

                if path == "/api/sync":
                    self._send_json(HTTPStatus.OK, {"version": get_sync_version(conn)})
                    return

                if path == "/api/dashboard":
                    self._send_json(HTTPStatus.OK, get_dashboard_data(conn, month))
                    return

                if path == "/api/savings-insights":
                    threshold_raw = (qs.get("threshold") or ["15"])[0]
                    threshold = max(1.0, float(threshold_raw))
                    self._send_json(
                        HTTPStatus.OK,
                        get_savings_insights(conn, month, small_expense_threshold=threshold),
                    )
                    return

                if path == "/api/categories":
                    ctype = (qs.get("type") or [None])[0]
                    self._send_json(
                        HTTPStatus.OK, {"categories": list_categories(conn, ctype)}
                    )
                    return

                if path == "/api/classifier-rules":
                    self._send_json(HTTPStatus.OK, {"rules": export_rules_for_client()})
                    return

                if path == "/api/transactions":
                    tx_month = (qs.get("month") or [None])[0]
                    tx_type = (qs.get("type") or [None])[0]
                    cat_raw = (qs.get("category_id") or [None])[0]
                    cat_id = int(cat_raw) if cat_raw else None
                    search = (qs.get("search") or [None])[0]
                    rec_only = (qs.get("recurring") or ["false"])[0].lower() in ("1", "true", "si")
                    items = list_transactions(
                        conn,
                        month=tx_month,
                        tx_type=tx_type,
                        category_id=cat_id,
                        search=search,
                        recurring_only=rec_only,
                    )
                    self._send_json(HTTPStatus.OK, {"transactions": items})
                    return

                if path == "/api/budgets":
                    self._send_json(HTTPStatus.OK, {"budgets": list_budgets(conn, month)})
                    return

                if path == "/api/goals":
                    self._send_json(HTTPStatus.OK, {"goals": list_goals(conn)})
                    return

                if path == "/api/export.csv":
                    tx_month = (qs.get("month") or [None])[0]
                    items = list_transactions(conn, month=tx_month)
                    csv_bytes = _export_transactions_csv(items).encode("utf-8")
                    filename = f"controlwallet-{tx_month or 'todo'}.csv"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header(
                        "Content-Disposition", f'attachment; filename="{filename}"'
                    )
                    self.send_header("Content-Length", str(len(csv_bytes)))
                    self.end_headers()
                    self.wfile.write(csv_bytes)
                    return

                if path == "/api/backup.db":
                    backup_bytes = create_db_backup_bytes(self.db_path)
                    filename = f"controlwallet-backup-{date.today().isoformat()}.db"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header(
                        "Content-Disposition", f'attachment; filename="{filename}"'
                    )
                    self.send_header("Content-Length", str(len(backup_bytes)))
                    self.end_headers()
                    self.wfile.write(backup_bytes)
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta API no encontrada.")
        except ValueError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"Error interno: {exc}")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            with get_connection(self.db_path) as conn:
                if path == "/api/transactions":
                    payload = self._read_json_body()
                    tx = create_transaction(conn, payload)
                    self._send_json(HTTPStatus.CREATED, {"transaction": tx})
                    return

                if path == "/api/categories":
                    payload = self._read_json_body()
                    cat = create_category(
                        conn,
                        name=str(payload.get("name", "")),
                        ctype=str(payload.get("type", "")),
                        bucket=str(payload.get("bucket", "")),
                        color=str(payload.get("color") or "#64748b"),
                        icon=str(payload.get("icon") or "🏷️"),
                    )
                    self._send_json(HTTPStatus.CREATED, {"category": cat})
                    return

                if path == "/api/budgets":
                    payload = self._read_json_body()
                    budget = upsert_budget(
                        conn,
                        category_id=int(payload["category_id"]),
                        monthly_limit=float(payload["monthly_limit"]),
                    )
                    self._send_json(HTTPStatus.OK, {"budget": budget})
                    return

                if path == "/api/goals":
                    payload = self._read_json_body()
                    goal = create_goal(conn, payload)
                    self._send_json(HTTPStatus.CREATED, {"goal": goal})
                    return

                m_contrib = re.fullmatch(r"/api/goals/(\d+)/contribute", path)
                if m_contrib:
                    goal_id = int(m_contrib.group(1))
                    payload = self._read_json_body()
                    goal = contribute_to_goal(conn, goal_id, float(payload.get("amount", 0)))
                    if not goal:
                        self._send_error_json(HTTPStatus.NOT_FOUND, "Meta no encontrada.")
                        return
                    self._send_json(HTTPStatus.OK, {"goal": goal})
                    return

                if path == "/api/import.csv":
                    payload = self._read_json_body()
                    result = _import_transactions_csv(conn, str(payload.get("csv", "")))
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/recurring/clone":
                    payload = self._read_json_body()
                    target_month = str(payload.get("month") or _current_month()).strip()
                    result = clone_recurring_from_previous_month(conn, target_month)
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/parse-entry":
                    payload = self._read_json_body()
                    categories = list_categories(conn)
                    parsed_entry = parse_quick_entry(str(payload.get("text", "")), categories)
                    self._send_json(HTTPStatus.OK, parsed_entry)
                    return

                if path == "/api/demo-data":
                    seed_demo_data(conn)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/reset-data":
                    clear_all_user_data(conn)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta API no encontrada.")
        except (ValueError, KeyError, TypeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"Error interno: {exc}")

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        m_tx = re.fullmatch(r"/api/transactions/(\d+)", path)
        if not m_tx:
            self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta API no encontrada.")
            return

        try:
            tx_id = int(m_tx.group(1))
            payload = self._read_json_body()
            with get_connection(self.db_path) as conn:
                updated = update_transaction(conn, tx_id, payload)
                if not updated:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "Movimiento no encontrado.")
                    return
                self._send_json(HTTPStatus.OK, {"transaction": updated})
        except ValueError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"Error interno: {exc}")

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            with get_connection(self.db_path) as conn:
                if m_tx := re.fullmatch(r"/api/transactions/(\d+)", path):
                    ok = delete_transaction(conn, int(m_tx.group(1)))
                    if not ok:
                        self._send_error_json(HTTPStatus.NOT_FOUND, "Movimiento no encontrado.")
                        return
                    self._send_json(HTTPStatus.OK, {"deleted": True})
                    return

                if m_budget := re.fullmatch(r"/api/budgets/(\d+)", path):
                    ok = delete_budget(conn, int(m_budget.group(1)))
                    if not ok:
                        self._send_error_json(HTTPStatus.NOT_FOUND, "Presupuesto no encontrado.")
                        return
                    self._send_json(HTTPStatus.OK, {"deleted": True})
                    return

                if m_goal := re.fullmatch(r"/api/goals/(\d+)", path):
                    ok = delete_goal(conn, int(m_goal.group(1)))
                    if not ok:
                        self._send_error_json(HTTPStatus.NOT_FOUND, "Meta no encontrada.")
                        return
                    self._send_json(HTTPStatus.OK, {"deleted": True})
                    return

                if m_cat := re.fullmatch(r"/api/categories/(\d+)", path):
                    ok = delete_category(conn, int(m_cat.group(1)))
                    if not ok:
                        self._send_error_json(HTTPStatus.NOT_FOUND, "Categoría no encontrada.")
                        return
                    self._send_json(HTTPStatus.OK, {"deleted": True})
                    return

                self._send_error_json(HTTPStatus.NOT_FOUND, "Ruta API no encontrada.")
        except ValueError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"Error interno: {exc}")


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: Path | None = None,
) -> ThreadingHTTPServer:
    """Initialize database and instantiate a configured HTTP server."""
    init_db(db_path)

    class ConfiguredHandler(ControlWalletHandler):
        pass

    ConfiguredHandler.db_path = db_path
    ConfiguredHandler.static_dir = STATIC_DIR
    server = ThreadingHTTPServer((host, port), ConfiguredHandler)
    server.daemon_threads = True
    return server
