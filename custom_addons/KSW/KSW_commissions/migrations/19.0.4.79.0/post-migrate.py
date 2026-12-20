"""Overtime gets its second look (Dec 2026): compared with the fingerprint, and a
warning above 60 hours a month (720 a year). Only where nobody has set either yet."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    overtime = env.ref('KSW_commissions.pay_component_overtime', raise_if_not_found=False)
    if overtime and not overtime.x_check_attendance and not overtime.x_monthly_warn_qty:
        overtime.write({'x_check_attendance': True, 'x_monthly_warn_qty': 60.0})
