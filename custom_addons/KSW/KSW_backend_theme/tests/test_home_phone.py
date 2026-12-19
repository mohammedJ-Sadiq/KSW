from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestHomePhone(HttpCase):
    """Dec 2026: on a phone the waiting list pushed the apps two screens down.
    Waiting for you is now compact rows (three on a phone, then Show all) and
    each app icon carries what waits for you in it."""

    def test_apps_on_the_first_phone_screen(self):
        user = new_test_user(self.env, login='ksw_home_phone', password='ksw_home_phonePw1!',
                             groups='base.group_user,base.group_system')
        user.ksw_tour_done = True
        Source = self.env['ksw.home.inbox.source']
        Source.search([]).active = False
        for i in range(5):
            Source.create({'name': 'Phone test %s' % i, 'sequence': i, 'model_name': 'res.users',
                           'domain': "[('id', '=', uid)]", 'icon': 'fa-user'})
        self.browser_size = '390x844'
        self.start_tour('/odoo', 'ksw_home_phone', login='ksw_home_phone')
