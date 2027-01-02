"""Reload this module's Arabic over what the database holds.

An upgrade never replaces an existing translation, and two labels changed
their meaning in this version: the dialog's "Show" was the heading of the
paper's layout and is now the button that opens the month on screen, and a
rest day lost to the absence around it reads "Rest day, deducted" (it shared
"Rest day, not paid" with the rest day outside the pay period).
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    env['ir.module.module']._load_module_terms(['KSW_attendance_report'], langs, overwrite=True)
