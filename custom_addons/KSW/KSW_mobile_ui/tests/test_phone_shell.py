from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPhoneShellServer(TransactionCase):
    """Dec 2026 phone shell: a waiting list shows a source's items as the user,
    swipe actions are re-checked, New offers only what the user may create, Me
    switches only to an installed language."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login='ksw_shell_user', password='ksw_shell_userPw1!',
                                 groups='base.group_user')
        Source = cls.env['ksw.home.inbox.source']
        Source.search([]).active = False
        cls.source = Source.create({'name': 'Shell test', 'model_name': 'res.users',
                                    'domain': "[('id', '=', uid)]", 'icon': 'fa-user'})

    def test_todo_lists_what_waits_for_me(self):
        Source = self.env['ksw.home.inbox.source'].with_user(self.user)
        groups = Source.ksw_todo_items()
        self.assertEqual([g['name'] for g in groups], ['Shell test'])
        self.assertEqual(groups[0]['items'][0]['id'], self.user.id)
        self.assertEqual(groups[0]['items'][0]['actions'], [])

    def test_waiting_list_of_one_row(self):
        Source = self.env['ksw.home.inbox.source']
        other = Source.create({'name': 'Other row', 'model_name': 'res.users',
                               'domain': "[('id', '=', uid)]", 'icon': 'fa-user'})
        groups = Source.with_user(self.user).ksw_todo_items(other.id)
        self.assertEqual([g['name'] for g in groups], ['Other row'])

    def test_one_tap_action_must_be_offered(self):
        Source = self.env['ksw.home.inbox.source'].with_user(self.user)
        with self.assertRaises(UserError):
            Source.ksw_todo_run('res.users', self.user.id, 'unlink')

    def test_new_offers_only_what_i_may_create(self):
        launchers = self.env['res.users'].with_user(self.user).ksw_mobile_launchers()
        keys = [l['key'] for l in launchers]
        self.assertIn('time_off', keys)
        self.assertNotIn('vehicles', keys, 'a plain employee does not request vehicles for a department')
        for launcher in launchers:
            self.assertTrue(launcher['action'].get('type'))

    def test_me(self):
        data = self.env['res.users'].with_user(self.user).ksw_me_data()
        self.assertEqual(data['name'], self.user.name)
        self.assertIn('messages', [l['key'] for l in data['links']])
        with self.assertRaises(UserError):
            self.env['res.users'].with_user(self.user).ksw_set_lang('xx_XX')

    def test_my_requests_lists_what_i_asked_for(self):
        """Jisr's "Your requests": my own requests, open first, with the balance."""
        data = self.env['res.users'].with_user(self.user).ksw_my_requests()
        self.assertIn('rows', data)
        self.assertIn('balance', data)
        for row in data['rows']:
            self.assertIn(row['tone'], ('open', 'ok', 'bad'))

    def test_launchers_are_grouped(self):
        launchers = self.env['res.users'].with_user(self.user).ksw_mobile_launchers()
        self.assertTrue(all(l['group'] and l['short'] for l in launchers))

    def test_passkey_offer_answers(self):
        self.assertIn(self.env['res.users'].with_user(self.user).ksw_passkey_offer(), (True, False))

    def test_overview_opens_as_list_on_a_phone(self):
        action = self.env['ir.actions.act_window'].create({
            'name': 'Pivot first', 'res_model': 'res.partner', 'view_mode': 'pivot,graph,list'})
        self.assertEqual(action._get_action_dict()['mobile_view_mode'], 'list')


@tagged('post_install', '-at_install')
class TestPhoneShellUI(HttpCase):

    def setUp(self):
        super().setUp()
        self.user = new_test_user(self.env, login='ksw_shell_ui', password='ksw_shell_uiPw1!',
                                  groups='base.group_user,base.group_system')
        self.user.ksw_tour_done = True
        Source = self.env['ksw.home.inbox.source']
        Source.search([]).active = False
        Source.create({'name': 'Shell UI test', 'model_name': 'res.users',
                       'domain': "[('id', '=', uid)]", 'icon': 'fa-user'})
        self.env['hr.employee'].create({'name': 'Shell UI', 'user_id': self.user.id})

    def test_phone_shell(self):
        self.browser_size = '390x844'
        self.start_tour('/odoo', 'ksw_phone_shell', login='ksw_shell_ui')

    def test_no_bar_on_a_desktop(self):
        self.browser_size = '1440x900'
        self.start_tour('/odoo', 'ksw_phone_shell_desktop', login='ksw_shell_ui')
