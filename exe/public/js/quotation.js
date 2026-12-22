frappe.ui.form.on("Quotation", {
    setup(frm) {
        frm._parasan_print_lock_ready = true;
    },
    refresh(frm) {
        toggle_quotation_print_lock(frm);
    },
    custom_needs_director_approval(frm) {
        toggle_quotation_print_lock(frm);
    },
});

function toggle_quotation_print_lock(frm) {
    const locked = Boolean(frm.doc.custom_needs_director_approval) && frm.doc.docstatus !== 1;
    const print_btns = frm.page.wrapper.find(
        '.print-icon, button[data-original-title="Print"], button[title="Print"], a[data-label="Print"]'
    );
    const menu_print = frm.page.wrapper
        .find(".menu-btn-group .dropdown-menu li")
        .filter((_, el) => $(el).text().trim() === __("Print"));

    if (locked) {
        print_btns.hide();
        menu_print.hide();
        frm.dashboard.set_headline(
            __(
                "Discount exceeds 5% ({0}%). Director approval is required before printing or submitting.",
                [flt(frm.doc.custom_max_discount_pct, 2)]
            ),
            "orange"
        );
    } else {
        print_btns.show();
        menu_print.show();
    }
}
