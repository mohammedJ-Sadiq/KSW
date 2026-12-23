from odoo import api, models


class Base(models.AbstractModel):
    _inherit = 'base'

    @api.model
    def _get_default_kanban_view(self):
        """A model titled only by ``_compute_display_name`` has no ``_rec_name``,
        so Odoo's default card falls back to the ``id`` field. On a phone every
        Many2one picker is that card: the GM choosing which request a released
        vehicle answers was offered "446" and "1,677" (Dec 2026). Show the title
        the model computes instead."""
        view = super()._get_default_kanban_view()
        if not self._rec_name:
            for field in view.iter('field'):
                if field.get('name') == 'id':
                    field.set('name', 'display_name')
        return view
