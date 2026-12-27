from odoo import models


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _ksw_fuel_department_ids(self):
        """Departments whose diesel events this user answers: those he heads,
        those he is named for in Vehicle Allocation, and those of the managers
        he assists. Read by the record rules, Home and the notifications, so
        whoever is told can also open and answer."""
        self.ensure_one()
        return sorted(set(self._ksw_headed_department_ids()) | set(self._ksw_fleet_department_ids())
                      | set(self._ksw_fleet_assisted_department_ids()))
