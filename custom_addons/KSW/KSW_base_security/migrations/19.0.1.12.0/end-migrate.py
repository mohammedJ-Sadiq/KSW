"""Business units (Dec 2026): seed them from what the departments already say.

A default unit (KSW) whose GM is the company default GM; one unit per
department that names a GM other than the one it would inherit (Compound →
Ali H. Shakhs, Equipment Rental → Taha), taking that department's GM and
signers. Department GMs that only repeat what they inherit anyway are
cleared, so each unit is set in one place. Logs every department whose
effective GM changed (must be none). end-migrate: the step lines come from
every app's process."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Unit = env['ksw.business.unit']
    Dept = env['hr.department'].with_context(active_test=False)
    Employee = env['hr.employee'].with_context(active_test=False)
    for company in env['res.company'].search([]):
        if Unit.with_context(active_test=False).search_count([('company_id', '=', company.id)]):
            continue
        default_gm = company.x_default_gm_id
        if not default_gm or not Employee.search_count([('company_id', '=', company.id)]):
            continue   # a company nobody works in (Odoo's unused demo company)
        scope = [('company_id', 'in', [company.id, False])]
        departments = Dept.search(scope)
        before = {d.id: d.x_effective_gm_id for d in departments}
        created = Unit.create({'name': 'KSW', 'is_default': True, 'company_id': company.id,
                               'gm_id': default_gm.id})
        # Top-down, so a department compares with what its parent ends up giving.
        for dept in departments.filtered('x_gm_id').sorted(lambda d: d.parent_path or ''):
            inherited = dept.parent_id.x_effective_gm_id or default_gm
            if dept.x_gm_id == inherited and not dept.x_gm_acting_ids:
                dept.write({'x_gm_id': False})
                continue
            unit = Unit.create({'name': dept.name, 'company_id': company.id, 'gm_id': dept.x_gm_id.id,
                                'gm_acting_ids': [(6, 0, dept.x_gm_acting_ids.ids)]})
            dept.write({'x_business_unit_id': unit.id, 'x_gm_id': False, 'x_gm_acting_ids': [(5,)]})
            created |= unit
        env.flush_all()
        changed = [d.complete_name for d in departments if d.x_effective_gm_id != before.get(d.id)]
        created._ksw_sync_steps()
        _logger.info('Business units for %s: %s; departments whose effective GM changed: %s',
                     company.name, created.mapped('name'), changed)
