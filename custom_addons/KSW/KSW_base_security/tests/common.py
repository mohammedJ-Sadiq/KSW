"""Test helpers shared by the KSW apps (business units, Dec 2026)."""


def ksw_make_default_gm(env, user, name=None):
    """Make `user` the GM of the default business unit (and the company
    default GM), the way a fixture used to make someone 'the GM' by giving
    him the group: a group alone no longer decides anything."""
    Employee = env['hr.employee'].sudo()
    employee = Employee.search([('user_id', '=', user.id)], limit=1) or Employee.create(
        {'name': name or user.name, 'user_id': user.id})
    Unit = env['ksw.business.unit'].sudo()
    unit = Unit._ksw_default_unit() or Unit.create({'name': 'Default Unit', 'is_default': True})
    unit.write({'gm_id': employee.id, 'gm_acting_ids': [(5,)]})
    env.company.sudo().x_default_gm_id = employee
    return employee
