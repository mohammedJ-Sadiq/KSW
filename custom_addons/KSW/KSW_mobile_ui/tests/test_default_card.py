from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDefaultCard(TransactionCase):
    """A phone picker draws the model's default card when it has no kanban view."""

    def test_a_model_without_a_name_field_shows_its_title_not_its_id(self):
        Model = self.env['res.users.log']
        self.assertFalse(Model._rec_name, 'this test needs a model with no name field')
        fields_shown = [f.get('name') for f in Model._get_default_kanban_view().iter('field')]
        self.assertEqual(fields_shown, ['display_name'])

    def test_a_model_with_a_name_field_is_left_alone(self):
        fields_shown = [f.get('name') for f in self.env['res.partner.category']._get_default_kanban_view().iter('field')]
        self.assertEqual(fields_shown, ['name'])
