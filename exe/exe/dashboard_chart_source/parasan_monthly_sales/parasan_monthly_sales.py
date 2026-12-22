import frappe
from exe.parasan_home import _check_home_access, get_monthly_sales_data


@frappe.whitelist()
def get(
    chart_name=None,
    chart=None,
    no_cache=None,
    filters=None,
    from_date=None,
    to_date=None,
    timespan=None,
    time_interval=None,
    heatmap_year=None,
):
    _check_home_access()
    return get_monthly_sales_data()
