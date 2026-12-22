import frappe
from frappe import _
from frappe.utils import flt

PO_DIRECTOR_LIMIT = 100000.0
MAX_QUOTE_DISCOUNT_PCT = 5.0
TOLERANCE = 0.0001
DIRECTOR_ROLE = "Parasan Director"


def _has_director_role(user=None):
    user = user or frappe.session.user
    return DIRECTOR_ROLE in frappe.get_roles(user)


def validate_po_approval(doc, method=None):
    total_inr = flt(doc.base_grand_total, 2)
    if total_inr > PO_DIRECTOR_LIMIT and not _has_director_role():
        frappe.throw(
            _(
                "Purchase Order total ({0} incl. GST) exceeds ₹1,00,000. Director approval ({1}) is required before submitting."
            ).format(frappe.utils.fmt_money(total_inr, currency="INR"), DIRECTOR_ROLE),
            title=_("Director Approval Required"),
        )


def _get_standard_selling_inr(item_code):
    if not item_code:
        return 0.0
    row = frappe.db.get_value(
        "Item Price",
        {"item_code": item_code, "price_list": "Standard Selling", "selling": 1},
        ["price_list_rate", "currency"],
        as_dict=True,
        order_by="valid_from desc, modified desc",
    )
    if not row:
        return 0.0
    rate = flt(row.price_list_rate, 2)
    if (row.currency or "INR") == "INR":
        return rate
    exch = flt(
        frappe.db.get_value(
            "Currency Exchange",
            {"from_currency": row.currency, "to_currency": "INR"},
            "exchange_rate",
            order_by="date desc",
        ),
        6,
    )
    return flt(rate * exch, 2) if exch else 0.0


def evaluate_quotation_discount(doc):
    """Return (needs_approval: bool, max_discount_pct: float)."""
    conv = flt(doc.conversion_rate, 6) or 1.0
    max_disc = max(0.0, flt(doc.additional_discount_percentage, 4))
    needs_approval = max_disc > (MAX_QUOTE_DISCOUNT_PCT + TOLERANCE)

    ref_total_inr = 0.0
    eff_total_inr = 0.0

    for row in doc.items or []:
        qty = flt(row.qty, 3)
        if qty <= 0:
            continue

        row_disc = flt(row.discount_percentage, 4)
        if row_disc > max_disc:
            max_disc = row_disc
        if row_disc > (MAX_QUOTE_DISCOUNT_PCT + TOLERANCE):
            needs_approval = True

        list_inr = flt(row.base_price_list_rate, 2) or flt(
            flt(row.price_list_rate, 2) * conv, 2
        )
        std_inr = _get_standard_selling_inr(row.item_code)
        ref_unit_inr = max(list_inr, std_inr)

        eff_unit_inr = flt(row.base_net_rate, 2) or (
            flt(row.base_rate, 2)
            if row.base_rate is not None
            else flt(flt(row.rate, 2) * conv, 2)
        )
        if ref_unit_inr > 0:
            implied_disc = flt(((ref_unit_inr - eff_unit_inr) / ref_unit_inr) * 100.0, 4)
            if implied_disc > max_disc:
                max_disc = implied_disc
            if eff_unit_inr < flt(ref_unit_inr * 0.95 - 0.01, 2):
                needs_approval = True
            ref_total_inr = flt(ref_total_inr + ref_unit_inr * qty, 2)
            eff_total_inr = flt(eff_total_inr + eff_unit_inr * qty, 2)

    if ref_total_inr > 0:
        header_disc_inr = flt(doc.base_discount_amount, 2)
        effective_after_header = (
            min(eff_total_inr, flt(doc.base_net_total, 2))
            if flt(doc.base_net_total, 2) > 0 and header_disc_inr > 0
            else (
                flt(eff_total_inr - header_disc_inr, 2)
                if header_disc_inr > 0
                else eff_total_inr
            )
        )
        overall_disc = flt(
            ((ref_total_inr - effective_after_header) / ref_total_inr) * 100.0, 4
        )
        if overall_disc > max_disc:
            max_disc = overall_disc
        if effective_after_header < flt(ref_total_inr * 0.95 - 0.01, 2):
            needs_approval = True

    return needs_approval, flt(max(0.0, max_disc), 2)


def validate_quotation_discount(doc, method=None):
    needs_approval, max_disc = evaluate_quotation_discount(doc)
    if doc.meta.has_field("custom_needs_director_approval"):
        doc.custom_needs_director_approval = 1 if needs_approval else 0
    if doc.meta.has_field("custom_max_discount_pct"):
        doc.custom_max_discount_pct = max_disc


def validate_quotation_submit(doc, method=None):
    needs_approval, max_disc = evaluate_quotation_discount(doc)
    if needs_approval and not _has_director_role():
        frappe.throw(
            _(
                "Quotation discount ({0:.2f}%) exceeds 5% of selling price. Director approval ({1}) is required before submitting."
            ).format(max_disc, DIRECTOR_ROLE),
            title=_("Director Approval Required"),
        )


def block_unapproved_quotation_print(doc, method=None, settings=None):
    if doc.docstatus == 1:
        return
    needs_approval, max_disc = evaluate_quotation_discount(doc)
    flagged = bool(doc.get("custom_needs_director_approval")) or needs_approval
    if flagged:
        frappe.throw(
            _(
                "Printing is blocked: this Quotation has a discount ({0:.2f}%) above 5%. It must be approved by {1} before printing."
            ).format(max_disc, DIRECTOR_ROLE),
            title=_("Print Blocked — Pending Director Approval"),
        )
