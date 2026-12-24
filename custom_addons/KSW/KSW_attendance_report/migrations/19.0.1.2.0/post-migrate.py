"""Reload this module's Arabic over what the database holds.

An upgrade never replaces an existing translation, and the report's file name
is a translated field: its old Arabic value read ``object.employee_id``, which
the dialog no longer has, so printing would fail for every Arabic user. The
dialog's renamed labels ("One employee" → "Employees") were stale the same way.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    env['ir.module.module']._load_module_terms(['KSW_attendance_report'], langs, overwrite=True)
