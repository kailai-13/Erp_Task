import frappe
from frappe.utils import date_diff, flt, getdate, today


def execute(filters=None):
    filters = frappe._dict(filters or {})
    return get_columns(), get_data(filters)


def get_columns():
    return [
        {"label": "Purchase Invoice", "fieldname": "voucher_no", "fieldtype": "Link", "options": "Purchase Invoice", "width": 150},
        {"label": "Party", "fieldname": "party", "fieldtype": "Link", "options": "Supplier", "width": 195},
        {"label": "GSTIN", "fieldname": "gstin", "fieldtype": "Data", "width": 155},
        {"label": "Supplier Bill No", "fieldname": "supplier_bill_no", "fieldtype": "Data", "width": 130},
        {"label": "Self Bill No", "fieldname": "self_bill_no", "fieldtype": "Data", "width": 145},
        {"label": "Date Received", "fieldname": "receipt_date", "fieldtype": "Date", "width": 110},
        {"label": "Taxable Value", "fieldname": "taxable_value", "fieldtype": "Currency", "width": 125},
        {"label": "CGST", "fieldname": "cgst", "fieldtype": "Currency", "width": 100},
        {"label": "SGST", "fieldname": "sgst", "fieldtype": "Currency", "width": 100},
        {"label": "IGST", "fieldname": "igst", "fieldtype": "Currency", "width": 100},
        {"label": "Total RCM GST", "fieldname": "total_rcm_gst", "fieldtype": "Currency", "width": 125},
        {"label": "Days Left (of 30)", "fieldname": "days_left", "fieldtype": "Data", "width": 150},
        {"label": "IRN", "fieldname": "irn", "fieldtype": "Data", "width": 155},
    ]


def get_data(filters):
    pi_meta = frappe.get_meta("Purchase Invoice")
    has_rcm = pi_meta.has_field("is_reverse_charge")
    has_gstin = pi_meta.has_field("supplier_gstin")
    has_gst_cat = pi_meta.has_field("gst_category")
    irn_field = "irn" if pi_meta.has_field("irn") else ("custom_irn" if pi_meta.has_field("custom_irn") else None)

    params = {"rcmd_pat": "RCMD/%", "rcmi_pat": "RCMI/%"}
    conditions = [
        "pi.docstatus = 1",
        "COALESCE(NULLIF(pi.is_opening, ''), 'No') != 'Yes'",
    ]
    if has_rcm:
        conditions.append(
            "(COALESCE(pi.is_reverse_charge, 0) = 1 OR pi.name LIKE %(rcmd_pat)s OR pi.name LIKE %(rcmi_pat)s)"
        )
    else:
        conditions.append("(pi.name LIKE %(rcmd_pat)s OR pi.name LIKE %(rcmi_pat)s)")

    if filters.get("from_date"):
        conditions.append("pi.posting_date >= %(from_date)s")
        params["from_date"] = filters.from_date
    if filters.get("to_date"):
        conditions.append("pi.posting_date <= %(to_date)s")
        params["to_date"] = filters.to_date

    gstin_sel = "pi.supplier_gstin" if has_gstin else "s.gstin"
    gst_cat_sel = "pi.gst_category" if has_gst_cat else "s.gst_category"
    irn_sel = f"pi.{irn_field}" if irn_field else "''"

    invoices = frappe.db.sql(
        f"""
        SELECT
            pi.name,
            pi.supplier,
            COALESCE(NULLIF({gstin_sel}, ''), NULLIF(s.gstin, ''), '') AS gstin,
            COALESCE(NULLIF({gst_cat_sel}, ''), NULLIF(s.gst_category, ''), '') AS gst_category,
            pi.bill_no,
            pi.bill_date,
            pi.posting_date,
            pi.base_net_total,
            COALESCE({irn_sel}, '') AS irn
        FROM `tabPurchase Invoice` pi
        LEFT JOIN `tabSupplier` s ON s.name = pi.supplier
        WHERE {" AND ".join(conditions)}
        ORDER BY pi.posting_date ASC, pi.name ASC
        """,
        params,
        as_dict=True,
    )

    rows = []
    tot_taxable = tot_cgst = tot_sgst = tot_igst = tot_gst = 0.0

    for inv in invoices:
        receipt_date = get_receipt_date(inv.name, inv.posting_date) or inv.posting_date
        cgst, sgst, igst = get_rcm_gst_split(inv.name)
        total_gst = cgst + sgst + igst

        is_self_bill_series = inv.name.startswith("RCMD/") or inv.name.startswith("RCMI/")
        is_registered_indian = bool(inv.gstin) and inv.gst_category not in ("Unregistered", "Overseas")
        needs_self_bill = is_self_bill_series or (not is_registered_indian)

        if not needs_self_bill:
            self_bill_no = "Not Required"
            days_left = "Not Required"
        elif is_self_bill_series:
            self_bill_no = inv.name
            remaining = 30 - date_diff(getdate(inv.posting_date), getdate(receipt_date))
            days_left = f"Issued ({remaining}d left)" if remaining >= 0 else f"Issued ({abs(remaining)}d late)"
        else:
            self_bill_no = "Pending"
            remaining = 30 - date_diff(getdate(today()), getdate(receipt_date))
            days_left = f"{remaining} days left" if remaining >= 0 else f"Overdue ({abs(remaining)}d)"

        taxable = flt(inv.base_net_total)
        tot_taxable += taxable
        tot_cgst += cgst
        tot_sgst += sgst
        tot_igst += igst
        tot_gst += total_gst

        rows.append({
            "voucher_no": inv.name,
            "party": inv.supplier,
            "gstin": inv.gstin or (inv.gst_category or "Unregistered"),
            "supplier_bill_no": inv.bill_no or "",
            "self_bill_no": self_bill_no,
            "receipt_date": receipt_date,
            "taxable_value": taxable,
            "cgst": cgst,
            "sgst": sgst,
            "igst": igst,
            "total_rcm_gst": total_gst,
            "days_left": days_left,
            "irn": inv.irn or "",
        })

    if rows:
        rows.append({
            "voucher_no": "",
            "party": "Total",
            "gstin": "",
            "supplier_bill_no": f"{len(rows)} bill(s)",
            "self_bill_no": "",
            "receipt_date": None,
            "taxable_value": tot_taxable,
            "cgst": tot_cgst,
            "sgst": tot_sgst,
            "igst": tot_igst,
            "total_rcm_gst": tot_gst,
            "days_left": "",
            "irn": "",
            "is_total_row": 1,
        })

    return rows


def get_receipt_date(pi_name, fallback_date):
    pr_date = frappe.db.sql(
        """
        SELECT MIN(pr.posting_date)
        FROM `tabPurchase Invoice Item` pii
        INNER JOIN `tabPurchase Receipt` pr ON pr.name = pii.purchase_receipt
        WHERE pii.parent = %s AND pr.docstatus = 1
        """,
        (pi_name,),
    )
    if pr_date and pr_date[0][0]:
        return pr_date[0][0]
    return fallback_date


def get_rcm_gst_split(pi_name):
    tax_meta = frappe.get_meta("Purchase Taxes and Charges")
    gst_type_sel = "gst_tax_type" if tax_meta.has_field("gst_tax_type") else "''"

    taxes = frappe.db.sql(
        f"""
        SELECT account_head, add_deduct_tax, base_tax_amount, COALESCE({gst_type_sel}, '') AS gst_tax_type
        FROM `tabPurchase Taxes and Charges`
        WHERE parent = %s
        """,
        (pi_name,),
        as_dict=True,
    )

    # Prefer Deduct rows (RCM payable side) so Add+Deduct RCM templates are never double-counted
    deduct_rows = [t for t in taxes if (t.add_deduct_tax or "").lower() == "deduct"]
    target_rows = deduct_rows if deduct_rows else taxes

    cgst = sgst = igst = 0.0
    for t in target_rows:
        gtype = (t.gst_tax_type or "").lower()
        head = (t.account_head or "").lower()
        amt = abs(flt(t.base_tax_amount))
        if "cgst" in gtype or "cgst" in head:
            cgst += amt
        elif "sgst" in gtype or "sgst" in head or "utgst" in gtype or "utgst" in head:
            sgst += amt
        elif "igst" in gtype or "igst" in head:
            igst += amt
    return cgst, sgst, igst
