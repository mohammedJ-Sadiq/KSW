from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestReportRecordQr(TransactionCase):
    """Every KSW printed form ends with a QR that opens its record; core
    documents (invoices carry the ZATCA QR) and wizard summaries do not."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'QR Subject'})
        arch = '''
            <t t-name="%s">
                <t t-call="web.html_container">
                    <t t-foreach="docs" t-as="o">
                        <t t-call="web.external_layout"><div class="page">Body</div></t>
                    </t>
                </t>
            </t>'''

        def report(name, model):
            cls.env['ir.ui.view'].create({'name': name, 'type': 'qweb', 'key': name, 'arch': arch % name})
            return cls.env['ir.actions.report'].create({
                'name': name, 'model': model, 'report_type': 'qweb-pdf', 'report_name': name})

        cls.ksw_report = report('KSW_base_security.qr_test', 'res.partner')
        cls.core_report = report('base.qr_test_core', 'res.partner')
        cls.wizard_report = report('KSW_base_security.qr_test_wizard', 'res.config.settings')

    def _html(self, report, ids):
        return self.env['ir.actions.report']._render_qweb_html(report.report_name, ids)[0].decode()

    def test_ksw_form_ends_with_the_record_qr(self):
        html = self._html(self.ksw_report, self.partner.ids)
        self.assertIn('o_ksw_record_qr', html)
        self.assertIn('data:image/svg+xml;base64,', html)
        self.assertIn('o_ksw_record_qr_top', html)  # also at the top of the first page
        self.assertTrue(self.env['ir.actions.report']._ksw_record_url(self.partner).endswith(
            '/mail/view?model=res.partner&res_id=%s' % self.partner.id))

    def test_one_qr_per_record_in_a_batch(self):
        other = self.env['res.partner'].create({'name': 'QR Subject 2'})
        html = self._html(self.ksw_report, (self.partner | other).ids)
        self.assertEqual(html.count('class="o_ksw_record_qr"'), 2)
        self.assertEqual(html.count('class="o_ksw_record_qr_top"'), 2)

    def test_core_report_and_wizard_get_none(self):
        self.assertNotIn('o_ksw_record_qr', self._html(self.core_report, self.partner.ids))
        wizard = self.env['res.config.settings'].create({})
        self.assertNotIn('o_ksw_record_qr', self._html(self.wizard_report, wizard.ids))
