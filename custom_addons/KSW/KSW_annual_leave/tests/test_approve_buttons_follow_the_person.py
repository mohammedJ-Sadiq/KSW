from lxml import etree

from odoo.tests import tagged
from odoo.tests.common import TransactionCase

STEPS = ('dm', 'hr', 'gm_initial', 'acc', 'gm_final')


@tagged('post_install', '-at_install')
class TestApproveButtonsFollowThePerson(TransactionCase):
    """Each approve button on the time off form is shown by its own per-user
    flag (x_can_dm_approve ...), in the form as every installed module leaves it.

    Dec 2026: KSW_unpaid_leave and KSW_leave_extension had replaced those
    conditions with "at this step, of these types", so an employee opening
    his own request was offered Approve as Manager (the server refused it)."""

    def test_every_approve_button_is_gated_by_its_flag(self):
        arch = etree.fromstring(self.env['hr.leave'].get_view(view_type='form')['arch'])
        for step in STEPS:
            buttons = arch.xpath("//button[@name='action_%s_approve']" % step)
            self.assertTrue(buttons, 'approve button of step %s is missing from the form' % step)
            for button in buttons:
                self.assertIn('x_can_%s_approve' % step, button.get('invisible') or '',
                              'action_%s_approve is not gated by its per-user flag' % step)


@tagged('post_install', '-at_install')
class TestStepDialogsCarryTheirRequest(TransactionCase):
    """A dialog opened from a request receives it as ``default_leave_id``, but
    the browser only keeps the fields its form asks for. Dec 2026: the "File the
    Signed Form" dialog did not list ``leave_id``, so HR filed the form under an
    empty Employee and Period (gotcha 40)."""

    def test_signed_form_dialog_lists_its_request(self):
        arch = etree.fromstring(
            self.env['ksw.hr.confirm.signature.wizard'].get_view(view_type='form')['arch'])
        self.assertTrue(arch.xpath("//field[@name='leave_id']"),
                        'the dialog shows the employee and period of leave_id, so its form must carry it')
