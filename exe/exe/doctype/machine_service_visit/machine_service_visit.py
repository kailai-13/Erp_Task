import requests
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_months, flt, getdate, now_datetime

COMPANY = "Parasan Machineries Private Limited"
ABBR = "PMPL"
CLOSE_ROLES = ("System Manager", "Parasan Director", "Accounts Manager")
CANCEL_ROLES = ("System Manager", "Parasan Director")


def _assert_roles(allowed_roles, message=None):
    if not any(r in frappe.get_roles() for r in allowed_roles):
        frappe.throw(
            message or _("You do not have permission to perform this action."),
            frappe.PermissionError,
        )


def _assert_visit_editor():
    if not (
        frappe.has_permission("Machine Service Visit", "create")
        or frappe.has_permission("Machine Service Visit", "write")
    ):
        frappe.throw(
            _("You do not have permission to edit Machine Service Visits."),
            frappe.PermissionError,
        )


class MachineServiceVisit(Document):
    ignore_linked_doctypes = ("PIN Lookup Log",)

    def validate(self):
        if self.is_new() and self.amended_from:
            self.stock_entry = None
            self.sales_invoice = None
        self.populate_machine_and_warranty()
        self.calculate_part_totals()

    def before_submit(self):
        _assert_roles(
            CLOSE_ROLES,
            _("Only the Director or Accounts Manager can close a service visit."),
        )
        if not (self.work_done or "").strip():
            frappe.throw(
                _("Please enter 'What Was Done' before closing the service visit.")
            )
        self.populate_machine_and_warranty()

    def on_submit(self):
        self.process_closed_visit_actions()

    def before_cancel(self):
        _assert_roles(
            CANCEL_ROLES,
            _("Only the Director or System Manager can cancel a closed service visit."),
        )
        si_name = self._find_linked_sales_invoice()
        if si_name and frappe.db.get_value("Sales Invoice", si_name, "docstatus") == 1:
            frappe.throw(
                _(
                    "Cannot cancel this visit because Sales Invoice {0} is already submitted. Cancel the Sales Invoice first."
                ).format(si_name),
                title=_("Linked Invoice Submitted"),
            )

    def on_cancel(self):
        # 1. Reverse submitted Material Issue Stock Entry
        se_name = self._find_linked_stock_entry()
        if se_name and frappe.db.get_value("Stock Entry", se_name, "docstatus") == 1:
            se = frappe.get_doc("Stock Entry", se_name)
            if not frappe.has_permission("Stock Entry", "cancel", se):
                # Narrowly scoped post-role-check bypass so Director/Accounts can reverse auto-issued stock
                se.flags.ignore_permissions = True
            se.cancel()

        # 2. Remove unsubmitted Draft Sales Invoice & clear link so no dangling bill remains
        si_name = self._find_linked_sales_invoice()
        if si_name and frappe.db.get_value("Sales Invoice", si_name, "docstatus") == 0:
            self.db_set("sales_invoice", None)
            bypass_del = not frappe.has_permission("Sales Invoice", "delete")
            frappe.delete_doc("Sales Invoice", si_name, ignore_permissions=bypass_del)

    def _find_linked_stock_entry(self):
        se_name = self.stock_entry or frappe.db.get_value(
            "Machine Service Visit", self.name, "stock_entry"
        )
        if se_name and frappe.db.exists("Stock Entry", se_name):
            return se_name
        if frappe.get_meta("Stock Entry").has_field("custom_service_visit"):
            return frappe.db.get_value(
                "Stock Entry",
                {"custom_service_visit": self.name, "docstatus": ["!=", 2]},
                "name",
            )
        return None

    def _find_linked_sales_invoice(self):
        si_name = self.sales_invoice or frappe.db.get_value(
            "Machine Service Visit", self.name, "sales_invoice"
        )
        if si_name and frappe.db.exists("Sales Invoice", si_name):
            return si_name
        if frappe.get_meta("Sales Invoice").has_field("custom_service_visit"):
            return frappe.db.get_value(
                "Sales Invoice",
                {"custom_service_visit": self.name, "docstatus": ["!=", 2]},
                "name",
            )
        return None

    def populate_machine_and_warranty(self):
        if not self.serial_no:
            return
        details = _fetch_serial_details(self.serial_no, self.visit_date)
        self.machine_item = details.get("machine_item")
        self.machine_name = details.get("machine_name")
        if not self.customer and details.get("customer"):
            self.customer = details.get("customer")
        if details.get("sale_date"):
            self.sale_date = details.get("sale_date")
        if details.get("warranty_status"):
            self.warranty_status = details.get("warranty_status")

    def calculate_part_totals(self):
        for row in self.parts_used:
            if not row.warehouse:
                row.warehouse = get_default_warehouse(row.item_code)
            if not flt(row.rate, 2):
                row.rate = get_selling_rate(row.item_code)
            row.qty = flt(row.qty, 3)
            row.rate = flt(row.rate, 2)
            row.amount = flt(row.qty * row.rate, 2)

    def process_closed_visit_actions(self):
        created = []
        se_name = self.create_stock_issue_idempotent()
        if se_name:
            created.append(_("Stock Entry: {0}").format(se_name))
        si_name = self.create_draft_invoice_idempotent()
        if si_name:
            created.append(_("Draft Sales Invoice: {0}").format(si_name))
        return created
    def before_insert(self):
        if self.amended_from:
            self.stock_entry = None
            self.sales_invoice = None

    def create_stock_issue_idempotent(self):
        if not self.parts_used:
            return None

        existing = self._find_linked_stock_entry()
        if existing and frappe.db.get_value("Stock Entry", existing, "docstatus") != 2:
            if not self.stock_entry:
                self.db_set("stock_entry", existing)
            return None

        se = frappe.new_doc("Stock Entry")
        se.stock_entry_type = "Material Issue"
        se.company = COMPANY
        se.set_posting_time = 1
        se.posting_date = self.visit_date
        se.posting_time = "18:00:00"
        if frappe.get_meta("Stock Entry").has_field("custom_service_visit"):
            se.custom_service_visit = self.name
        se.remarks = _(
            "Parts consumed in Machine Service Visit {0} ({1})"
        ).format(self.name, self.serial_no)

        for row in self.parts_used:
            se.append(
                "items",
                {
                    "item_code": row.item_code,
                    "s_warehouse": row.warehouse or get_default_warehouse(row.item_code),
                    "qty": flt(row.qty, 3),
                    "cost_center": f"Main - {ABBR}",
                },
            )

        if not (
            frappe.has_permission("Stock Entry", "create")
            and frappe.has_permission("Stock Entry", "submit")
        ):
            # Narrowly scoped bypass after CLOSE_ROLES check; avoids granting global Stock Entry rights
            se.flags.ignore_permissions = True
        se.insert()
        se.submit()
        self.db_set("stock_entry", se.name)
        return se.name

    def create_draft_invoice_idempotent(self):
        if self.warranty_status != "Out of Warranty":
            return None

        existing = self._find_linked_sales_invoice()
        if existing and frappe.db.get_value("Sales Invoice", existing, "docstatus") not in (None, 2):
            if not self.sales_invoice:
                self.db_set("sales_invoice", existing)
            return None

        si = frappe.new_doc("Sales Invoice")
        si.naming_series = "26-27/.####"
        si.customer = self.customer
        si.company = COMPANY
        si.set_posting_time = 1
        si.posting_date = self.visit_date
        si.update_stock = 0
        if frappe.get_meta("Sales Invoice").has_field("custom_service_visit"):
            si.custom_service_visit = self.name
        si.remarks = _(
            "Out-of-warranty service bill for Visit {0} (Serial: {1})"
        ).format(self.name, self.serial_no)

        for row in self.parts_used:
            si.append(
                "items",
                {
                    "item_code": row.item_code,
                    "qty": flt(row.qty, 3),
                    "rate": flt(row.rate, 2) or get_selling_rate(row.item_code),
                    "cost_center": f"Main - {ABBR}",
                },
            )

        si.append(
            "items",
            {
                "item_code": "SRV-VISIT",
                "qty": 1,
                "rate": 1500.0,
                "cost_center": f"Main - {ABBR}",
            },
        )

        si.set_missing_values()
        if not si.taxes:
            cust_state = (
                frappe.db.get_value("Address", si.customer_address, "gst_state")
                if si.customer_address
                else None
            )
            tpl = (
                f"Output GST In-state - {ABBR}"
                if cust_state == "Tamil Nadu"
                else f"Output GST Out-state - {ABBR}"
            )
            if frappe.db.exists("Sales Taxes and Charges Template", tpl):
                si.taxes_and_charges = tpl
                si.set_taxes()

        si.calculate_taxes_and_totals()
        if not frappe.has_permission("Sales Invoice", "create"):
            si.flags.ignore_permissions = True
        si.insert()
        self.db_set("sales_invoice", si.name)
        return si.name


def _fetch_serial_details(serial_no, visit_date=None):
    if not serial_no or not frappe.db.exists("Serial No", serial_no):
        return {}

    sn = frappe.get_doc("Serial No", serial_no)
    machine_item = sn.item_code
    machine_name = frappe.db.get_value("Item", machine_item, "item_name")

    # ERPNext v16 replaced sbb.posting_date with sbb.posting_datetime
    date_col = (
        "sbb.posting_datetime"
        if frappe.db.has_column("Serial and Batch Bundle", "posting_datetime")
        else (
            "sbb.posting_date"
            if frappe.db.has_column("Serial and Batch Bundle", "posting_date")
            else "sbb.creation"
        )
    )
    dispatch = frappe.db.sql(
        f"""
        SELECT sbb.voucher_type, sbb.voucher_no
        FROM `tabSerial and Batch Entry` sbe
        INNER JOIN `tabSerial and Batch Bundle` sbb ON sbb.name = sbe.parent
        WHERE sbe.serial_no = %s
          AND sbb.docstatus = 1
          AND sbb.type_of_transaction = 'Outward'
          AND sbb.voucher_type IN ('Delivery Note', 'Sales Invoice')
        ORDER BY CASE WHEN sbb.voucher_type = 'Delivery Note' THEN 0 ELSE 1 END,
                 {date_col} DESC
        LIMIT 1
        """,
        (serial_no,),
        as_dict=True,
    )

    customer = None
    sale_date = None
    if dispatch:
        row = dispatch[0]
        voucher = frappe.db.get_value(
            row.voucher_type,
            row.voucher_no,
            ["customer", "posting_date"],
            as_dict=True,
        )
        if voucher:
            sale_date = voucher.posting_date
            customer = voucher.customer
    else:
        customer = sn.get("custom_legacy_customer")
        sale_date = sn.get("custom_legacy_sale_date")

    warranty_status = ""
    if sale_date and visit_date:
        expiry = add_months(getdate(sale_date), 12)
        warranty_status = (
            "Under Warranty" if getdate(visit_date) <= getdate(expiry) else "Out of Warranty"
        )

    return {
        "machine_item": machine_item,
        "machine_name": machine_name,
        "customer": customer,
        "sale_date": str(sale_date) if sale_date else None,
        "warranty_status": warranty_status,
    }


@frappe.whitelist()
def get_serial_details(serial_no, visit_date=None):
    if not (
        frappe.has_permission("Machine Service Visit", "read")
        or frappe.has_permission("Serial No", "read")
    ):
        frappe.throw(
            _("You do not have permission to read serial details."),
            frappe.PermissionError,
        )
    return _fetch_serial_details(serial_no, visit_date)


@frappe.whitelist()
def lookup_pincode(pincode, visit=None):
    _assert_visit_editor()
    pin = (pincode or "").strip()
    if len(pin) != 6 or not pin.isdigit():
        _log_pin_failure(visit, pin, "Invalid PIN", "PIN code must be 6 digits.")
        return {
            "ok": False,
            "message": _("Invalid 6-digit PIN. Please enter District and State manually."),
        }

    try:
        resp = requests.get(
            f"https://api.postalpincode.in/pincode/{pin}",
            timeout=6,
            headers={"User-Agent": "Parasan-ERPNext/1.0"},
        )
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, list) and payload and payload[0].get("Status") == "Success":
            offices = payload[0].get("PostOffice") or []
            if offices:
                return {
                    "ok": True,
                    "district": offices[0].get("District") or "",
                    "state": offices[0].get("State") or "",
                }
        msg = (
            payload[0].get("Message")
            if isinstance(payload, list) and payload
            else "No records found"
        )
        _log_pin_failure(visit, pin, "Invalid PIN", f"India Post API returned: {msg}")
        return {
            "ok": False,
            "message": _(
                "PIN not found ({0}). Please type District and State manually."
            ).format(msg),
        }
    except requests.Timeout as e:
        _log_pin_failure(visit, pin, "Timeout", str(e))
        return {
            "ok": False,
            "message": _(
                "India Post API timed out. Type District and State manually and save."
            ),
        }
    except Exception as e:
        _log_pin_failure(visit, pin, "API Down", str(e))
        return {
            "ok": False,
            "message": _(
                "Could not reach India Post API. Type District and State manually and save."
            ),
        }


def _log_pin_failure(visit, pincode, status, error_message):
    if not frappe.has_permission("PIN Lookup Log", "create"):
        return
    try:
        frappe.get_doc(
            {
                "doctype": "PIN Lookup Log",
                "visit": (
                    visit
                    if (visit and frappe.db.exists("Machine Service Visit", visit))
                    else None
                ),
                "pincode": pincode,
                "status": status,
                "timestamp": now_datetime(),
                "error_message": (error_message or "")[:500],
            }
        ).insert()
        # Documented exception: commit outside document hooks so failed lookups persist even if form is unsaved
        frappe.db.commit()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "PIN Lookup Log Insert Failed")


@frappe.whitelist()
def trigger_post_close_actions(visit_name):
    _assert_roles(
        CLOSE_ROLES,
        _("Only the Director or Accounts Manager can process a closed visit."),
    )
    doc = frappe.get_doc("Machine Service Visit", visit_name)
    doc.check_permission("submit")
    if doc.docstatus != 1:
        frappe.throw(
            _("Visit must be Closed before generating Stock Entry or Draft Invoice.")
        )
    created = doc.process_closed_visit_actions()
    if not created:
        return _("Already processed — stock and invoice were not duplicated.")
    return _("Created: {0}").format(", ".join(created))


@frappe.whitelist()
def get_part_defaults(item_code):
    # Requires create/write on visit so read-only Stock Users (Fathima) cannot query selling rates
    _assert_visit_editor()
    return {
        "warehouse": get_default_warehouse(item_code),
        "rate": get_selling_rate(item_code),
    }


def get_default_warehouse(item_code):
    return (
        frappe.db.get_value(
            "Item Default",
            {"parent": item_code, "company": COMPANY},
            "default_warehouse",
        )
        or f"Finished Goods Store - {ABBR}"
    )


def get_selling_rate(item_code):
    return flt(
        frappe.db.get_value(
            "Item Price",
            {"item_code": item_code, "price_list": "Standard Selling", "selling": 1},
            "price_list_rate",
        ),
        2,
    )
