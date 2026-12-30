"""Home, Waiting for you: payslip batches holding a postponed salary, for the
Payroll Manager who pays it (Dec 2026, models/payslip_postponed.py).
KSW_backend_theme's home_inbox_sources.xml is loaded once, so an existing
database gets the record here under the same xml id. Safe to run twice."""
from odoo import SUPERUSER_ID, api

NAME = 'inbox_payroll_postponed'
VALS = {
    'name': 'Payslip batches with postponed salaries to pay', 'sequence': 39,
    'model_name': 'hr.payslip.run',
    'domain': "[('x_is_pending_my_action', '=', True)]", 'icon': 'fa-pause-circle-o',
}
ARABIC = 'كشوف رواتب فيها رواتب مؤجل صرفها'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'ksw.home.inbox.source' not in env:
        return
    if env.ref('KSW_backend_theme.%s' % NAME, raise_if_not_found=False):
        return
    source = env['ksw.home.inbox.source'].create(VALS)
    if env['res.lang'].search_count([('code', '=', 'ar_001')]):
        source.update_field_translations('name', {'ar_001': ARABIC})
    env['ir.model.data'].create({
        'module': 'KSW_backend_theme', 'name': NAME, 'model': 'ksw.home.inbox.source',
        'res_id': source.id, 'noupdate': True})
