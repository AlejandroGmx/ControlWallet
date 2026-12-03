# ControlWallet

Aplicación web local para controlar tus **ingresos**, **gastos** y descubrir **en qué puedes ahorrar**, con persistencia local en SQLite y moneda en Euros (`€`).

## Cómo iniciar

### Opción 1: Doble clic (Windows)
Haz doble clic en `ControlWallet.bat`. Se iniciará el servidor local y se abrirá automáticamente en modo ventana de aplicación.

### Opción 2: Desde terminal
```powershell
python run.py
```

La aplicación estará disponible en `http://127.0.0.1:8765` y guardará tus datos en `data/controlwallet.db`.

## Funciones principales

- **Resumen mensual:** Ingresos, gastos, balance neto, tasa de ahorro, evolución de 6 meses y reparto por categorías.
- **Movimientos:** Alta, edición, eliminación, búsqueda, filtros por mes/categoría/recurrentes e importación/exportación CSV.
- **Ahorro inteligente:**
  - Regla **50 / 30 / 20** (Necesidades, Caprichos y Ahorro).
  - Detector de **gastos hormiga** (compras pequeñas frecuentes y su impacto anual).
  - Control de **suscripciones y gastos fijos**.
  - **Simulador interactivo** para calcular cuánto ahorras al mes y al año recortando por categoría.
- **Presupuestos y Metas:** Límites mensuales con alertas visuales y metas de ahorro con seguimiento de aportaciones.

## Pruebas

```powershell
python -m unittest discover -s tests -v
```
