"""Smart Spanish transaction text parser and category classifier."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Each rule: (type, category_name, is_recurring_hint, keywords)
CLASSIFICATION_RULES: list[tuple[str, str, bool, tuple[str, ...]]] = [
    (
        "income",
        "Nómina / Salario",
        True,
        ("nomina", "nómina", "salario", "sueldo", "paga extra", "payroll"),
    ),
    (
        "income",
        "Inversiones / Intereses",
        False,
        ("dividendo", "dividendos", "interes", "intereses", "rendimiento", "cashback"),
    ),
    (
        "income",
        "Freelance / Extras",
        False,
        ("freelance", "wallapop", "vinted", "proyecto", "clases", "propina", "venta"),
    ),
    (
        "income",
        "Otros ingresos",
        False,
        ("reembolso", "devolucion", "devolución", "beca", "ingreso", "abono"),
    ),
    (
        "expense",
        "Suscripciones",
        True,
        (
            "netflix",
            "spotify",
            "hbo",
            "disney",
            "prime video",
            "amazon prime",
            "apple music",
            "icloud",
            "google one",
            "youtube",
            "twitch",
            "dazn",
            "filmin",
            "chatgpt",
            "gimnasio",
            "gym",
            "basic-fit",
            "vivagym",
            "altafit",
            "suscripcion",
            "suscripción",
            "cuota",
        ),
    ),
    (
        "expense",
        "Vivienda y Hogar",
        True,
        ("alquiler", "hipoteca", "comunidad", "ibi", "fianza"),
    ),
    (
        "expense",
        "Vivienda y Hogar",
        False,
        (
            "ikea",
            "leroy merlin",
            "bricomart",
            "ferreteria",
            "ferretería",
            "mueble",
            "limpieza",
            "detergente",
            "menaje",
            "hogar",
        ),
    ),
    (
        "expense",
        "Suministros y Facturas",
        True,
        (
            "iberdrola",
            "endesa",
            "naturgy",
            "holaluz",
            "repsol luz",
            "vodafone",
            "movistar",
            "orange",
            "digi",
            "pepephone",
            "yoigo",
            "lowi",
            "masmovil",
            "másmóvil",
            "o2",
            "luz",
            "electricidad",
            "agua",
            "gas",
            "fibra",
            "internet",
            "wifi",
            "movil",
            "móvil",
            "telefono",
            "teléfono",
            "factura",
            "recibo",
            "seguro",
        ),
    ),
    (
        "expense",
        "Supermercado",
        False,
        (
            "mercadona",
            "carrefour",
            "lidl",
            "aldi",
            "eroski",
            "alcampo",
            "consum",
            "hipercor",
            "ahorramas",
            "bonpreu",
            "caprabo",
            "dia",
            "supermercado",
            "super",
            "fruteria",
            "frutería",
            "carniceria",
            "carnicería",
            "pescaderia",
            "pescadería",
            "panaderia",
            "panadería",
            "pan",
            "leche",
            "huevos",
            "fruta",
            "verdura",
            "despensa",
            "compra semanal",
        ),
    ),
    (
        "expense",
        "Restaurantes y Cafés",
        False,
        (
            "starbucks",
            "glovo",
            "uber eats",
            "just eat",
            "mcdonald",
            "burger",
            "kfc",
            "telepizza",
            "domino",
            "vips",
            "100 montaditos",
            "foster",
            "cafe",
            "café",
            "cafeteria",
            "cafetería",
            "tostada",
            "desayuno",
            "almuerzo",
            "comida",
            "cena",
            "menu",
            "menú",
            "restaurante",
            "bar",
            "cerveza",
            "caña",
            "tapa",
            "tapas",
            "bocadillo",
            "pizza",
            "sushi",
            "poke",
            "kebab",
            "helado",
            "merienda",
            "snack",
            "croissant",
            "refresco",
        ),
    ),
    (
        "expense",
        "Transporte",
        False,
        (
            "uber",
            "cabify",
            "bolt",
            "taxi",
            "renfe",
            "cercanias",
            "cercanías",
            "metro",
            "autobus",
            "autobús",
            "bus",
            "abono transporte",
            "tranvia",
            "tranvía",
            "gasolina",
            "diesel",
            "diésel",
            "combustible",
            "repostaje",
            "repsol",
            "cepsa",
            "shell",
            "galp",
            "plenoil",
            "ballenoil",
            "parking",
            "aparcamiento",
            "peaje",
            "autopista",
            "taller",
            "itv",
        ),
    ),
    (
        "expense",
        "Salud y Farmacia",
        False,
        (
            "farmacia",
            "medicamento",
            "paracetamol",
            "ibuprofeno",
            "pastillas",
            "medico",
            "médico",
            "doctor",
            "clinica",
            "clínica",
            "dentista",
            "fisio",
            "fisioterapia",
            "psicologo",
            "psicólogo",
            "optica",
            "óptica",
            "gafas",
            "lentillas",
        ),
    ),
    (
        "expense",
        "Compras y Ropa",
        False,
        (
            "amazon",
            "zara",
            "bershka",
            "stradivarius",
            "mango",
            "primark",
            "uniqlo",
            "decathlon",
            "el corte ingles",
            "el corte inglés",
            "nike",
            "adidas",
            "aliexpress",
            "shein",
            "temu",
            "pccomponentes",
            "mediamarkt",
            "fnac",
            "ropa",
            "zapatillas",
            "zapatos",
            "camiseta",
            "pantalon",
            "pantalón",
            "chaqueta",
            "abrigo",
            "regalo",
            "perfume",
            "peluqueria",
            "peluquería",
            "barberia",
            "barbería",
        ),
    ),
    (
        "expense",
        "Ocio y Entretenimiento",
        False,
        (
            "cine",
            "entrada",
            "entradas",
            "teatro",
            "concierto",
            "festival",
            "museo",
            "bolera",
            "videojuego",
            "juego",
            "steam",
            "libro",
            "libros",
            "discoteca",
            "fiesta",
            "padel",
            "pádel",
            "copas",
        ),
    ),
    (
        "expense",
        "Viajes",
        False,
        (
            "vuelo",
            "avion",
            "avión",
            "ryanair",
            "vueling",
            "iberia",
            "hotel",
            "airbnb",
            "booking",
            "hostal",
            "apartamento",
            "alojamiento",
            "maleta",
            "viaje",
            "escapada",
        ),
    ),
    (
        "expense",
        "Ahorro / Inversión",
        False,
        ("ahorro", "hucha", "inversion", "inversión", "fondo indexado", "etf", "traspaso ahorro"),
    ),
]


def normalize_text(text: str) -> str:
    """Lowercase and strip accents for resilient keyword matching."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    without_accents = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", without_accents).strip()


def _keyword_matches(norm_text: str, keyword: str) -> bool:
    norm_kw = normalize_text(keyword)
    if not norm_kw:
        return False
    pattern = rf"(?<![a-z0-9]){re.escape(norm_kw)}(?![a-z0-9])"
    return re.search(pattern, norm_text) is not None


def _parse_amount_token(token: str) -> float | None:
    cleaned = token.replace("€", "").replace("EUR", "").replace("eur", "").strip()
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        val = round(float(cleaned), 2)
        return val if val > 0 else None
    except ValueError:
        return None


def classify_text(
    text: str,
    categories: list[dict[str, Any]],
    forced_type: str | None = None,
) -> dict[str, Any]:
    """Infer transaction type, category, and recurring hint from free text."""
    norm = normalize_text(text)
    cat_by_name_type = {
        (c["name"].strip().lower(), c["type"]): c for c in categories
    }

    best_match: tuple[str, str, bool, str] | None = None
    best_len = -1

    for r_type, cat_name, is_rec, keywords in CLASSIFICATION_RULES:
        if forced_type and r_type != forced_type:
            continue
        for kw in keywords:
            if _keyword_matches(norm, kw):
                if len(kw) > best_len:
                    best_len = len(kw)
                    best_match = (r_type, cat_name, is_rec, kw)

    if best_match is not None:
        r_type, cat_name, is_rec, matched_kw = best_match
        cat = cat_by_name_type.get((cat_name.lower(), r_type))
        if cat is not None:
            return {
                "type": r_type,
                "category_id": cat["id"],
                "category_name": cat["name"],
                "category_icon": cat["icon"],
                "is_recurring": is_rec,
                "matched_keyword": matched_kw,
                "confidence": "high",
            }

    tx_type = forced_type if forced_type in ("income", "expense") else "expense"
    fallback_name = "otros ingresos" if tx_type == "income" else "otros gastos"
    fallback = cat_by_name_type.get((fallback_name, tx_type))
    if fallback is None:
        same_type = [c for c in categories if c["type"] == tx_type]
        fallback = same_type[0] if same_type else categories[0]

    return {
        "type": tx_type,
        "category_id": fallback["id"],
        "category_name": fallback["name"],
        "category_icon": fallback["icon"],
        "is_recurring": False,
        "matched_keyword": None,
        "confidence": "low",
    }


def parse_quick_entry(
    raw_text: str,
    categories: list[dict[str, Any]],
) -> dict[str, Any]:
    """Extract amount, clean product/description, type, and category from free text."""
    text = re.sub(r"\s+", " ", raw_text or "").strip()
    if not text:
        raise ValueError("Escribe un gasto o ingreso para analizarlo.")

    amount: float | None = None
    product = text

    # 1. Explicit currency amount (e.g. 12,50€, € 12.50, 15 EUR)
    m_curr = re.search(
        r"(?:€\s*(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)|"
        r"(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*(?:€|euros?|eur)\b)",
        text,
        re.IGNORECASE,
    )
    if m_curr:
        num_str = m_curr.group(1) or m_curr.group(2)
        amount = _parse_amount_token(num_str)
        if amount is not None:
            product = (text[: m_curr.start()] + " " + text[m_curr.end() :]).strip()
    else:
        # 2. Trailing number (e.g. "Mercadona 42,50" or "100 montaditos 18")
        m_end = re.search(
            r"(?:^|\s)(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*$",
            text,
        )
        if m_end:
            amount = _parse_amount_token(m_end.group(1))
            if amount is not None:
                product = text[: m_end.start()].strip()
        else:
            # 3. Leading number (e.g. "4,20 café con leche")
            m_start = re.match(
                r"^(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s+(.+)$",
                text,
            )
            if m_start:
                amount = _parse_amount_token(m_start.group(1))
                if amount is not None:
                    product = m_start.group(2).strip()

    # Clean leading/trailing prepositions left over after stripping the number
    product = re.sub(r"^(?:en|de|por)\s+", "", product, flags=re.IGNORECASE).strip()
    product = re.sub(r"\s+(?:en|de|por)$", "", product, flags=re.IGNORECASE).strip()
    product = re.sub(r"\s+", " ", product).strip(" -–—,.")

    forced_type: str | None = None
    norm_full = normalize_text(text)
    if re.search(r"(?<![a-z])(ingreso|ingresado|cobrado|cobre|cobré|me pagaron|nomina|nómina)(?![a-z])", norm_full):
        forced_type = "income"
        product = re.sub(r"^(?:ingreso|ingresado|cobrado)\s+", "", product, flags=re.IGNORECASE).strip()
    elif re.search(r"(?<![a-z])(gasto|gaste|gasté|pague|pagué|compra)(?![a-z])", norm_full):
        forced_type = "expense"

    if not product:
        product = "Movimiento rápido"

    # Capitalize first letter nicely without altering brand casing inside
    product_clean = product[0].upper() + product[1:] if product else product
    classification = classify_text(product_clean, categories, forced_type=forced_type)

    return {
        "amount": amount,
        "product": product_clean,
        **classification,
    }


def export_rules_for_client() -> list[dict[str, Any]]:
    """Serialize classification rules for instant client-side parsing."""
    return [
        {
            "type": r_type,
            "category_name": cat_name,
            "is_recurring": is_rec,
            "keywords": list(keywords),
        }
        for r_type, cat_name, is_rec, keywords in CLASSIFICATION_RULES
    ]
