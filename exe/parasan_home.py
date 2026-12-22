import requests
import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, formatdate, get_first_day, get_last_day, getdate, today

COMPANY = "Parasan Machineries Private Limited"
ABBR = "PMPL"
BANK_ACCOUNT = f"Kaveri Commercial Bank - Current A/c - {ABBR}"
HOME_ROLES = ("System Manager", "Parasan Director", "Accounts Manager")


def _check_home_access():
    if not any(r in frappe.get_roles() for r in HOME_ROLES):
        frappe.throw(
            _("You do not have permission to access Parasan Home data."),
            frappe.PermissionError,
        )


def _card(value, fieldtype, route, route_options=None):
    return {
        "value": value,
        "fieldtype": fieldtype,
        "route": route,
        "route_options": route_options or {},
    }


@frappe.whitelist()
def get_sales_this_month():
    _check_home_access()
    first = get_first_day(today())
    last = get_last_day(today())
    val = frappe.db.sql(
        """
        SELECT COALESCE(SUM(base_net_total), 0)
        FROM `tabSales Invoice`
        WHERE company = %s
          AND docstatus = 1
          AND COALESCE(NULLIF(is_opening, ''), 'No') != 'Yes'
          AND posting_date BETWEEN %s AND %s
        """,
        (COMPANY, first, last),
    )[0][0]
    return _card(
        flt(val, 2),
        "Currency",
        ["List", "Sales Invoice", "List"],
        {"docstatus": 1, "posting_date": ["between", [str(first), str(last)]]},
    )


@frappe.whitelist()
def get_money_to_collect():
    _check_home_access()
    val = frappe.db.sql(
        """
        SELECT COALESCE(SUM(
            CASE WHEN currency = 'INR' THEN outstanding_amount
                 ELSE outstanding_amount * COALESCE(NULLIF(conversion_rate, 0), 1)
            END
        ), 0)
        FROM `tabSales Invoice`
        WHERE company = %s AND docstatus = 1 AND outstanding_amount > 0
        """,
        (COMPANY,),
    )[0][0]
    return _card(
        flt(val, 2),
        "Currency",
        ["List", "Sales Invoice", "List"],
        {"docstatus": 1, "outstanding_amount": [">", 0]},
    )


@frappe.whitelist()
def get_money_to_pay():
    _check_home_access()
    val = frappe.db.sql(
        """
        SELECT COALESCE(SUM(
            CASE WHEN currency = 'INR' THEN outstanding_amount
                 ELSE outstanding_amount * COALESCE(NULLIF(conversion_rate, 0), 1)
            END
        ), 0)
        FROM `tabPurchase Invoice`
        WHERE company = %s AND docstatus = 1 AND outstanding_amount > 0
        """,
        (COMPANY,),
    )[0][0]
    return _card(
        flt(val, 2),
        "Currency",
        ["List", "Purchase Invoice", "List"],
        {"docstatus": 1, "outstanding_amount": [">", 0]},
    )


@frappe.whitelist()
def get_bank_balance():
    _check_home_access()
    val = frappe.db.sql(
        """
        SELECT COALESCE(SUM(debit - credit), 0)
        FROM `tabGL Entry`
        WHERE company = %s AND account = %s AND is_cancelled = 0
        """,
        (COMPANY, BANK_ACCOUNT),
    )[0][0]
    return _card(
        flt(val, 2),
        "Currency",
        ["query-report", "General Ledger"],
        {"company": COMPANY, "account": BANK_ACCOUNT},
    )


@frappe.whitelist()
def get_stock_value():
    _check_home_access()
    val = frappe.db.sql(
        """
        SELECT COALESCE(SUM(b.stock_value), 0)
        FROM `tabBin` b
        INNER JOIN `tabWarehouse` w ON w.name = b.warehouse
        WHERE w.company = %s
        """,
        (COMPANY,),
    )[0][0]
    return _card(
        flt(val, 2),
        "Currency",
        ["query-report", "Stock Balance"],
        {"company": COMPANY},
    )


@frappe.whitelist()
def get_items_below_min_stock():
    _check_home_access()
    rules = frappe.db.sql(
        """
        SELECT ir.parent AS item_code, ir.warehouse, ir.warehouse_reorder_level
        FROM `tabItem Reorder` ir
        INNER JOIN `tabItem` i ON i.name = ir.parent
        WHERE i.disabled = 0 AND COALESCE(ir.warehouse_reorder_level, 0) > 0
        """,
        as_dict=True,
    )
    low_items = set()
    for r in rules:
        if r.warehouse:
            qty = frappe.db.sql(
                "SELECT COALESCE(actual_qty, 0) FROM `tabBin` WHERE item_code = %s AND warehouse = %s",
                (r.item_code, r.warehouse),
            )
            actual = flt(qty[0][0], 3) if qty else 0.0
        else:
            qty = frappe.db.sql(
                """
                SELECT COALESCE(SUM(b.actual_qty), 0)
                FROM `tabBin` b
                INNER JOIN `tabWarehouse` w ON w.name = b.warehouse
                WHERE b.item_code = %s AND w.company = %s
                """,
                (r.item_code, COMPANY),
            )
            actual = flt(qty[0][0], 3) if qty else 0.0
        if actual <= flt(r.warehouse_reorder_level, 3):
            low_items.add(r.item_code)

    return _card(
        cint(len(low_items)),
        "Int",
        ["query-report", "Stock Balance"],
        {"company": COMPANY},
    )


@frappe.whitelist()
def get_orders_pending_dispatch():
    _check_home_access()
    cnt = frappe.db.sql(
        """
        SELECT COUNT(*)
        FROM `tabSales Order`
        WHERE company = %s
          AND docstatus = 1
          AND status NOT IN ('Closed', 'Completed', 'Cancelled')
          AND COALESCE(per_delivered, 0) < 100
        """,
        (COMPANY,),
    )[0][0]
    return _card(
        cint(cnt),
        "Int",
        ["List", "Sales Order", "List"],
        {"docstatus": 1, "per_delivered": ["<", 100]},
    )


@frappe.whitelist()
def get_service_visits_this_month():
    _check_home_access()
    first = get_first_day(today())
    last = get_last_day(today())
    cnt = frappe.db.sql(
        """
        SELECT COUNT(*)
        FROM `tabMachine Service Visit`
        WHERE docstatus != 2 AND visit_date BETWEEN %s AND %s
        """,
        (first, last),
    )[0][0]
    return _card(
        cint(cnt),
        "Int",
        ["List", "Machine Service Visit", "List"],
        {"visit_date": ["between", [str(first), str(last)]]},
    )


@frappe.whitelist()
def sync_forex_rates(days=30):
    """Fetch last N days of USD/INR and EUR/INR from frankfurter.dev into Daily Forex Rate."""
    _check_home_access()
    end_dt = getdate(today())
    start_dt = add_days(end_dt, -cint(days))
    merged = {}
    errors = []

    for base in ("USD", "EUR"):
        urls = [
            f"https://api.frankfurter.dev/v1/{start_dt}..{end_dt}?base={base}&symbols=INR",
            f"https://api.frankfurter.dev/v1/{start_dt}..?base={base}&symbols=INR",
        ]
        fetched = None
        last_err = None
        for url in urls:
            try:
                resp = requests.get(
                    url, timeout=10, headers={"User-Agent": "Parasan-ERPNext/1.0"}
                )
                resp.raise_for_status()
                data = resp.json()
                if data.get("rates"):
                    fetched = data["rates"]
                    break
            except Exception as e:
                last_err = str(e)
        if fetched:
            for d_str, sym_map in fetched.items():
                rate = flt(sym_map.get("INR"), 4)
                if rate > 0:
                    merged.setdefault(d_str, {})[base] = rate
        elif last_err:
            errors.append(f"{base}: {last_err}")

    if not merged:
        msg = "; ".join(errors) or _("No rates returned by frankfurter.dev")
        frappe.log_error(msg, "Daily Forex Rate Sync Failed")
        return {"ok": False, "synced": 0, "message": msg}

    synced = 0
    for d_str in sorted(merged.keys()):
        pair = merged[d_str]
        usd = flt(pair.get("USD"), 4)
        eur = flt(pair.get("EUR"), 4)
        if frappe.db.exists("Daily Forex Rate", d_str):
            doc = frappe.get_doc("Daily Forex Rate", d_str)
            changed = False
            if usd and flt(doc.usd_to_inr, 4) != usd:
                doc.usd_to_inr = usd
                changed = True
            if eur and flt(doc.eur_to_inr, 4) != eur:
                doc.eur_to_inr = eur
                changed = True
            if changed:
                doc.save()
                synced += 1
        else:
            frappe.get_doc(
                {
                    "doctype": "Daily Forex Rate",
                    "rate_date": d_str,
                    "usd_to_inr": usd,
                    "eur_to_inr": eur,
                    "source": "frankfurter.dev",
                }
            ).insert()
            synced += 1

    # Documented exception: standalone scheduled/RPC sync job (not a document hook)
    frappe.db.commit()
    return {
        "ok": True,
        "synced": synced,
        "total_rows": frappe.db.count("Daily Forex Rate"),
        "warnings": errors,
    }


def get_monthly_sales_data():
    _check_home_access()
    end_dt = getdate(today())
    fy_start_year = end_dt.year if end_dt.month >= 4 else end_dt.year - 1
    start_dt = getdate(f"{fy_start_year}-04-01")

    rows = frappe.db.sql(
        """
        SELECT DATE_FORMAT(posting_date, '%%Y-%%m') AS ym,
               COALESCE(SUM(base_net_total), 0) AS total
        FROM `tabSales Invoice`
        WHERE company = %s
          AND docstatus = 1
          AND COALESCE(NULLIF(is_opening, ''), 'No') != 'Yes'
          AND posting_date BETWEEN %s AND %s
        GROUP BY ym
        ORDER BY ym ASC
        """,
        (COMPANY, start_dt, get_last_day(end_dt)),
        as_dict=True,
    )
    by_ym = {r.ym: flt(r.total, 2) for r in rows}

    labels = []
    values = []
    cur = start_dt
    while (cur.year, cur.month) <= (end_dt.year, end_dt.month):
        ym = f"{cur.year:04d}-{cur.month:02d}"
        labels.append(formatdate(cur, "MMM YYYY"))
        values.append(by_ym.get(ym, 0.0))
        nxt_y = cur.year + (1 if cur.month == 12 else 0)
        nxt_m = 1 if cur.month == 12 else cur.month + 1
        cur = getdate(f"{nxt_y:04d}-{nxt_m:02d}-01")

    return {
        "labels": labels,
        "datasets": [{"name": _("Sales (INR ex-GST)"), "values": values}],
    }


def get_forex_30d_data():
    _check_home_access()
    rows = frappe.db.sql(
        """
        SELECT rate_date, usd_to_inr, eur_to_inr
        FROM `tabDaily Forex Rate`
        ORDER BY rate_date DESC
        LIMIT 30
        """,
        as_dict=True,
    )
    rows.reverse()
    if not rows:
        return {
            "labels": [_("No Data")],
            "datasets": [
                {"name": _("USD → INR"), "values": [0.0]},
                {"name": _("EUR → INR"), "values": [0.0]},
            ],
        }
    return {
        "labels": [formatdate(r.rate_date, "dd-MMM") for r in rows],
        "datasets": [
            {"name": _("USD → INR"), "values": [flt(r.usd_to_inr, 2) for r in rows]},
            {"name": _("EUR → INR"), "values": [flt(r.eur_to_inr, 2) for r in rows]},
        ],
    }
