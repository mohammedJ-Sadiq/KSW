from odoo import api, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model
    def ksw_me_data(self):
        """The phone's Me tab gets the Learning Centre, under the user's own screens."""
        data = super().ksw_me_data()
        data['links'].append({
            'key': 'learning', 'icon': 'fa-graduation-cap', 'label': self.env._('Learning Centre'),
            'action': 'KSW_learning.action_ksw_learning',
        })
        return data
