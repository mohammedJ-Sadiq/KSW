from datetime import date

from freezegun import freeze_time

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestReportKit(TransactionCase):

    def test_the_usual_periods(self):
        Wizard = self.env['ksw.report.wizard.mixin']
        with freeze_time('2026-03-15'):
            self.assertEqual(Wizard._report_period_dates('today'), (date(2026, 3, 15),) * 2)
            self.assertEqual(Wizard._report_period_dates('this_month'),
                             (date(2026, 3, 1), date(2026, 3, 15)))
            self.assertEqual(Wizard._report_period_dates('last_month'),
                             (date(2026, 2, 1), date(2026, 2, 28)))
            self.assertEqual(Wizard._report_period_dates('this_year'),
                             (date(2026, 1, 1), date(2026, 3, 15)))
            self.assertIsNone(Wizard._report_period_dates('custom'), 'dates of the user\'s own')

    def test_today_is_the_readers_day(self):
        """"Today" and the edges of a day come from one zone: the browser's,
        else the user's own, else the company's home. Just after midnight in
        Riyadh it is still yesterday in UTC, and a report that took "today"
        from there left out everything done since midnight."""
        user = new_test_user(self.env, 'rk_no_zone', groups='base.group_user')
        user.tz = False
        Wizard = self.env['ksw.report.wizard.mixin'].with_user(user).with_context(tz=False)
        with freeze_time('2026-03-15 21:30:00'):
            self.assertEqual(str(Wizard._report_tz()), 'Asia/Riyadh')
            self.assertEqual(Wizard._report_today(), date(2026, 3, 16))
            self.assertEqual(Wizard._report_period_dates('today'), (date(2026, 3, 16),) * 2)
            self.assertEqual(Wizard.with_context(tz='Europe/London')._report_today(), date(2026, 3, 15),
                             'the browser\'s zone comes first')
            user.tz = 'America/New_York'
            self.assertEqual(Wizard._report_today(), date(2026, 3, 15), 'then the user\'s own')

    def test_a_few_names_or_how_many_more(self):
        Wizard = self.env['ksw.report.wizard.mixin']
        partners = self.env['res.partner'].create([{'name': 'KSW RK %s' % n} for n in 'ABC'])
        self.assertEqual(Wizard._report_names('All'), 'All')
        self.assertEqual(Wizard._report_names('All', partners[:2]), 'KSW RK A, KSW RK B')
        self.assertEqual(Wizard._report_names('All', partners[:1], partners[1:]),
                         'KSW RK A, KSW RK B and 1 more')

    def test_quantities_are_kept_per_unit(self):
        Line = self.env['ksw.report.line.mixin']
        figure = Line._quantity_figure('out', 'Out', [('pcs', 5.0), ('m³', 120.5), ('h', 0.0)],
                                       search='f_out')
        self.assertEqual(figure['values'], [{'text': '120.50', 'unit': 'm³'}],
                         'the largest is the figure')
        self.assertEqual((figure['note'], figure['title']), ('and 1 more units', '5.00 pcs'))
        self.assertEqual((figure['filter'], figure['optional']), ('f_out', True))
        nothing = Line._quantity_figure('in', 'In', [('pcs', 0.0)])
        self.assertFalse(nothing['values'])

    def test_a_fact_offers_only_this_one(self):
        Line = self.env['ksw.report.line.mixin']
        partner = self.env['res.partner'].create({'name': 'KSW RK Customer'})
        self.assertEqual(Line._fact('Partner', partner.display_name, 'partner_id', partner)['filter'],
                         {'field': 'partner_id', 'value': partner.id, 'label': 'KSW RK Customer'})
        self.assertEqual(Line._fact('Driver', 'Ali', 'x_driver')['filter'],
                         {'field': 'x_driver', 'value': 'Ali', 'label': 'Ali'})
        self.assertNotIn('filter', Line._fact('Unit', 'pcs'))
        self.assertNotIn('filter', Line._fact('Partner', '', 'partner_id', self.env['res.partner']))

    def test_a_document_is_a_link_only_for_whoever_may_open_it(self):
        Line = self.env['ksw.report.line.mixin']
        partner = self.env['res.partner'].create({'name': 'KSW RK Document'})
        step = Line._flow_doc(partner, 'Partner', status='Partner')
        self.assertEqual((step['key'], step['name'], step['action']['res_id']),
                         ('res.partner,%s' % partner.id, 'KSW RK Document', partner.id))
        self.assertFalse(step['status'], 'a status that only repeats the kind is not said')
        # A system parameter is the administrator's to read: its name is on
        # the row all the same, its page is not offered.
        parameter = self.env['ir.config_parameter'].sudo().search([], limit=1)
        clerk = new_test_user(self.env, 'report_kit_clerk', groups='base.group_user')
        closed = Line.with_user(clerk)._flow_doc(parameter, 'Parameter')
        self.assertEqual((closed['name'], closed['action']), (parameter.display_name, False))

    def test_change_selection_replaces_the_report(self):
        # The mixin has no table: a record that is only an id is enough.
        wizard = self.env['ksw.report.wizard.mixin'].browse(7)
        action = {'type': 'ir.actions.act_window', 'context': {'group_by': ['x']}}
        opened = wizard._report_open(dict(action))
        self.assertEqual(opened['context'], {
            'group_by': ['x'], 'create': False, 'edit': False, 'delete': False,
            'ksw_rk_wizard_id': 7})
        swapped = wizard.with_context(ksw_rk_replace=True)._report_open(dict(action))
        self.assertEqual(swapped['type'], 'ir.actions.act_window_close')
        self.assertEqual(swapped['infos']['ksw_rk_action']['context']['ksw_rk_wizard_id'], 7)
