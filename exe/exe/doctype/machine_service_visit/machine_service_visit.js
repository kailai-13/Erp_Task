const MSV_API = "exe.exe.doctype.machine_service_visit.machine_service_visit";
const MSV_COMPANY = "Parasan Machineries Private Limited";
const PIN_REGEX = /^\d{6}$/;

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
        if (frm.is_new() && frm.doc.amended_from) {
            if (frm.doc.stock_entry) frm.set_value("stock_entry", "");
            if (frm.doc.sales_invoice) frm.set_value("sales_invoice", "");
        }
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

        if (frm.doc.docstatus === 0) {
            bind_pincode_handlers(frm);
        }

      if (frm.doc.docstatus === 1) {
            if (frm.doc.stock_entry) {
                frm.add_custom_button(__("Go to Stock Entry"), () => {
                    frappe.set_route("Form", "Stock Entry", frm.doc.stock_entry);
                });
            }

            if (frm.doc.sales_invoice) {
                frm.add_custom_button(__("Go to Draft Bill"), () => {
                    frappe.set_route("Form", "Sales Invoice", frm.doc.sales_invoice);
                });
            }

            // Fallback: only show Process button if a required entry wasn't created
            const needs_stock =
                (frm.doc.parts_used || []).length > 0 && !frm.doc.stock_entry;
            const needs_invoice =
                frm.doc.warranty_status === "Out of Warranty" && !frm.doc.sales_invoice;

            if (needs_stock || needs_invoice) {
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
        }
    },

    async serial_no(frm) {
        await fetch_serial_info(frm);
    },

    async customer(frm) {
        await fetch_customer_address(frm);
    },

    async visit_date(frm) {
        if (frm.doc.serial_no) {
            await fetch_serial_info(frm);
        }
    },

    async pincode(frm) {
        const pin = (frm.doc.pincode || "").trim();
        if (!pin) {
            frm._last_pin_lookup = null;
            await frm.set_value("district", "");
            await frm.set_value("state", "");
            return;
        }
        if (!PIN_REGEX.test(pin)) {
            frm._last_pin_lookup = null;
            return;
        }
        await run_pincode_lookup(frm, pin);
    },
});

frappe.ui.form.on("Machine Service Visit Part", {
    async item_code(frm, cdt, cdn) {
        const row = locals[cdt] && locals[cdt][cdn];
        if (!row) return;

        if (!row.item_code) {
            await frappe.model.set_value(cdt, cdn, "item_name", "");
            await frappe.model.set_value(cdt, cdn, "warehouse", "");
            await frappe.model.set_value(cdt, cdn, "rate", 0);
            await frappe.model.set_value(cdt, cdn, "amount", 0);
            return;
        }

        const item_code = row.item_code;
        const [part_res, item_res] = await Promise.allSettled([
            frappe.call({
                method: MSV_API + ".get_part_defaults",
                args: { item_code },
            }),
            frappe.db.get_value("Item", item_code, "item_name"),
        ]);

        if (part_res.status === "rejected") {
            console.error("Failed to fetch part defaults:", part_res.reason);
        }

        const current_row = locals[cdt] && locals[cdt][cdn];
        if (!current_row || current_row.item_code !== item_code) return;

        const defaults =
            part_res.status === "fulfilled" && part_res.value && part_res.value.message
                ? part_res.value.message
                : {};
        const fetched_name =
            item_res.status === "fulfilled" &&
            item_res.value &&
            item_res.value.message &&
            item_res.value.message.item_name;

        const item_name = defaults.item_name || fetched_name || item_code;
        const rate = flt(defaults.rate, 2);
        const qty = flt(current_row.qty, 3);

        await frappe.model.set_value(cdt, cdn, "item_name", item_name);
        if (defaults.warehouse) {
            await frappe.model.set_value(cdt, cdn, "warehouse", defaults.warehouse);
        }
        await frappe.model.set_value(cdt, cdn, "rate", rate);
        await frappe.model.set_value(cdt, cdn, "amount", flt(qty * rate, 2));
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
function bind_pincode_handlers(frm) {
    const $input = frm.fields_dict.pincode && frm.fields_dict.pincode.$input;
    if (!$input) return;

    $input
        .off("input.msv_pin blur.msv_pin")
        .on("input.msv_pin", async function () {
            const pin = ($(this).val() || "").trim();
            if (!PIN_REGEX.test(pin)) {
                frm._last_pin_lookup = null;
                return;
            }
            await run_pincode_lookup(frm, pin);
        })
        .on("blur.msv_pin", async function () {
            const pin = ($(this).val() || "").trim();
            if (!pin) {
                frm._last_pin_lookup = null;
                await frm.set_value("district", "");
                await frm.set_value("state", "");
                return;
            }
            if (!PIN_REGEX.test(pin)) {
                await frm.set_value("district", "");
                await frm.set_value("state", "");
                frappe.show_alert({
                    message: __("Please enter a valid 6-digit PIN code."),
                    indicator: "orange",
                });
                return;
            }
            await run_pincode_lookup(frm, pin);
        });
}

async function run_pincode_lookup(frm, pin) {
    if (!PIN_REGEX.test(pin) || frm._last_pin_lookup === pin) return;
    frm._last_pin_lookup = pin;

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
            await frm.set_value("district", res.district || "");
            await frm.set_value("state", res.state || "");
            frappe.show_alert({
                message: __("Fetched {0}, {1}", [res.district, res.state]),
                indicator: "green",
            });
        } else {
            await frm.set_value("district", "");
            await frm.set_value("state", "");
            frappe.show_alert({
                message: res.message || __("PIN lookup failed; type manually."),
                indicator: "orange",
            });
        }
    } catch (err) {
        frm._last_pin_lookup = null;
        frappe.show_alert({
            message: __("Could not look up PIN code; type District and State manually."),
            indicator: "orange",
        });
        console.error("PIN lookup error:", err);
    }
}

async function fetch_customer_address(frm) {
    const requested_customer = frm.doc.customer;
    frm._last_pin_lookup = null;

    if (!requested_customer) {
        await frm.set_value("site_address", "");
        await frm.set_value("pincode", "");
        await frm.set_value("district", "");
        await frm.set_value("state", "");
        return;
    }

    try {
        let addr = null;
        const fields = [
            "address_line1",
            "address_line2",
            "city",
            "state",
            "pincode",
            "country",
        ];

        const cust_res = await frappe.db.get_value(
            "Customer",
            requested_customer,
            "customer_primary_address"
        );
        const primary_addr_name =
            cust_res && cust_res.message && cust_res.message.customer_primary_address;

        if (primary_addr_name) {
            const addr_res = await frappe.db.get_value("Address", primary_addr_name, fields);
            addr = addr_res && addr_res.message;
        } else {
            const list = await frappe.db.get_list("Address", {
                fields,
                filters: [
                    ["Dynamic Link", "link_doctype", "=", "Customer"],
                    ["Dynamic Link", "link_name", "=", requested_customer],
                ],
                order_by: "is_primary_address desc, creation asc",
                limit: 1,
            });
            addr = Array.isArray(list) && list.length ? list[0] : null;
        }

        if (frm.doc.customer !== requested_customer) return;

        await frm.set_value("district", "");
        await frm.set_value("state", "");

        if (!addr) {
            await frm.set_value("site_address", "");
            await frm.set_value("pincode", "");
            return;
        }

        const city_state_pin = [addr.city, addr.state, addr.pincode]
            .filter(Boolean)
            .join(", ");
        const full_address = [
            addr.address_line1,
            addr.address_line2,
            city_state_pin,
            addr.country,
        ]
            .filter(Boolean)
            .join("\n");

        const pin = (addr.pincode || "").trim();

        await frm.set_value("site_address", full_address);
        await frm.set_value("pincode", pin);

        if (PIN_REGEX.test(pin)) {
            await run_pincode_lookup(frm, pin);
        }
    } catch (err) {
        console.error("Failed to fetch customer address:", err);
    }
}

async function fetch_serial_info(frm, update_customer = true) {
    const requested_serial = frm.doc.serial_no;

    if (!requested_serial) {
        await frm.set_value("machine_item", "");
        await frm.set_value("machine_name", "");
        await frm.set_value("sale_date", "");
        await frm.set_value("warranty_status", "");
        if (update_customer) {
            await frm.set_value("customer", "");
        }
        return;
    }

    try {
        const r = await frappe.call({
            method: MSV_API + ".get_serial_details",
            args: {
                serial_no: requested_serial,
                visit_date: frm.doc.visit_date,
            },
        });
        if (frm.doc.serial_no !== requested_serial) return;

        const d = (r && r.message) || {};
        await frm.set_value("machine_item", d.machine_item || "");
        await frm.set_value("machine_name", d.machine_name || "");
        await frm.set_value("sale_date", d.sale_date || "");
        await frm.set_value("warranty_status", d.warranty_status || "");

        if (update_customer) {
            await frm.set_value("customer", d.customer || "");
        }
    } catch (err) {
        console.error("Failed to fetch serial details:", err);
    }
}