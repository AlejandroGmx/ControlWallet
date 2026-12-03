"""SQLite persistence layer for ControlWallet."""

from __future__ import annotations

import calendar
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "controlwallet.db"

DEFAULT_CATEGORIES: list[tuple[str, str, str, str, str]] = [
    # (name, type, bucket, color, icon)
    ("Nómina / Salario", "income", "income", "#10b981", "💼"),
    ("Freelance / Extras", "income", "income", "#06b6d4", "💻"),
    ("Inversiones / Intereses", "income", "income", "#3b82f6", "📈"),
    ("Otros ingresos", "income", "income", "#8b5cf6", "🎁"),
    ("Vivienda y Hogar", "expense", "needs", "#6366f1", "🏠"),
    ("Supermercado", "expense", "needs", "#10b981", "🛒"),
    ("Suministros y Facturas", "expense", "needs", "#f59e0b", "💡"),
    ("Transporte", "expense", "needs", "#0ea5e9", "🚇"),
    ("Salud y Farmacia", "expense", "needs", "#ef4444", "🩺"),
    ("Restaurantes y Cafés", "expense", "wants", "#f97316", "☕"),
    ("Ocio y Entretenimiento", "expense", "wants", "#ec4899", "🎬"),
    ("Compras y Ropa", "expense", "wants", "#a855f7", "🛍️"),
    ("Suscripciones", "expense", "wants", "#14b8a6", "📱"),
    ("Viajes", "expense", "wants", "#0284c7", "✈️"),
    ("Ahorro / Inversión", "expense", "savings", "#22c55e", "🏦"),
    ("Otros gastos", "expense", "wants", "#64748b", "📦"),
]


def get_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the SQLite database path."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get("CONTROLWALLET_DB")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


@contextmanager
def get_connection(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection with foreign keys and Row factory enabled."""
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> None:
    """Create database tables if missing and seed default categories."""
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                type TEXT NOT NULL CHECK(type IN ('income', 'expense')),
                bucket TEXT NOT NULL CHECK(bucket IN ('needs', 'wants', 'savings', 'income')),
                color TEXT NOT NULL DEFAULT '#64748b',
                icon TEXT NOT NULL DEFAULT '📦',
                UNIQUE(name, type)
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL CHECK(type IN ('income', 'expense')),
                amount REAL NOT NULL CHECK(amount > 0),
                category_id INTEGER NOT NULL REFERENCES categories(id),
                description TEXT NOT NULL,
                date TEXT NOT NULL,
                is_recurring INTEGER NOT NULL DEFAULT 0 CHECK(is_recurring IN (0, 1)),
                payment_method TEXT NOT NULL DEFAULT 'Tarjeta',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);
            CREATE INDEX IF NOT EXISTS idx_transactions_type ON transactions(type);

            CREATE TABLE IF NOT EXISTS budgets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_id INTEGER NOT NULL UNIQUE REFERENCES categories(id) ON DELETE CASCADE,
                monthly_limit REAL NOT NULL CHECK(monthly_limit > 0)
            );

            CREATE TABLE IF NOT EXISTS savings_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                target_amount REAL NOT NULL CHECK(target_amount > 0),
                current_amount REAL NOT NULL DEFAULT 0 CHECK(current_amount >= 0),
                deadline TEXT NOT NULL DEFAULT '',
                color TEXT NOT NULL DEFAULT '#10b981',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS sync_state (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                version INTEGER NOT NULL DEFAULT 1
            );

            INSERT OR IGNORE INTO sync_state (id, version) VALUES (1, 1);

            CREATE TRIGGER IF NOT EXISTS trg_sync_tx_ins AFTER INSERT ON transactions
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_tx_upd AFTER UPDATE ON transactions
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_tx_del AFTER DELETE ON transactions
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;

            CREATE TRIGGER IF NOT EXISTS trg_sync_bud_ins AFTER INSERT ON budgets
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_bud_upd AFTER UPDATE ON budgets
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_bud_del AFTER DELETE ON budgets
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;

            CREATE TRIGGER IF NOT EXISTS trg_sync_goal_ins AFTER INSERT ON savings_goals
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_goal_upd AFTER UPDATE ON savings_goals
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_goal_del AFTER DELETE ON savings_goals
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;

            CREATE TRIGGER IF NOT EXISTS trg_sync_cat_ins AFTER INSERT ON categories
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_cat_upd AFTER UPDATE ON categories
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            CREATE TRIGGER IF NOT EXISTS trg_sync_cat_del AFTER DELETE ON categories
            BEGIN UPDATE sync_state SET version = version + 1 WHERE id = 1; END;
            """
        )

        for name, ctype, bucket, color, icon in DEFAULT_CATEGORIES:
            conn.execute(
                """
                INSERT OR IGNORE INTO categories (name, type, bucket, color, icon)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, ctype, bucket, color, icon),
            )


def get_sync_version(conn: sqlite3.Connection) -> int:
    """Return the current database change counter for live UI synchronization."""
    row = conn.execute("SELECT version FROM sync_state WHERE id = 1").fetchone()
    return int(row["version"]) if row else 1


def list_categories(
    conn: sqlite3.Connection, ctype: str | None = None
) -> list[dict[str, Any]]:
    """Return all categories or filter by 'income' / 'expense'."""
    if ctype in ("income", "expense"):
        rows = conn.execute(
            "SELECT * FROM categories WHERE type = ? ORDER BY id", (ctype,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM categories ORDER BY type DESC, id").fetchall()
    return [dict(r) for r in rows]


def create_category(
    conn: sqlite3.Connection,
    name: str,
    ctype: str,
    bucket: str,
    color: str = "#64748b",
    icon: str = "🏷️",
) -> dict[str, Any]:
    """Create a custom category and return it."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("El nombre de la categoría es obligatorio.")
    if ctype not in ("income", "expense"):
        raise ValueError("El tipo de categoría debe ser 'income' o 'expense'.")
    valid_buckets = ("income",) if ctype == "income" else ("needs", "wants", "savings")
    if bucket not in valid_buckets:
        raise ValueError("Clasificación 50/30/20 no válida para este tipo.")
    try:
        cur = conn.execute(
            """
            INSERT INTO categories (name, type, bucket, color, icon)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean_name, ctype, bucket, color, icon),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("Ya existe una categoría con ese nombre.") from exc
    row = conn.execute(
        "SELECT * FROM categories WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return dict(row)


def delete_category(conn: sqlite3.Connection, category_id: int) -> bool:
    """Delete a category only if it has no linked transactions or budgets."""
    tx_cnt = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE category_id = ?", (category_id,)
    ).fetchone()[0]
    if tx_cnt > 0:
        raise ValueError("No se puede eliminar: hay movimientos usando esta categoría.")
    bud_cnt = conn.execute(
        "SELECT COUNT(*) FROM budgets WHERE category_id = ?", (category_id,)
    ).fetchone()[0]
    if bud_cnt > 0:
        raise ValueError("No se puede eliminar: hay un presupuesto usando esta categoría.")
    cur = conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    return cur.rowcount > 0


def list_transactions(
    conn: sqlite3.Connection,
    month: str | None = None,
    tx_type: str | None = None,
    category_id: int | None = None,
    search: str | None = None,
    recurring_only: bool = False,
) -> list[dict[str, Any]]:
    """List transactions joined with category details using optional filters."""
    clauses: list[str] = []
    params: list[Any] = []

    if month:
        clauses.append("substr(t.date, 1, 7) = ?")
        params.append(month)
    if tx_type in ("income", "expense"):
        clauses.append("t.type = ?")
        params.append(tx_type)
    if category_id is not None:
        clauses.append("t.category_id = ?")
        params.append(category_id)
    if search:
        clauses.append("(LOWER(t.description) LIKE ? OR LOWER(t.notes) LIKE ? OR LOWER(c.name) LIKE ?)")
        pattern = f"%{search.strip().lower()}%"
        params.extend([pattern, pattern, pattern])
    if recurring_only:
        clauses.append("t.is_recurring = 1")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT
            t.*,
            c.name AS category_name,
            c.bucket AS category_bucket,
            c.color AS category_color,
            c.icon AS category_icon
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        {where_sql}
        ORDER BY t.date DESC, t.id DESC
    """
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def _validate_transaction_payload(
    conn: sqlite3.Connection, payload: dict[str, Any]
) -> tuple[str, float, int, str, str, int, str, str]:
    tx_type = str(payload.get("type", "")).strip()
    if tx_type not in ("income", "expense"):
        raise ValueError("El tipo debe ser 'income' o 'expense'.")

    try:
        amount = round(float(payload.get("amount", 0)), 2)
    except (TypeError, ValueError) as exc:
        raise ValueError("El importe debe ser un número válido.") from exc
    if amount <= 0:
        raise ValueError("El importe debe ser mayor que 0.")

    try:
        category_id = int(payload.get("category_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Debes seleccionar una categoría válida.") from exc

    cat = conn.execute(
        "SELECT id, type FROM categories WHERE id = ?", (category_id,)
    ).fetchone()
    if not cat:
        raise ValueError("La categoría seleccionada no existe.")
    if cat["type"] != tx_type:
        raise ValueError("La categoría no coincide con el tipo de movimiento.")

    description = str(payload.get("description", "")).strip()
    if not description:
        raise ValueError("La descripción es obligatoria.")

    tx_date = str(payload.get("date", "")).strip()
    try:
        date.fromisoformat(tx_date)
    except ValueError as exc:
        raise ValueError("La fecha debe tener formato YYYY-MM-DD.") from exc

    is_recurring = 1 if bool(payload.get("is_recurring", False)) else 0
    payment_method = str(payload.get("payment_method") or "Tarjeta").strip() or "Tarjeta"
    notes = str(payload.get("notes") or "").strip()
    return tx_type, amount, category_id, description, tx_date, is_recurring, payment_method, notes


def create_transaction(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    """Insert a new transaction and return it with category metadata."""
    fields = _validate_transaction_payload(conn, payload)
    cur = conn.execute(
        """
        INSERT INTO transactions (
            type, amount, category_id, description, date,
            is_recurring, payment_method, notes
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        fields,
    )
    row = conn.execute(
        """
        SELECT
            t.*,
            c.name AS category_name,
            c.bucket AS category_bucket,
            c.color AS category_color,
            c.icon AS category_icon
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return dict(row)


def update_transaction(
    conn: sqlite3.Connection, tx_id: int, payload: dict[str, Any]
) -> dict[str, Any] | None:
    """Update an existing transaction; returns None if not found."""
    existing = conn.execute("SELECT id FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if not existing:
        return None
    fields = _validate_transaction_payload(conn, payload)
    conn.execute(
        """
        UPDATE transactions
        SET type = ?, amount = ?, category_id = ?, description = ?, date = ?,
            is_recurring = ?, payment_method = ?, notes = ?
        WHERE id = ?
        """,
        (*fields, tx_id),
    )
    row = conn.execute(
        """
        SELECT
            t.*,
            c.name AS category_name,
            c.bucket AS category_bucket,
            c.color AS category_color,
            c.icon AS category_icon
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.id = ?
        """,
        (tx_id,),
    ).fetchone()
    return dict(row)


def delete_transaction(conn: sqlite3.Connection, tx_id: int) -> bool:
    """Delete a transaction by id."""
    cur = conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
    return cur.rowcount > 0


def list_budgets(conn: sqlite3.Connection, month: str) -> list[dict[str, Any]]:
    """List budgets paired with actual monthly spending per category."""
    rows = conn.execute(
        """
        SELECT
            b.id,
            b.category_id,
            b.monthly_limit,
            c.name AS category_name,
            c.color AS category_color,
            c.icon AS category_icon,
            c.bucket AS category_bucket,
            COALESCE((
                SELECT SUM(t.amount)
                FROM transactions t
                WHERE t.category_id = b.category_id
                  AND t.type = 'expense'
                  AND substr(t.date, 1, 7) = ?
            ), 0.0) AS spent
        FROM budgets b
        JOIN categories c ON c.id = b.category_id
        ORDER BY (spent / b.monthly_limit) DESC, c.name ASC
        """,
        (month,),
    ).fetchall()
    result: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        spent = round(float(item["spent"]), 2)
        limit = round(float(item["monthly_limit"]), 2)
        pct = round((spent / limit) * 100, 1) if limit > 0 else 0.0
        item["spent"] = spent
        item["monthly_limit"] = limit
        item["remaining"] = round(limit - spent, 2)
        item["percentage"] = pct
        item["status"] = "exceeded" if pct > 100 else ("warning" if pct >= 80 else "ok")
        result.append(item)
    return result


def upsert_budget(
    conn: sqlite3.Connection, category_id: int, monthly_limit: float
) -> dict[str, Any]:
    """Create or update a monthly budget for an expense category."""
    cat = conn.execute(
        "SELECT id, type FROM categories WHERE id = ?", (category_id,)
    ).fetchone()
    if not cat or cat["type"] != "expense":
        raise ValueError("Solo se pueden crear presupuestos para categorías de gasto.")
    limit = round(float(monthly_limit), 2)
    if limit <= 0:
        raise ValueError("El límite mensual debe ser mayor que 0.")
    conn.execute(
        """
        INSERT INTO budgets (category_id, monthly_limit)
        VALUES (?, ?)
        ON CONFLICT(category_id) DO UPDATE SET monthly_limit = excluded.monthly_limit
        """,
        (category_id, limit),
    )
    row = conn.execute(
        """
        SELECT b.*, c.name AS category_name, c.color AS category_color, c.icon AS category_icon
        FROM budgets b JOIN categories c ON c.id = b.category_id
        WHERE b.category_id = ?
        """,
        (category_id,),
    ).fetchone()
    return dict(row)


def delete_budget(conn: sqlite3.Connection, budget_id: int) -> bool:
    """Delete a budget by id."""
    cur = conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))
    return cur.rowcount > 0


def list_goals(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List all savings goals with calculated progress percentage."""
    rows = conn.execute(
        "SELECT * FROM savings_goals ORDER BY created_at DESC, id DESC"
    ).fetchall()
    goals: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        target = round(float(item["target_amount"]), 2)
        current = round(float(item["current_amount"]), 2)
        pct = min(100.0, round((current / target) * 100, 1)) if target > 0 else 0.0
        item["target_amount"] = target
        item["current_amount"] = current
        item["remaining"] = round(max(0.0, target - current), 2)
        item["percentage"] = pct
        goals.append(item)
    return goals


def create_goal(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    """Create a savings goal."""
    name = str(payload.get("name", "")).strip()
    if not name:
        raise ValueError("El nombre de la meta es obligatorio.")
    target = round(float(payload.get("target_amount", 0)), 2)
    if target <= 0:
        raise ValueError("El objetivo debe ser mayor que 0.")
    current = round(float(payload.get("current_amount", 0) or 0), 2)
    if current < 0:
        raise ValueError("El importe inicial no puede ser negativo.")
    deadline = str(payload.get("deadline") or "").strip()
    if deadline:
        date.fromisoformat(deadline)
    color = str(payload.get("color") or "#10b981").strip()
    cur = conn.execute(
        """
        INSERT INTO savings_goals (name, target_amount, current_amount, deadline, color)
        VALUES (?, ?, ?, ?, ?)
        """,
        (name, target, current, deadline, color),
    )
    row = conn.execute(
        "SELECT * FROM savings_goals WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    item = dict(row)
    item["percentage"] = min(100.0, round((current / target) * 100, 1))
    item["remaining"] = round(max(0.0, target - current), 2)
    return item


def contribute_to_goal(
    conn: sqlite3.Connection, goal_id: int, amount: float
) -> dict[str, Any] | None:
    """Add (or subtract) an amount to a savings goal."""
    row = conn.execute("SELECT * FROM savings_goals WHERE id = ?", (goal_id,)).fetchone()
    if not row:
        return None
    delta = round(float(amount), 2)
    if delta == 0:
        raise ValueError("La aportación no puede ser 0.")
    new_amount = round(max(0.0, float(row["current_amount"]) + delta), 2)
    conn.execute(
        "UPDATE savings_goals SET current_amount = ? WHERE id = ?",
        (new_amount, goal_id),
    )
    updated = conn.execute(
        "SELECT * FROM savings_goals WHERE id = ?", (goal_id,)
    ).fetchone()
    item = dict(updated)
    target = float(item["target_amount"])
    item["percentage"] = min(100.0, round((new_amount / target) * 100, 1)) if target > 0 else 0.0
    item["remaining"] = round(max(0.0, target - new_amount), 2)
    return item


def delete_goal(conn: sqlite3.Connection, goal_id: int) -> bool:
    """Delete a savings goal."""
    cur = conn.execute("DELETE FROM savings_goals WHERE id = ?", (goal_id,))
    return cur.rowcount > 0


def clear_all_user_data(conn: sqlite3.Connection) -> None:
    """Delete all transactions, budgets, and savings goals (keeps categories)."""
    conn.execute("DELETE FROM transactions")
    conn.execute("DELETE FROM budgets")
    conn.execute("DELETE FROM savings_goals")


def seed_demo_data(conn: sqlite3.Connection, reference_date: date | None = None) -> None:
    """Populate realistic Spanish demo data in EUR for the last 3 months."""
    clear_all_user_data(conn)
    today = reference_date or date.today()
    cat_map = {
        (row["name"], row["type"]): row["id"]
        for row in conn.execute("SELECT id, name, type FROM categories").fetchall()
    }

    def cid(name: str, ctype: str) -> int:
        return cat_map[(name, ctype)]

    def month_day(months_ago: int, day: int) -> str:
        year = today.year
        month = today.month - months_ago
        while month <= 0:
            month += 12
            year -= 1
        max_day = 28
        safe_day = min(day, max_day)
        return date(year, month, safe_day).isoformat()

    sample_txs: list[tuple[str, float, int, str, str, int, str, str]] = []
    for m in (2, 1, 0):
        sample_txs.extend(
            [
                ("income", 2150.00, cid("Nómina / Salario", "income"), "Nómina mensual", month_day(m, 1), 1, "Transferencia", ""),
                ("expense", 760.00, cid("Vivienda y Hogar", "expense"), "Alquiler piso", month_day(m, 2), 1, "Transferencia", "Pago fijo"),
                ("expense", 82.40 if m != 0 else 89.20, cid("Suministros y Facturas", "expense"), "Luz y gas", month_day(m, 5), 1, "Domiciliación", ""),
                ("expense", 38.00, cid("Suministros y Facturas", "expense"), "Fibra y móvil", month_day(m, 6), 1, "Domiciliación", ""),
                ("expense", 54.50, cid("Transporte", "expense"), "Abono transporte", month_day(m, 3), 1, "Tarjeta", ""),
                ("expense", 118.40 if m == 1 else 104.20, cid("Supermercado", "expense"), "Compra semanal Mercadona", month_day(m, 4), 0, "Tarjeta", ""),
                ("expense", 96.80, cid("Supermercado", "expense"), "Compra supermercado", month_day(m, 14), 0, "Tarjeta", ""),
                ("expense", 84.10, cid("Supermercado", "expense"), "Frutería y despensa", month_day(m, 22), 0, "Tarjeta", ""),
                ("expense", 13.99, cid("Suscripciones", "expense"), "Netflix Estándar", month_day(m, 7), 1, "Tarjeta", "Suscripción"),
                ("expense", 10.99, cid("Suscripciones", "expense"), "Spotify Premium", month_day(m, 8), 1, "Tarjeta", "Suscripción"),
                ("expense", 39.90, cid("Suscripciones", "expense"), "Gimnasio", month_day(m, 9), 1, "Domiciliación", ""),
                ("expense", 9.99, cid("Suscripciones", "expense"), "iCloud / Almacenamiento", month_day(m, 10), 1, "Tarjeta", ""),
                ("expense", 3.40, cid("Restaurantes y Cafés", "expense"), "Café y tostada", month_day(m, 4), 0, "Tarjeta", "Gasto diario"),
                ("expense", 4.20, cid("Restaurantes y Cafés", "expense"), "Café especialidad", month_day(m, 9), 0, "Tarjeta", ""),
                ("expense", 14.50, cid("Restaurantes y Cafés", "expense"), "Menú del día", month_day(m, 11), 0, "Tarjeta", ""),
                ("expense", 3.80, cid("Restaurantes y Cafés", "expense"), "Café media mañana", month_day(m, 15), 0, "Efectivo", ""),
                ("expense", 24.90, cid("Restaurantes y Cafés", "expense"), "Cena con amigos", month_day(m, 18), 0, "Tarjeta", ""),
                ("expense", 12.80, cid("Restaurantes y Cafés", "expense"), "Delivery cena", month_day(m, 21), 0, "Tarjeta", ""),
                ("expense", 6.50, cid("Restaurantes y Cafés", "expense"), "Snack y bebida", month_day(m, 24), 0, "Tarjeta", ""),
                ("expense", 48.00 if m != 0 else 65.00, cid("Ocio y Entretenimiento", "expense"), "Cine y entradas", month_day(m, 16), 0, "Tarjeta", ""),
                ("expense", 59.95 if m == 0 else 35.00, cid("Compras y Ropa", "expense"), "Ropa y calzado", month_day(m, 19), 0, "Tarjeta", ""),
                ("expense", 200.00, cid("Ahorro / Inversión", "expense"), "Traspaso cuenta ahorro", month_day(m, 5), 1, "Transferencia", "Ahorro automático"),
            ]
        )

    # Extra freelance income in current month and one-off expense
    sample_txs.append(
        ("income", 240.00, cid("Freelance / Extras", "income"), "Proyecto diseño web", month_day(0, 12), 0, "Transferencia", "")
    )
    sample_txs.append(
        ("expense", 14.20, cid("Restaurantes y Cafés", "expense"), "Delivery comida", (today - timedelta(days=1)).isoformat() if today.day > 1 else month_day(0, 1), 0, "Tarjeta", "")
    )

    conn.executemany(
        """
        INSERT INTO transactions (
            type, amount, category_id, description, date,
            is_recurring, payment_method, notes
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sample_txs,
    )

    # Sample budgets
    sample_budgets = [
        (cid("Supermercado", "expense"), 320.0),
        (cid("Restaurantes y Cafés", "expense"), 90.0),
        (cid("Ocio y Entretenimiento", "expense"), 80.0),
        (cid("Compras y Ropa", "expense"), 70.0),
        (cid("Suscripciones", "expense"), 75.0),
    ]
    conn.executemany(
        "INSERT INTO budgets (category_id, monthly_limit) VALUES (?, ?)",
        sample_budgets,
    )

    # Sample savings goals
    sample_goals = [
        ("Fondo de emergencia", 6000.0, 2450.0, (today + timedelta(days=300)).isoformat(), "#10b981"),
        ("Escapada de verano", 1400.0, 620.0, (today + timedelta(days=150)).isoformat(), "#3b82f6"),
    ]
    conn.executemany(
        """
        INSERT INTO savings_goals (name, target_amount, current_amount, deadline, color)
        VALUES (?, ?, ?, ?, ?)
        """,
        sample_goals,
    )


def clone_recurring_from_previous_month(
    conn: sqlite3.Connection, target_month: str
) -> dict[str, Any]:
    """Copy recurring transactions from the previous month into target_month without duplicating."""
    year_s, month_s = target_month.split("-")
    year = int(year_s)
    month = int(month_s)
    prev_year = year - 1 if month == 1 else year
    prev_month = 12 if month == 1 else month - 1
    source_month = f"{prev_year:04d}-{prev_month:02d}"

    prev_rows = conn.execute(
        """
        SELECT type, amount, category_id, description, date, payment_method, notes
        FROM transactions
        WHERE is_recurring = 1 AND substr(date, 1, 7) = ?
        ORDER BY date ASC, id ASC
        """,
        (source_month,),
    ).fetchall()

    existing_rows = conn.execute(
        """
        SELECT type, category_id, LOWER(TRIM(description)) AS desc_norm, ROUND(amount, 2) AS amt
        FROM transactions
        WHERE substr(date, 1, 7) = ?
        """,
        (target_month,),
    ).fetchall()
    existing_keys = {
        (r["type"], int(r["category_id"]), r["desc_norm"], float(r["amt"]))
        for r in existing_rows
    }

    max_day = calendar.monthrange(year, month)[1]
    cloned = 0
    skipped = 0

    for row in prev_rows:
        key = (
            row["type"],
            int(row["category_id"]),
            row["description"].strip().lower(),
            round(float(row["amount"]), 2),
        )
        if key in existing_keys:
            skipped += 1
            continue
        orig_day = int(row["date"].split("-")[2])
        new_date = date(year, month, min(orig_day, max_day)).isoformat()
        conn.execute(
            """
            INSERT INTO transactions (
                type, amount, category_id, description, date,
                is_recurring, payment_method, notes
            )
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                row["type"],
                row["amount"],
                row["category_id"],
                row["description"],
                new_date,
                row["payment_method"],
                row["notes"],
            ),
        )
        existing_keys.add(key)
        cloned += 1

    return {
        "source_month": source_month,
        "target_month": target_month,
        "cloned": cloned,
        "skipped": skipped,
    }


def create_db_backup_bytes(db_path: str | Path | None = None) -> bytes:
    """Create a consistent SQLite binary backup and return its bytes."""
    path = get_db_path(db_path)
    init_db(path)
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        src = sqlite3.connect(str(path))
        dst = sqlite3.connect(str(tmp_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)
