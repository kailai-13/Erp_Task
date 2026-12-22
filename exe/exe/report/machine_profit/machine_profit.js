frappe.query_reports["Machine Profit"] = {
    filters: [
        {
            fieldname: "from_date",
            label: __("From Date"),
            fieldtype: "Date",
            default: "2026-11-01",
        },
        {
            fieldname: "to_date",
            label: __("To Date"),
            fieldtype: "Date",
            default: "2026-11-30",
        },
        {
            fieldname: "customer",
            label: __("Customer"),
            fieldtype: "Link",
            options: "Customer",
        },
        {
            fieldname: "machine",
            label: __("Machine"),
            fieldtype: "Link",
            options: "Item",
            get_query() {
                return {
                    filters: {
                        name: ["in", ["FG-MIX-100", "FG-CNV-030"]],
                    },
                };
            },
        },
    ],
    formatter(value, row, column, data, default_formatter) {
        if (data && data.is_total_row) {
            if (column.fieldtype === "Link") {
                return `<b>${frappe.utils.escape_html(data[column.fieldname] || "")}</b>`;
            }
            const formatted = default_formatter(value, row, column, data);
            return `<b>${formatted}</b>`;
        }
        return default_formatter(value, row, column, data);
    },
};
