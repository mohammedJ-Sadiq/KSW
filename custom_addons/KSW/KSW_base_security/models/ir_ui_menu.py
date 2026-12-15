# -*- coding: utf-8 -*-
from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    # Employees app menus KSWCO does not use (Dec 2026 review): an empty
    # placeholder, Challenges (0 badges ever awarded), Learning and the skills
    # reports (14 resume lines, 11 skills). Shown in debug mode
    # only, so nothing is deleted and they come back by clearing the group.
    _KSW_UNUSED_EMPLOYEE_MENUS = ('hr.menu_hr_main', 'hr_gamification.menu_hr_gamification',
                                  'hr_skills.hr_skill_learning_menu', 'hr_skills.hr_employee_skill_report_menu')

    @api.model
    def _ksw_hide_unused_employee_menus(self):
        debug = self.env.ref('base.group_no_one')
        for xmlid in self._KSW_UNUSED_EMPLOYEE_MENUS:
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if menu:
                menu.sudo().write({'group_ids': [(6, 0, debug.ids)]})
        return True
