const MSV_API = "exe.exe.doctype.machine_service_visit.machine_service_visit";
const MSV_COMPANY = "Parasan Machineries Private Limited";

frappe.ui.form.on("Machine Service Visit", {
    setup(frm) {
        frm.set_query("warehouse", "parts_used", () => ({
            filters: {
                company: MSV_COMPANY,
                is_group: 0,
            },
        }));
        frm.set_query("serial_no", () => ({
            filters: {
                company: MSV_COMPANY,
            },
        }));
    },

    refresh(frm) {
        if (frm.doc.warranty_status === "Under Warranty") {
            frm.dashboard.set_headline(
                __("Under Warranty (12 months from dispatch) — Parts & Visit FREE"),
                "green"
            );
        } else if (frm.doc.warranty_status === "Out of Warranty") {
            frm.dashboard.set_headline(
                __("Out of Warranty — Parts at selling rate + ₹1,500 visit charge + GST"),
                "orange"
            );
        }

        if (frm.doc.docstatus === 1) {
            frm.add_custom_button(__("Process Stock / Draft Bill"), async () => {
                try {
                    const r = await frappe.call({
                        method: MSV_API + ".trigger_post_close_actions",
                        args: { visit_name: frm.doc.name },
                    });
                    if (r && r.message) {
                        frappe.msgprint(__(r.message));
                    }
                    await frm.reload_doc();
                } catch (err) {
                    console.error("Failed to process post-close actions:", err);
                }
            });
        }
    },

    async serial_no(frm) {
        await fetch_serial_info(frm);
    },

    async visit_date(frm) {
        if (frm.doc.serial_no) {
            await fetch_serial_info(frm);
        }
    },

    async pincode(frm) {
        const pin = (frm.doc.pincode || "").trim();
        if (!pin) return;
        try {
            const r = await frappe.call({
                method: MSV_API + ".lookup_pincode",
                args: {
                    pincode: pin,
                    visit: frm.is_new() ? null : frm.doc.name,
                },
            });
            const res = (r && r.message) || {};
            if (res.ok) {
                await frm.set_value("district", res.district);
                await frm.set_value("state", res.state);
                frappe.show_alert({
                    message: __("Fetched {0}, {1}", [res.district, res.state]),
                    indicator: "green",
                });
            } else {
                frappe.show_alert({
                    message: res.message || __("PIN lookup failed; type manually."),
                    indicator: "orange",
                });
            }
        } catch (err) {
            frappe.show_alert({
                message: __("Could not look up PIN code; type District and State manually."),
                indicator: "orange",
            });
            console.error("PIN lookup error:", err);
        }
    },
});

frappe.ui.form.on("Machine Service Visit Part", {
    async item_code(frm, cdt, cdn) {
        const row = locals[cdt] && locals[cdt][cdn];
        if (!row || !row.item_code) return;
        try {
            const r = await frappe.call({
                method: MSV_API + ".get_part_defaults",
                args: { item_code: row.item_code },
            });
            const current_row = locals[cdt] && locals[cdt][cdn];
            if (!current_row || !r || !r.message) return;
            const rate = flt(r.message.rate, 2);
            const qty = flt(current_row.qty, 3);
            await frappe.model.set_value(cdt, cdn, "warehouse", r.message.warehouse);
            await frappe.model.set_value(cdt, cdn, "rate", rate);
            await frappe.model.set_value(cdt, cdn, "amount", flt(qty * rate, 2));
        } catch (err) {
            console.error("Failed to fetch part defaults:", err);
        }
    },

    qty(frm, cdt, cdn) {
        const row = locals[cdt] && locals[cdt][cdn];
        if (!row) return;
        frappe.model.set_value(
            cdt,
            cdn,
            "amount",
            flt(flt(row.qty, 3) * flt(row.rate, 2), 2)
        );
    },

    rate(frm, cdt, cdn) {
        const row = locals[cdt] && locals[cdt][cdn];
        if (!row) return;
        frappe.model.set_value(
            cdt,
            cdn,
            "amount",
            flt(flt(row.qty, 3) * flt(row.rate, 2), 2)
        );
    },
});

async function fetch_serial_info(frm) {
    if (!frm.doc.serial_no) return;
    try {
        const r = await frappe.call({
            method: MSV_API + ".get_serial_details",
            args: {
                serial_no: frm.doc.serial_no,
                visit_date: frm.doc.visit_date,
            },
        });
        const d = (r && r.message) || {};
        await frm.set_value("machine_item", d.machine_item || "");
        await frm.set_value("machine_name", d.machine_name || "");
        if (d.customer) {
            await frm.set_value("customer", d.customer);
        }
        await frm.set_value("sale_date", d.sale_date || "");
        await frm.set_value("warranty_status", d.warranty_status || "");
    } catch (err) {
        console.error("Failed to fetch serial details:", err);
    }
}
