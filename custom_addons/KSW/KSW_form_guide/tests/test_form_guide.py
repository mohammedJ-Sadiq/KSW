"""The place travels with the error, and only somebody who may fill the field
is offered the way there."""
import ast
from pathlib import Path
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.http import serialize_exception
from odoo.modules import get_module_path
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.KSW_form_guide import at_field


@tagged('post_install', '-at_install')
class TestFormGuide(TransactionCase):

    def test_error_keeps_its_class_and_says_where(self):
        partner = self.env['res.partner'].create({'name': 'Guide'})
        error = at_field(ValidationError('Enter the phone.'), partner, 'phone')
        self.assertIsInstance(error, ValidationError)
        sent = serialize_exception(error)
        self.assertEqual(sent['message'], 'Enter the phone.')
        self.assertEqual(sent['context']['ksw_field'], {
            'model': 'res.partner', 'id': partner.id, 'field': 'phone', 'can_open': True})

    def test_no_way_offered_without_the_right_or_the_record(self):
        user = self.env['res.users'].create({
            'name': 'Guide Reader', 'login': 'guide_reader', 'group_ids': [(6, 0, self.env.ref('base.group_user').ids)]})
        partner = self.env['res.partner'].create({'name': 'Guide'})
        seen = at_field(UserError('x'), partner.with_user(user).sudo(), 'phone')
        self.assertFalse(seen.context['ksw_field']['can_open'])
        missing = at_field(UserError('x'), self.env['res.partner'], 'phone')
        self.assertFalse(missing.context['ksw_field']['id'])
        self.assertFalse(missing.context['ksw_field']['can_open'])

    def test_unknown_field_leaves_the_error_alone(self):
        self.assertFalse(getattr(at_field(UserError('x'), self.env['res.partner'], 'nope'), 'context', False))

    def test_every_use_names_a_field_that_exists(self):
        """A misspelled field would silently bring the old dialog back."""
        known = {name for model in self.env.registry.values() for name in model._fields}
        root, wrong, uses = Path(get_module_path('KSW_form_guide')).parent, [], 0
        for path in root.glob('KSW_*/**/*.py'):
            if 'tests' in path.parts or 'at_field' not in (text := path.read_text()):
                continue
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'at_field':
                    uses += 1
                    field = node.args[2]
                    if isinstance(field, ast.Constant) and field.value not in known:
                        wrong.append('%s:%s %s' % (path.relative_to(root), node.lineno, field.value))
        self.assertTrue(uses)
        self.assertFalse(wrong)


# The field is on a tab nobody opened: the tab opens, the field is marked and
# holds the cursor, no dialog, and leaving the page is not blocked.
TAB_JS = """
    const t0 = Date.now();
    let step = 'open';
    const tick = () => {
        const name = document.querySelector('.o_field_widget[name=name] input, .o_field_widget[name=name] textarea');
        const save = document.querySelector('.o_form_button_save');
        const note = document.querySelector('.o_field_widget[name=comment]');
        if (document.querySelector('.o_dialog')) { return console.error('a dialog instead of the field'); }
        if (step === 'open' && name) {
            if (note) { return console.error('the tab was already open'); }
            name.value = 'Guide 2'; name.dispatchEvent(new Event('input', { bubbles: true }));
            name.dispatchEvent(new Event('change', { bubbles: true })); step = 'save';
        } else if (step === 'save' && save && save.getClientRects().length) {
            save.click(); step = 'shown';
        } else if (step === 'shown' && note && note.classList.contains('o_ksw_fill_here')
                   && note.contains(document.activeElement)) {
            document.querySelector('.o_form_button_cancel').click();
            return setTimeout(() => console.log('test successful'), 700);
        }
        if (Date.now() - t0 > 15000) { return console.error('stuck at: ' + step); }
        setTimeout(tick, 200);
    };
    tick();
"""


@tagged('post_install', '-at_install')
class TestFormGuideUI(HttpCase):

    def test_a_field_on_a_closed_tab(self):
        partner = self.env['res.partner'].create({'name': 'Guide'})
        self.env.ref('base.user_admin').write({'ksw_tour_done': True} if 'ksw_tour_done' in self.env['res.users']._fields else {})

        def refuse(records, vals_list, specification, *args, **kwargs):
            raise at_field(UserError('Write the note.'), records, 'comment')
        with patch.object(type(self.env['res.partner']), 'web_save', refuse):
            self.browser_js('/odoo/res.partner/%s' % partner.id, TAB_JS, login='admin', timeout=60)
