import requests
import frappe
from frappe.model.document import Document
from frappe.utils import add_months, flt, getdate, now_datetime

COMPANY = "Parasan Machineries Private Limited"
ABBR = "PMPL"


class MachineServiceVisit(Document):
    def validate(self):
        self.populate_machine_and_warranty()
        self.calculate_part_totals()

    def before_submit(self):
        if not (self.work_done or "").strip():
            frappe.throw("Please enter 'What Was Done' before closing the service visit.")
        self.populate_machine_and_warranty()

    def on_submit(self):
        self.process_closed_visit_actions()

    def populate_machine_and_warranty(self):
        if not self.serial_no:
            return
        details = get_serial_details(self.serial_no, self.visit_date)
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
            if not flt(row.rate):
                row.rate = get_selling_rate(row.item_code)
            row.amount = flt(row.qty) * flt(row.rate)

    def process_closed_visit_actions(self):
        created = []
        se_name = self.create_stock_issue_idempotent()
        if se_name:
            created.append(f"Stock Entry: {se_name}")
        si_name = self.create_draft_invoice_idempotent()
        if si_name:
            created.append(f"Draft Sales Invoice: {si_name}")
        return created

    def create_stock_issue_idempotent(self):
        if not self.parts_used:
            return None

        existing = frappe.db.get_value("Machine Service Visit", self.name, "stock_entry")
        if not existing and frappe.get_meta("Stock Entry").has_field("custom_service_visit"):
            existing = frappe.db.get_value(
                "Stock Entry",
                {"custom_service_visit": self.name, "docstatus": ["!=", 2]},
                "name",
            )
        if existing:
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
        se.remarks = f"Parts consumed in Machine Service Visit {self.name} ({self.serial_no})"

        for row in self.parts_used:
            se.append("items", {
                "item_code": row.item_code,
                "s_warehouse": row.warehouse or get_default_warehouse(row.item_code),
                "qty": flt(row.qty),
                "cost_center": f"Main - {ABBR}",
            })

        se.insert(ignore_permissions=True)
        se.submit()
        self.db_set("stock_entry", se.name)
        return se.name

    def create_draft_invoice_idempotent(self):
        if self.warranty_status != "Out of Warranty":
            return None

        existing = frappe.db.get_value("Machine Service Visit", self.name, "sales_invoice")
        if not existing and frappe.get_meta("Sales Invoice").has_field("custom_service_visit"):
            existing = frappe.db.get_value(
                "Sales Invoice",
                {"custom_service_visit": self.name, "docstatus": ["!=", 2]},
                "name",
            )
        if existing:
            if not self.sales_invoice:
                self.db_set("sales_invoice", existing)
            return None

        si = frappe.new_doc("Sales Invoice")
        si.customer = self.customer
        si.company = COMPANY
        si.set_posting_time = 1
        si.posting_date = self.visit_date
        si.update_stock = 0
        if frappe.get_meta("Sales Invoice").has_field("custom_service_visit"):
            si.custom_service_visit = self.name
        si.remarks = f"Out-of-warranty service bill for Visit {self.name} (Serial: {self.serial_no})"

        for row in self.parts_used:
            si.append("items", {
                "item_code": row.item_code,
                "qty": flt(row.qty),
                "rate": flt(row.rate) or get_selling_rate(row.item_code),
                "cost_center": f"Main - {ABBR}",
            })

        si.append("items", {
            "item_code": "SRV-VISIT",
            "qty": 1,
            "rate": 1500,
            "cost_center": f"Main - {ABBR}",
        })

        si.set_missing_values()
        if not si.taxes:
            cust_state = frappe.db.get_value("Address", si.customer_address, "gst_state") if si.customer_address else None
            tpl = f"Output GST In-state - {ABBR}" if cust_state == "Tamil Nadu" else f"Output GST Out-state - {ABBR}"
            if frappe.db.exists("Sales Taxes and Charges Template", tpl):
                si.taxes_and_charges = tpl
                si.set_taxes()

        si.calculate_taxes_and_totals()
        si.insert(ignore_permissions=True)
        self.db_set("sales_invoice", si.name)
        return si.name


@frappe.whitelist()
def get_serial_details(serial_no, visit_date=None):
    if not serial_no or not frappe.db.exists("Serial No", serial_no):
        return {}

    sn = frappe.get_doc("Serial No", serial_no)
    machine_item = sn.item_code
    machine_name = frappe.db.get_value("Item", machine_item, "item_name")

    date_col = (
        "sbb.posting_datetime"
        if frappe.db.has_column("Serial and Batch Bundle", "posting_datetime")
        else ("sbb.posting_date" if frappe.db.has_column("Serial and Batch Bundle", "posting_date") else "sbb.creation")
    )
    dispatch = frappe.db.sql(f"""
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
    """, (serial_no,), as_dict=True)

    customer = None
    sale_date = None
    if dispatch:
        row = dispatch[0]
        voucher = frappe.db.get_value(row.voucher_type, row.voucher_no, ["customer", "posting_date"], as_dict=True)
        if voucher:
            sale_date = voucher.posting_date
            customer = voucher.customer
    else:
        customer = sn.get("custom_legacy_customer")
        sale_date = sn.get("custom_legacy_sale_date")

    warranty_status = ""
    if sale_date and visit_date:
        expiry = add_months(getdate(sale_date), 12)
        warranty_status = "Under Warranty" if getdate(visit_date) <= getdate(expiry) else "Out of Warranty"

    return {
        "machine_item": machine_item,
        "machine_name": machine_name,
        "customer": customer,
        "sale_date": str(sale_date) if sale_date else None,
        "warranty_status": warranty_status,
    }


@frappe.whitelist()
def lookup_pincode(pincode, visit=None):
    pin = (pincode or "").strip()
    if len(pin) != 6 or not pin.isdigit():
        _log_pin_failure(visit, pin, "Invalid PIN", "PIN code must be 6 digits.")
        return {"ok": False, "message": "Invalid 6-digit PIN. Please enter District and State manually."}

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
        msg = payload[0].get("Message") if isinstance(payload, list) and payload else "No records found"
        _log_pin_failure(visit, pin, "Invalid PIN", f"India Post API returned: {msg}")
        return {"ok": False, "message": f"PIN not found ({msg}). Please type District and State manually."}
    except requests.Timeout as e:
        _log_pin_failure(visit, pin, "Timeout", str(e))
        return {"ok": False, "message": "India Post API timed out. Type District and State manually and save."}
    except Exception as e:
        _log_pin_failure(visit, pin, "API Down", str(e))
        return {"ok": False, "message": "Could not reach India Post API. Type District and State manually and save."}


def _log_pin_failure(visit, pincode, status, error_message):
    try:
        frappe.get_doc({
            "doctype": "PIN Lookup Log",
            "visit": visit if (visit and frappe.db.exists("Machine Service Visit", visit)) else None,
            "pincode": pincode,
            "status": status,
            "timestamp": now_datetime(),
            "error_message": (error_message or "")[:500],
        }).insert(ignore_permissions=True)
        frappe.db.commit()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "PIN Lookup Log Insert Failed")


@frappe.whitelist()
def trigger_post_close_actions(visit_name):
    doc = frappe.get_doc("Machine Service Visit", visit_name)
    if doc.docstatus != 1:
        frappe.throw("Visit must be Closed before generating Stock Entry or Draft Invoice.")
    created = doc.process_closed_visit_actions()
    if not created:
        return "Already processed — stock and invoice were NOT duplicated."
    return "Created: " + ", ".join(created)


@frappe.whitelist()
def get_part_defaults(item_code):
    return {
        "warehouse": get_default_warehouse(item_code),
        "rate": get_selling_rate(item_code),
    }


def get_default_warehouse(item_code):
    return frappe.db.get_value(
        "Item Default",
        {"parent": item_code, "company": COMPANY},
        "default_warehouse",
    ) or f"Finished Goods Store - {ABBR}"


def get_selling_rate(item_code):
    return flt(
        frappe.db.get_value(
            "Item Price",
            {"item_code": item_code, "price_list": "Standard Selling", "selling": 1},
            "price_list_rate",
        )
    )
