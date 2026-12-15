from odoo import models


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _ksw_transfer_department_ids(self):
        """Departments whose employees this user may ask to move (or ask for):
        those he manages, with their sub-departments. Extended by Vehicle
        Allocation with the departments named on the user there."""
        self.ensure_one()
        employee = self.sudo().employee_id
        if not employee:
            return []
        Department = self.env['hr.department'].sudo().with_context(active_test=False)
        managed = Department.search([('manager_id', '=', employee.id)])
        return Department.search([('id', 'child_of', managed.ids)]).ids if managed else []

    def _ksw_transfer_home_department_ids(self):
        """The departments he is attached to (as their manager), without
        their sub-departments: what a release or request is raised for.
        One: preselected and locked; several: he picks."""
        self.ensure_one()
        employee = self.sudo().employee_id
        if not employee:
            return []
        return self.env['hr.department'].sudo().search([('manager_id', '=', employee.id)]).ids

    def _ksw_transfer_assisted_department_ids(self):
        """Departments of the managers he assists (Manager Assistant,
        KSW_base_security): he prepares their Release / Request Employees,
        each manager confirms it. Read by the assistant's own record rules,
        never mixed into _ksw_transfer_department_ids, which also scopes the
        transfers themselves."""
        self.ensure_one()
        ids = set(self._ksw_assisted_department_ids())
        for manager in self.sudo().browse(self._ksw_assisted_manager_ids()):
            ids |= set(manager._ksw_transfer_department_ids())
        return sorted(ids)

    def _ksw_transfer_assisted_home_department_ids(self):
        """What he may raise a request for on his managers' behalf."""
        self.ensure_one()
        ids = set()
        for manager in self.sudo().browse(self._ksw_assisted_manager_ids()):
            ids |= set(manager._ksw_transfer_home_department_ids())
        return sorted(ids)
