const MSV_API = "exe.exe.doctype.machine_service_visit.machine_service_visit";

frappe.ui.form.on("Machine Service Visit", {
    refresh(frm) {
        if (frm.doc.warranty_status === "Under Warranty") {
            frm.dashboard.set_headline(__("Under Warranty (12 months from dispatch) — Parts & Visit FREE"), "green");
        } else if (frm.doc.warranty_status === "Out of Warranty") {
            frm.dashboard.set_headline(__("Out of Warranty — Parts at selling rate + ₹1,500 visit charge + GST"), "orange");
        }

        if (frm.doc.docstatus === 1) {
            frm.add_custom_button(__("Process Stock / Draft Bill"), () => {
                frappe.call({
                    method: MSV_API + ".trigger_post_close_actions",
                    args: { visit_name: frm.doc.name },
                    callback(r) {
                        if (r.message) frappe.msgprint(r.message);
                        frm.reload_doc();
                    },
                });
            });
        }
    },

    serial_no(frm) {
        fetch_serial_info(frm);
    },

    visit_date(frm) {
        if (frm.doc.serial_no) fetch_serial_info(frm);
    },

    pincode(frm) {
        const pin = (frm.doc.pincode || "").trim();
        if (!pin) return;
        frappe.call({
            method: MSV_API + ".lookup_pincode",
            args: {
                pincode: pin,
                visit: frm.is_new() ? null : frm.doc.name,
            },
            callback(r) {
                const res = r.message || {};
                if (res.ok) {
                    frm.set_value("district", res.district);
                    frm.set_value("state", res.state);
                    frappe.show_alert({ message: __("Fetched {0}, {1}", [res.district, res.state]), indicator: "green" });
                } else {
                    frappe.show_alert({ message: res.message || __("PIN lookup failed; type manually."), indicator: "orange" });
                }
            },
        });
    },
});

frappe.ui.form.on("Machine Service Visit Part", {
    item_code(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (!row.item_code) return;
        frappe.call({
            method: MSV_API + ".get_part_defaults",
            args: { item_code: row.item_code },
            callback(r) {
                if (r.message) {
                    frappe.model.set_value(cdt, cdn, "warehouse", r.message.warehouse);
                    frappe.model.set_value(cdt, cdn, "rate", r.message.rate);
                    frappe.model.set_value(cdt, cdn, "amount", flt(row.qty) * flt(r.message.rate));
                }
            },
        });
    },
    qty(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        frappe.model.set_value(cdt, cdn, "amount", flt(row.qty) * flt(row.rate));
    },
    rate(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        frappe.model.set_value(cdt, cdn, "amount", flt(row.qty) * flt(row.rate));
    },
});

function fetch_serial_info(frm) {
    if (!frm.doc.serial_no) return;
    frappe.call({
        method: MSV_API + ".get_serial_details",
        args: {
            serial_no: frm.doc.serial_no,
            visit_date: frm.doc.visit_date,
        },
        callback(r) {
            const d = r.message || {};
            frm.set_value("machine_item", d.machine_item || "");
            frm.set_value("machine_name", d.machine_name || "");
            if (d.customer) frm.set_value("customer", d.customer);
            frm.set_value("sale_date", d.sale_date || "");
            frm.set_value("warranty_status", d.warranty_status || "");
        },
    });
}
