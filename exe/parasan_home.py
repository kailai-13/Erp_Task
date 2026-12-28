import requests
import frappe
from frappe import _
from frappe.query_builder import Order
from frappe.query_builder.functions import Coalesce, Count, Sum
from frappe.utils import (
    add_days,
    cint,
    flt,
    formatdate,
    get_first_day,
    get_last_day,
    getdate,
    today,
)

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


def _resolve_dates(from_date=None, to_date=None):
    if from_date and to_date:
        start = getdate(from_date)
        end = getdate(to_date)
    elif from_date:
        start = getdate(from_date)
        end = get_last_day(start)
    elif to_date:
        end = getdate(to_date)
        start = get_first_day(end)
    else:
        start = get_first_day(today())
        end = get_last_day(today())

    if start > end:
        frappe.throw(_("From Date cannot be after To Date."))
    return start, end


@frappe.whitelist()
def get_parasan_home_summary(from_date=None, to_date=None):
    """Single endpoint for the Parasan Home Custom HTML Block with date filtering."""
    _check_home_access()
    start, end = _resolve_dates(from_date, to_date)
    return {
        "from_date": str(start),
        "to_date": str(end),
        "cards": {
            "sales": get_sales_this_month(start, end),
            "money_to_collect": get_money_to_collect(end),
            "money_to_pay": get_money_to_pay(end),
            "bank_balance": get_bank_balance(end),
            "stock_value": get_stock_value(),
            "below_min_stock": get_items_below_min_stock(),
            "pending_orders": get_orders_pending_dispatch(end),
            "service_visits": get_service_visits_this_month(start, end),
        },
    }


@frappe.whitelist()
def get_sales_this_month(from_date=None, to_date=None):
    _check_home_access()
    first, last = _resolve_dates(from_date, to_date)

    si = frappe.qb.DocType("Sales Invoice")
    row = (
        frappe.qb.from_(si)
        .select(Coalesce(Sum(si.base_net_total), 0).as_("total"))
        .where(si.company == COMPANY)
        .where(si.docstatus == 1)
        .where((si.is_opening.isnull()) | (si.is_opening != "Yes"))
        .where(si.posting_date.between(first, last))
        .run(as_dict=True)
    )
    val = flt(row[0].total, 2) if row else 0.0
    return _card(
        val,
        "Currency",
        ["List", "Sales Invoice", "List"],
        {"docstatus": 1, "posting_date": ["between", [str(first), str(last)]]},
    )


@frappe.whitelist()
def get_money_to_collect(to_date=None):
    _check_home_access()
    si = frappe.qb.DocType("Sales Invoice")
    q = (
        frappe.qb.from_(si)
        .select(si.currency, si.outstanding_amount, si.conversion_rate)
        .where(si.company == COMPANY)
        .where(si.docstatus == 1)
        .where(si.outstanding_amount > 0)
    )
    route_options = {"docstatus": 1, "outstanding_amount": [">", 0]}
    if to_date:
        end = getdate(to_date)
        q = q.where(si.posting_date <= end)
        route_options["posting_date"] = ["<=", str(end)]

    rows = q.run(as_dict=True)
    val = sum(
        flt(r.outstanding_amount)
        if r.currency == "INR"
        else flt(r.outstanding_amount) * (flt(r.conversion_rate) or 1.0)
        for r in rows
    )
    return _card(
        flt(val, 2),
        "Currency",
        ["List", "Sales Invoice", "List"],
        route_options,
    )


@frappe.whitelist()
def get_money_to_pay(to_date=None):
    _check_home_access()
    pi = frappe.qb.DocType("Purchase Invoice")
    q = (
        frappe.qb.from_(pi)
        .select(pi.currency, pi.outstanding_amount, pi.conversion_rate)
        .where(pi.company == COMPANY)
        .where(pi.docstatus == 1)
        .where(pi.outstanding_amount > 0)
    )
    route_options = {"docstatus": 1, "outstanding_amount": [">", 0]}
    if to_date:
        end = getdate(to_date)
        q = q.where(pi.posting_date <= end)
        route_options["posting_date"] = ["<=", str(end)]

    rows = q.run(as_dict=True)
    val = sum(
        flt(r.outstanding_amount)
        if r.currency == "INR"
        else flt(r.outstanding_amount) * (flt(r.conversion_rate) or 1.0)
        for r in rows
    )
    return _card(
        flt(val, 2),
        "Currency",
        ["List", "Purchase Invoice", "List"],
        route_options,
    )


@frappe.whitelist()
def get_bank_balance(to_date=None):
    _check_home_access()
    gle = frappe.qb.DocType("GL Entry")
    q = (
        frappe.qb.from_(gle)
        .select(
            Coalesce(Sum(gle.debit), 0).as_("debit"),
            Coalesce(Sum(gle.credit), 0).as_("credit"),
        )
        .where(gle.company == COMPANY)
        .where(gle.account == BANK_ACCOUNT)
        .where(gle.is_cancelled == 0)
    )
    route_options = {"company": COMPANY, "account": BANK_ACCOUNT}
    if to_date:
        end = getdate(to_date)
        q = q.where(gle.posting_date <= end)
        route_options["to_date"] = str(end)

    row = q.run(as_dict=True)
    val = flt(row[0].debit) - flt(row[0].credit) if row else 0.0
    return _card(
        flt(val, 2),
        "Currency",
        ["query-report", "General Ledger"],
        route_options,
    )


@frappe.whitelist()
def get_stock_value():
    _check_home_access()
    b = frappe.qb.DocType("Bin")
    w = frappe.qb.DocType("Warehouse")
    row = (
        frappe.qb.from_(b)
        .inner_join(w)
        .on(w.name == b.warehouse)
        .select(Coalesce(Sum(b.stock_value), 0).as_("val"))
        .where(w.company == COMPANY)
        .run(as_dict=True)
    )
    val = flt(row[0].val, 2) if row else 0.0
    return _card(
        val,
        "Currency",
        ["query-report", "Stock Balance"],
        {"company": COMPANY},
    )


@frappe.whitelist()
def get_items_below_min_stock():
    _check_home_access()
    ir = frappe.qb.DocType("Item Reorder")
    it = frappe.qb.DocType("Item")
    rules = (
        frappe.qb.from_(ir)
        .inner_join(it)
        .on(it.name == ir.parent)
        .select(
            ir.parent.as_("item_code"),
            ir.warehouse,
            ir.warehouse_reorder_level,
        )
        .where(it.disabled == 0)
        .where(Coalesce(ir.warehouse_reorder_level, 0) > 0)
        .run(as_dict=True)
    )

    b = frappe.qb.DocType("Bin")
    w = frappe.qb.DocType("Warehouse")
    bins = (
        frappe.qb.from_(b)
        .inner_join(w)
        .on(w.name == b.warehouse)
        .select(b.item_code, b.warehouse, Coalesce(b.actual_qty, 0).as_("actual_qty"))
        .where(w.company == COMPANY)
        .run(as_dict=True)
    )

    by_item_wh = {}
    by_item = {}
    for row in bins:
        qty = flt(row.actual_qty, 3)
        by_item_wh[(row.item_code, row.warehouse)] = qty
        by_item[row.item_code] = flt(by_item.get(row.item_code, 0.0) + qty, 3)

    low_items = set()
    for r in rules:
        if r.warehouse:
            actual = by_item_wh.get((r.item_code, r.warehouse), 0.0)
        else:
            actual = by_item.get(r.item_code, 0.0)
        if actual <= flt(r.warehouse_reorder_level, 3):
            low_items.add(r.item_code)

    return _card(
        cint(len(low_items)),
        "Int",
        ["query-report", "Stock Balance"],
        {"company": COMPANY},
    )


@frappe.whitelist()
def get_orders_pending_dispatch(to_date=None):
    _check_home_access()
    so = frappe.qb.DocType("Sales Order")
    q = (
        frappe.qb.from_(so)
        .select(Count(so.name).as_("cnt"))
        .where(so.company == COMPANY)
        .where(so.docstatus == 1)
        .where(so.status.notin(["Closed", "Completed", "Cancelled"]))
        .where(Coalesce(so.per_delivered, 0) < 100)
    )
    route_options = {"docstatus": 1, "per_delivered": ["<", 100]}
    if to_date:
        end = getdate(to_date)
        q = q.where(so.transaction_date <= end)
        route_options["transaction_date"] = ["<=", str(end)]

    row = q.run(as_dict=True)
    cnt = cint(row[0].cnt) if row else 0
    return _card(
        cnt,
        "Int",
        ["List", "Sales Order", "List"],
        route_options,
    )


@frappe.whitelist()
def get_service_visits_this_month(from_date=None, to_date=None):
    _check_home_access()
    first, last = _resolve_dates(from_date, to_date)

    msv = frappe.qb.DocType("Machine Service Visit")
    row = (
        frappe.qb.from_(msv)
        .select(Count(msv.name).as_("cnt"))
        .where(msv.docstatus != 2)
        .where(msv.visit_date.between(first, last))
        .run(as_dict=True)
    )
    cnt = cint(row[0].cnt) if row else 0
    return _card(
        cnt,
        "Int",
        ["List", "Machine Service Visit", "List"],
        {"visit_date": ["between", [str(first), str(last)]]},
    )


import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, today
from erpnext.setup.utils import get_exchange_rate


@frappe.whitelist()
def sync_forex_rates(days=30):
    """Fetch last N days of USD/INR and EUR/INR via ERPNext's built-in get_exchange_rate."""
    _check_home_access()
    end_dt = getdate(today())
    total_days = max(cint(days), 0)
    merged = {}
    errors = []

    for offset in range(total_days + 1):
        d_str = str(add_days(end_dt, -offset))
        for base in ("USD", "EUR"):
            try:
                rate = flt(get_exchange_rate(base, "INR", transaction_date=d_str), 4)
                if rate > 0:
                    merged.setdefault(d_str, {})[base] = rate
            except Exception as e:
                errors.append(f"{base} ({d_str}): {e}")

    if not merged:
        msg = "; ".join(errors) or _("No rates returned by ERPNext Currency Exchange")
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
                    "source": "ERPNext Currency Exchange",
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


def get_monthly_sales_data(from_date=None, to_date=None):
    _check_home_access()
    if from_date and to_date:
        start_dt = get_first_day(getdate(from_date))
        end_dt = getdate(to_date)
    else:
        end_dt = getdate(today())
        fy_start_year = end_dt.year if end_dt.month >= 4 else end_dt.year - 1
        start_dt = getdate(f"{fy_start_year}-04-01")

    si = frappe.qb.DocType("Sales Invoice")
    rows = (
        frappe.qb.from_(si)
        .select(si.posting_date, si.base_net_total)
        .where(si.company == COMPANY)
        .where(si.docstatus == 1)
        .where((si.is_opening.isnull()) | (si.is_opening != "Yes"))
        .where(si.posting_date.between(start_dt, get_last_day(end_dt)))
        .run(as_dict=True)
    )

    by_ym = {}
    for r in rows:
        dt = getdate(r.posting_date)
        ym = f"{dt.year:04d}-{dt.month:02d}"
        by_ym[ym] = flt(by_ym.get(ym, 0.0) + flt(r.base_net_total), 2)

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


def get_forex_30d_data(from_date=None, to_date=None):
    _check_home_access()
    dfr = frappe.qb.DocType("Daily Forex Rate")
    q = frappe.qb.from_(dfr).select(dfr.rate_date, dfr.usd_to_inr, dfr.eur_to_inr)

    if from_date and to_date:
        rows = (
            q.where(dfr.rate_date.between(getdate(from_date), getdate(to_date)))
            .orderby(dfr.rate_date, order=Order.asc)
            .run(as_dict=True)
        )
    else:
        rows = q.orderby(dfr.rate_date, order=Order.desc).limit(30).run(as_dict=True)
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