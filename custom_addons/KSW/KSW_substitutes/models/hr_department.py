from odoo import models

from .ksw_substitution import SUBSTITUTION


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    def _update_employee_manager(self, manager_id):
        """Core moves the department's people to the new manager. A substitute
        takes them one by one, with a record of what to give back."""
        if self.env.context.get('ksw_substitution') is SUBSTITUTION:
            return None
        return super()._update_employee_manager(manager_id)
