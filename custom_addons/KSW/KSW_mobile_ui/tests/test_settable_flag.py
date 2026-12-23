from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open


@tagged('post_install', '-at_install')
class TestSettableFlagStaysVisible(TransactionCase):
    """A phone record row hides a flag that is not set. A switch the reader is
    asked to set from the list (boolean_toggle, not read-only) is not such a
    flag: "Seen" on a loan check was hidden until its row was tapped, and the
    loan cannot be approved without it."""

    def test_unticked_switch_is_not_hidden(self):
        with file_open('KSW_mobile_ui/static/src/scss/mobile.scss') as f:
            scss = f.read()
        settable = ':not(:has(.o_boolean_toggle input:not(:disabled)))'
        hide = '&:has(input[type="checkbox"]:not(:checked))'
        self.assertIn(hide + settable, scss)
        # no rule hides every unticked checkbox again without the exception
        self.assertEqual(scss.count(hide), scss.count(hide + settable))
        # ticked, the switch keeps its control too
        self.assertIn(
            'td:has(input[type="checkbox"]:checked)' + settable, scss)
