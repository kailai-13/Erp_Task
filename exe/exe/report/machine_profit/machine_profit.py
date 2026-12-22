import frappe
from frappe.utils import flt

MACHINE_ITEMS = ("FG-MIX-100", "FG-CNV-030")


def execute(filters=None):
    filters = frappe._dict(filters or {})
    return get_columns(), get_data(filters)


def get_columns():
    return [
        {"label": "Serial No", "fieldname": "serial_no", "fieldtype": "Link", "options": "Serial No", "width": 130},
        {"label": "Machine", "fieldname": "machine", "fieldtype": "Link", "options": "Item", "width": 120},
        {"label": "Machine Name", "fieldname": "machine_name", "fieldtype": "Data", "width": 170},
        {"label": "Customer", "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 200},
        {"label": "Bill", "fieldname": "bill", "fieldtype": "Link", "options": "Sales Invoice", "width": 135},
        {"label": "Date", "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
        {"label": "Selling Price (INR ex-GST)", "fieldname": "selling_price", "fieldtype": "Currency", "width": 170},
        {"label": "Actual Cost (INR)", "fieldname": "actual_cost", "fieldtype": "Currency", "width": 140},
        {"label": "Profit (INR)", "fieldname": "profit", "fieldtype": "Currency", "width": 130},
        {"label": "Profit %", "fieldname": "profit_pct", "fieldtype": "Percent", "width": 100},
    ]


def get_data(filters):
    conditions = [
        "si.docstatus = 1",
        "si.is_return = 0",
        "COALESCE(NULLIF(si.is_opening, ''), 'No') != 'Yes'",
        "sii.item_code IN %(machine_items)s",
    ]
    params = {"machine_items": MACHINE_ITEMS}

    if filters.get("from_date"):
        conditions.append("si.posting_date >= %(from_date)s")
        params["from_date"] = filters.from_date
    if filters.get("to_date"):
        conditions.append("si.posting_date <= %(to_date)s")
        params["to_date"] = filters.to_date
    if filters.get("customer"):
        conditions.append("si.customer = %(customer)s")
        params["customer"] = filters.customer
    if filters.get("machine"):
        conditions.append("sii.item_code = %(machine)s")
        params["machine"] = filters.machine

    inv_items = frappe.db.sql(
        f"""
        SELECT
            si.name AS bill,
            si.posting_date,
            si.customer,
            sii.item_code,
            sii.item_name,
            sii.qty,
            sii.base_net_amount,
            sii.serial_and_batch_bundle AS si_bundle,
            sii.serial_no AS si_serial_no,
            sii.delivery_note,
            dni.serial_and_batch_bundle AS dn_bundle,
            dni.serial_no AS dn_serial_no
        FROM `tabSales Invoice` si
        INNER JOIN `tabSales Invoice Item` sii ON sii.parent = si.name
        LEFT JOIN `tabDelivery Note Item` dni ON dni.name = sii.dn_detail
        WHERE {" AND ".join(conditions)}
        ORDER BY si.posting_date ASC, si.name ASC, sii.idx ASC
        """,
        params,
        as_dict=True,
    )

    rows = []
    tot_sell = 0.0
    tot_cost = 0.0

    for item in inv_items:
        qty = flt(item.qty) or 1.0
        unit_sell_inr = flt(item.base_net_amount) / qty

        serial_entries = get_serial_entries(item)
        if not serial_entries:
            serial_entries = [{"serial_no": "(Not Linked)", "cost": get_fallback_unit_cost(item)}]

        for se in serial_entries:
            cost = flt(se["cost"])
            profit = unit_sell_inr - cost
            profit_pct = (profit / unit_sell_inr * 100.0) if unit_sell_inr else 0.0
            tot_sell += unit_sell_inr
            tot_cost += cost
            rows.append({
                "serial_no": se["serial_no"],
                "machine": item.item_code,
                "machine_name": item.item_name,
                "customer": item.customer,
                "bill": item.bill,
                "posting_date": item.posting_date,
                "selling_price": unit_sell_inr,
                "actual_cost": cost,
                "profit": profit,
                "profit_pct": profit_pct,
            })

    if rows:
        tot_profit = tot_sell - tot_cost
        tot_pct = (tot_profit / tot_sell * 100.0) if tot_sell else 0.0
        rows.append({
            "serial_no": "Total",
            "machine": "",
            "machine_name": f"{len(rows)} machine(s)",
            "customer": "",
            "bill": "",
            "posting_date": None,
            "selling_price": tot_sell,
            "actual_cost": tot_cost,
            "profit": tot_profit,
            "profit_pct": tot_pct,
            "is_total_row": 1,
        })

    return rows


def get_sbb_date_col():
    if frappe.db.has_column("Serial and Batch Bundle", "posting_datetime"):
        return "sbb.posting_datetime"
    if frappe.db.has_column("Serial and Batch Bundle", "posting_date"):
        return "sbb.posting_date"
    return "sbb.creation"


def get_serial_entries(item):
    bundle = item.si_bundle or item.dn_bundle
    if bundle:
        entries = frappe.db.sql(
            """
            SELECT serial_no, incoming_rate, stock_value_difference
            FROM `tabSerial and Batch Entry`
            WHERE parent = %s AND IFNULL(serial_no, '') != ''
            ORDER BY idx ASC
            """,
            (bundle,),
            as_dict=True,
        )
        if entries:
            out = []
            for e in entries:
                cost = abs(flt(e.stock_value_difference)) or abs(flt(e.incoming_rate))
                if not cost:
                    cost = get_serial_cost_from_ledger(e.serial_no)
                out.append({"serial_no": e.serial_no, "cost": cost})
            return out

    raw_serials = item.si_serial_no or item.dn_serial_no or ""
    serials = [s.strip() for s in raw_serials.replace(",", "\n").splitlines() if s.strip()]
    if serials:
        return [{"serial_no": s, "cost": get_serial_cost_from_ledger(s)} for s in serials]
    return []


def get_serial_cost_from_ledger(serial_no):
    date_col = get_sbb_date_col()
    cancel_cond = (
        "AND COALESCE(sbb.is_cancelled, 0) = 0"
        if frappe.db.has_column("Serial and Batch Bundle", "is_cancelled")
        else ""
    )
    row = frappe.db.sql(
        f"""
        SELECT sbe.incoming_rate, sbe.stock_value_difference
        FROM `tabSerial and Batch Entry` sbe
        INNER JOIN `tabSerial and Batch Bundle` sbb ON sbb.name = sbe.parent
        WHERE sbe.serial_no = %s
          AND sbb.docstatus = 1
          {cancel_cond}
        ORDER BY CASE WHEN sbb.type_of_transaction = 'Outward' THEN 0 ELSE 1 END,
                 {date_col} DESC,
                 sbb.creation DESC
        LIMIT 1
        """,
        (serial_no,),
        as_dict=True,
    )
    if row:
        return abs(flt(row[0].stock_value_difference)) or abs(flt(row[0].incoming_rate))
    return flt(frappe.db.get_value("Serial No", serial_no, "purchase_rate"))


def get_fallback_unit_cost(item):
    voucher_type = "Delivery Note" if item.delivery_note else "Sales Invoice"
    voucher_no = item.delivery_note or item.bill
    sle = frappe.db.sql(
        """
        SELECT ABS(SUM(stock_value_difference)) / NULLIF(ABS(SUM(actual_qty)), 0)
        FROM `tabStock Ledger Entry`
        WHERE voucher_type = %s AND voucher_no = %s AND item_code = %s AND is_cancelled = 0
        """,
        (voucher_type, voucher_no, item.item_code),
    )
    return flt(sle[0][0]) if sle and sle[0][0] else 0.0
