"""Contract schedule drifted from the main schedule (Dec 2026).

hr.employee.create copied main_calendar_id to the contract only when the
values carried no contract schedule, and the new-employee form always sends
the company default. Every employee created with Main = 44 h kept a 40 h
contract (18 on KSWCO): attendance charged their Saturday, and a time off
for it counted 0 days and could not be validated (leave 5406).

Repair the contracts and recount those employees' open time off.

end-migrate: hr.leave and its type flags belong to modules that load after
this one (Odoo 19 Pitfalls #45). Idempotent.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Employee = env['hr.employee']
    before = {}
    if 'hr.leave' in env:
        drifted = Employee.search([('main_calendar_id', '!=', False)]).filtered(
            lambda e: e.resource_calendar_id != e.main_calendar_id)
        for leave in env['hr.leave'].search([
                ('employee_id', 'in', drifted.ids),
                ('state', 'in', ['draft', 'confirm', 'validate1'])]):
            before[leave.id] = leave.number_of_days
    employees, leaves = Employee._ksw_repair_contract_schedules()
    _logger.info('Contract schedule set to the main schedule for %s employees: %s',
                 len(employees), ', '.join(employees.mapped('name')))
    for leave in leaves or []:
        _logger.info('Time off %s (%s): %s -> %s days', leave.id,
                     leave.employee_id.name, before.get(leave.id), leave.number_of_days)
