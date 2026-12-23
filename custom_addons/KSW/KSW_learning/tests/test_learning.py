import base64
import json
import os
import tempfile

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

MP4 = base64.b64encode(b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom' + b'\x00' * 64)
PNG = b'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='


@tagged('post_install', '-at_install')
class TestLearningCentre(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Lesson = cls.env['ksw.learning.lesson']
        cls.editor = new_test_user(cls.env, login='learn_editor',
                                   groups='base.group_user,KSW_learning.group_learning_editor')
        cls.reader = new_test_user(cls.env, login='learn_reader', groups='base.group_user')
        cls.group = cls.env['res.groups'].create({'name': 'Learning Test Role'})
        cls.member = new_test_user(cls.env, login='learn_member', groups='base.group_user')
        cls.member.group_ids = [(4, cls.group.id)]
        # An app only the role sees, and one everybody sees.
        # (a menu with no screen behind it is on nobody's menu)
        screen = cls.env['ir.actions.client'].create({'name': 'Test Screen', 'tag': 'ksw_learning'})
        action = 'ir.actions.client,%d' % screen.id
        cls.app_role = cls.env['ir.ui.menu'].create({
            'name': 'Role App', 'action': action, 'group_ids': [(6, 0, cls.group.ids)]})
        cls.app_all = cls.env['ir.ui.menu'].create({'name': 'Open App', 'action': action})
        cls.audience = cls.env['ksw.learning.audience'].create({
            'name': 'Role People', 'code': 'test_role', 'group_ids': [(6, 0, cls.group.ids)]})
        cls.version = cls.env['ir.module.module'].search([('name', '=', 'KSW_learning')]).latest_version

    def _lesson(self, **vals):
        values = {'name': 'Do the thing', 'body_en': '<ol><li>Open it</li></ol>', 'state': 'published'}
        values.update(vals)
        return self.Lesson.create(values)

    def _cards(self, user, **kwargs):
        data = self.Lesson.with_user(user).ksw_learning_data(**kwargs)
        return {card['id']: card for card in data['lessons']}

    # -- what a person is offered ----------------------------------------
    def test_lesson_follows_the_app_menu(self):
        mine = self._lesson(menu_id=self.app_role.id)
        everyone = self._lesson(menu_id=self.app_all.id)
        general = self._lesson()
        self.assertEqual(set(self._cards(self.member)) & set((mine | everyone | general).ids),
                         set((mine | everyone | general).ids))
        reader = self._cards(self.reader)
        self.assertIn(everyone.id, reader)
        self.assertIn(general.id, reader)
        self.assertNotIn(mine.id, reader, 'a lesson of an app that is not on the menu was offered')

    def test_draft_is_for_the_editor_only(self):
        draft = self._lesson(state='draft', menu_id=self.app_all.id)
        self.assertNotIn(draft.id, self._cards(self.reader))
        self.assertIn(draft.id, self._cards(self.editor))
        with self.assertRaises(AccessError):
            self.Lesson.with_user(self.reader).ksw_learning_open(draft.id)
        self.assertFalse(self.Lesson.with_user(self.reader).search([('id', '=', draft.id)]))

    def test_role_puts_my_lessons_first_not_out_of_reach(self):
        lesson = self._lesson(menu_id=self.app_all.id, audience_ids=[(6, 0, self.audience.ids)])
        self.assertTrue(self._cards(self.member)[lesson.id]['for_me'])
        card = self._cards(self.reader)[lesson.id]
        self.assertFalse(card['for_me'])

    def test_screen_match(self):
        lesson = self._lesson(menu_id=self.app_all.id, model_names='hr.leave, hr.leave.allocation')
        self.assertTrue(self._cards(self.reader, model='hr.leave.allocation')[lesson.id]['here'])
        self.assertFalse(self._cards(self.reader, model='hr.employee')[lesson.id]['here'])

    # -- the versions a lesson was made on --------------------------------
    def test_lesson_waits_for_the_update_it_shows(self):
        ahead = self._lesson(filmed_versions=json.dumps({'KSW_learning': '19.0.99.0.0'}))
        missing = self._lesson(filmed_versions=json.dumps({'ksw_no_such_module': '19.0.1.0.0'}))
        self.assertEqual(ahead.freshness, 'ahead')
        self.assertEqual(missing.freshness, 'ahead')
        cards = self._cards(self.reader)
        self.assertNotIn(ahead.id, cards)
        self.assertNotIn(missing.id, cards)
        self.assertIn(ahead.id, self._cards(self.editor))

    def test_update_sends_the_lesson_to_the_editor(self):
        old = self._lesson(filmed_versions=json.dumps({'KSW_learning': '19.0.0.1.0'}))
        patch = self._lesson(filmed_versions=json.dumps({'KSW_learning': self.version[:-1] + '9'}))
        same = self._lesson(filmed_versions=json.dumps({'KSW_learning': self.version}))
        self.assertEqual(old.freshness, 'review')
        self.assertNotEqual(patch.freshness, 'review', 'a patch release is not a reason to re-check')
        self.assertEqual(same.freshness, 'current')
        # Still offered while it waits to be checked.
        self.assertIn(old.id, self._cards(self.reader))
        as_editor = self.Lesson.with_user(self.editor)
        pending = as_editor.search([('x_is_pending_my_action', '=', True)])
        self.assertIn(old, pending)
        self.assertNotIn(same, pending)
        self.assertTrue(old.with_user(self.editor).x_is_pending_my_action)
        self.assertIn(same, as_editor.search([('x_is_pending_my_action', '=', False)]))
        self.assertNotIn(old, as_editor.search([('x_is_pending_my_action', '=', False)]))
        self.assertFalse(self.Lesson.with_user(self.reader).search([('x_is_pending_my_action', '=', True)]))
        self.assertFalse(old.with_user(self.reader).x_is_pending_my_action)
        old.with_user(self.editor).action_mark_checked()
        old.invalidate_recordset()
        self.assertEqual(old.freshness, 'current')
        self.assertNotIn(old, as_editor.search([('x_is_pending_my_action', '=', True)]))

    def test_home_counts_lessons_to_check(self):
        source = self.env.ref('KSW_backend_theme.inbox_learning_to_check')
        self._lesson(filmed_versions=json.dumps({'KSW_learning': '19.0.0.1.0'}))
        counts = {c['id']: c['count'] for c in source.with_user(self.editor)._counters()}
        self.assertEqual(counts.get(source.id), 1)
        self.assertNotIn(source.id, {c['id'] for c in source.with_user(self.reader)._counters()})

    # -- editing ----------------------------------------------------------
    def test_only_the_editor_publishes(self):
        draft = self._lesson(state='draft')
        with self.assertRaises(AccessError):
            draft.with_user(self.reader).write({'name': 'Mine now'})
        with self.assertRaises(UserError):
            draft.with_user(self.reader).action_publish()
        empty = self.Lesson.create({'name': 'Nothing in it'})
        with self.assertRaises(UserError):
            empty.with_user(self.editor).action_publish()
        draft.with_user(self.editor).action_publish()
        self.assertEqual(draft.state, 'published')
        self.assertTrue(draft.published_on)

    # -- opening ----------------------------------------------------------
    def test_open_counts_and_plays(self):
        lesson = self._lesson(menu_id=self.app_all.id, body_ar='<p>بالعربية</p>',
                              action_xmlid='base.ir_cron_act')
        self.env['ksw.learning.media'].create({'lesson_id': lesson.id, 'lang': 'ar', 'video': MP4})
        as_reader = self.Lesson.with_user(self.reader)
        opened = as_reader.ksw_learning_open(lesson.id)
        self.assertEqual(opened['media'][0]['lang'], 'ar')
        self.assertIn('/web/content/ksw.learning.media/', opened['media'][0]['url'])
        self.assertIn('Open it', opened['body'])
        self.assertFalse(opened['action'], 'offered a screen the user may not open')
        lesson.action_xmlid = 'base.action_res_users'
        self.assertEqual(as_reader.ksw_learning_open(lesson.id)['action']['res_model'], 'res.users')
        lesson.action_xmlid = 'base.ir_cron_act'
        as_reader.ksw_learning_open(lesson.id)
        as_reader.ksw_learning_finished(lesson.id)
        row = self.env['ksw.learning.progress'].search([('lesson_id', '=', lesson.id)])
        self.assertEqual((len(row), row.times, row.finished, row.user_id), (1, 3, True, self.reader))
        self.assertTrue(self._cards(self.reader)[lesson.id]['watched'])
        self.assertFalse(self._cards(self.member)[lesson.id]['watched'])
        self.assertEqual(lesson.opened_count, 1)
        arabic = self.Lesson.with_user(self.reader).with_context(lang='ar_001').ksw_learning_open(lesson.id)
        self.assertIn('بالعربية', arabic['body'])
        self.assertEqual(arabic['body_dir'], 'rtl')

    def test_lesson_filmed_on_two_screens(self):
        """A pay run is filmed on a computer, a handover on a phone; a lesson
        with both shows each watcher the one for the device in his hand."""
        lesson = self._lesson(menu_id=self.app_all.id)
        Media = self.env['ksw.learning.media']
        phone = Media.create({'lesson_id': lesson.id, 'lang': 'en', 'video': MP4, 'poster': PNG})
        computer = Media.create({'lesson_id': lesson.id, 'lang': 'en', 'screen': 'computer',
                                 'video': MP4, 'poster': PNG})
        self.assertEqual(phone.screen, 'phone', 'a video is a phone video unless said otherwise')
        on_phone = self._cards(self.reader)[lesson.id]
        on_computer = self._cards(self.reader, screen='computer')[lesson.id]
        self.assertEqual((on_phone['wide'], on_computer['wide']), (False, True))
        self.assertIn('/%s/poster' % phone.id, on_phone['poster'])
        self.assertIn('/%s/poster' % computer.id, on_computer['poster'])
        self.assertFalse(self._cards(self.reader, screen='tablet')[lesson.id]['wide'])
        opened = self.Lesson.with_user(self.reader).ksw_learning_open(lesson.id)
        self.assertEqual({(m['lang'], m['screen']) for m in opened['media']},
                         {('en', 'phone'), ('en', 'computer')})
        self.assertIn('Computer', computer.display_name)
        # A lesson filmed on a computer only is still offered on a phone.
        phone.unlink()
        self.assertTrue(self._cards(self.reader)[lesson.id]['wide'])

    def test_centre_scrolls_on_a_computer(self):
        """Odoo clips an action on a computer screen; the centre is one long
        page and must outweigh that rule, or everything below the first screen
        is out of reach (Dec 2026: filmed and checked on phones only)."""
        from odoo.tools import file_open
        with file_open('KSW_learning/static/src/centre/centre.scss') as handle:
            scss = handle.read()
        rule = scss.split('html .o_web_client > .o_action_manager > .o_action.ksw_learn {')[1].split('}')[0]
        self.assertIn('overflow-y: auto', rule)

    def test_computer_video_sits_above_the_steps(self):
        """Beside a 16:9 video the written steps were left a column too narrow
        to read and the screen switch fell below the fold (Dec 2026, first
        lessons with both videos): a computer video stacks above the steps."""
        from odoo.tools import file_open
        with file_open('KSW_learning/static/src/centre/centre.scss') as handle:
            scss = handle.read()
        with file_open('KSW_learning/static/src/centre/centre.xml') as handle:
            arch = handle.read()
        rule = scss.split('&.ksw_learn_lesson_wide {')[1].split('}')[0]
        self.assertIn('flex-direction: column', rule)
        self.assertIn("ksw_learn_lesson_wide: media and media.screen === 'computer'", arch)

    def test_card_picture_is_in_the_readers_language(self):
        """A lesson filmed in both languages shows each reader the poster of
        his own: the first video's (Arabic) poster was shown to everybody."""
        lesson = self._lesson(menu_id=self.app_all.id)
        Media = self.env['ksw.learning.media']
        arabic = Media.create({'lesson_id': lesson.id, 'lang': 'ar', 'video': MP4, 'poster': PNG})
        english = Media.create({'lesson_id': lesson.id, 'lang': 'en', 'video': MP4, 'poster': PNG})
        self.reader.lang = 'en_US'
        self.assertIn('/%s/poster' % english.id, self._cards(self.reader)[lesson.id]['poster'])
        self.env['res.lang']._activate_lang('ar_001')
        self.assertEqual(lesson.media_ids.with_context(lang='ar_001')._for_screen('phone')[:1], arabic)

    def test_video_with_its_own_steps(self):
        """The same task reads differently on the other screen ("select" in a
        menu bar, not "tap" in a menu button): a video may carry its own
        written steps, and the lesson's are used when it has none."""
        lesson = self._lesson(menu_id=self.app_all.id, body_en='<ol><li>Tap the menu button</li></ol>')
        Media = self.env['ksw.learning.media']
        phone = Media.create({'lesson_id': lesson.id, 'lang': 'en', 'video': MP4})
        computer = Media.create({
            'lesson_id': lesson.id, 'lang': 'en', 'screen': 'computer', 'video': MP4,
            'steps': '<ol><li>Select the menu at the top</li></ol>'})
        arabic = Media.create({
            'lesson_id': lesson.id, 'lang': 'ar', 'screen': 'computer', 'video': MP4,
            'steps': '<ol><li>اختر القائمة</li></ol>'})
        opened = self.Lesson.with_user(self.reader).ksw_learning_open(lesson.id)
        by_id = {media['id']: media for media in opened['media']}
        self.assertIn('Tap the menu button', opened['body'])
        self.assertFalse(by_id[phone.id]['body'])
        self.assertIn('Select the menu at the top', by_id[computer.id]['body'])
        self.assertEqual(by_id[computer.id]['body_dir'], 'ltr')
        self.assertEqual(by_id[arabic.id]['body_dir'], 'rtl')

    def test_search_without_an_answer_is_kept(self):
        as_reader = self.Lesson.with_user(self.reader)
        self.assertFalse(as_reader.ksw_learning_searched('ab', 0))
        self.assertTrue(as_reader.ksw_learning_searched('  overtime request ', 0, self.app_all.id))
        row = self.env['ksw.learning.search'].search([('query', '=', 'overtime request')])
        self.assertEqual((row.result_count, row.menu_id, row.user_id), (0, self.app_all, self.reader))
        with self.assertRaises(AccessError):
            self.env['ksw.learning.search'].with_user(self.reader).search([])

    def test_me_tab_links_to_the_centre(self):
        links = self.env['res.users'].with_user(self.reader).ksw_me_data()['links']
        self.assertIn('learning', [link['key'] for link in links])

    # -- content packs ----------------------------------------------------
    def test_pack_is_loaded_refreshed_and_owns_its_rows(self):
        by_hand = self._lesson(name='Written by hand')
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, 'media'))
            with open(os.path.join(folder, 'media', 'a.mp4'), 'wb') as handle:
                handle.write(base64.b64decode(MP4))
            manifest = {
                'pack': 'test-pack',
                'audiences': [{'code': 'pack_role', 'name': {'en': 'Pack Role', 'ar': 'دور'},
                               'groups': ['base.group_system', 'ksw.no_such_group']}],
                'lessons': [
                    {'code': 'test-pack/one', 'name': {'en': 'One', 'ar': 'واحد'},
                     'summary': {'en': 'When one', 'ar': 'عند واحد'}, 'audiences': ['pack_role'],
                     'body': {'ar': '<ol><li>خطوة</li></ol>'}, 'duration': 30, 'steps': 4,
                     'versions': {'KSW_learning': self.version},
                     'media': [{'lang': 'ar', 'video': 'media/a.mp4'},
                               {'lang': 'ar', 'screen': 'computer', 'video': 'media/a.mp4'}]},
                    {'code': 'test-pack/two', 'name': {'en': 'Two'}, 'body': {'en': '<p>Two</p>'}},
                    {'code': 'test-pack/absent', 'name': {'en': 'Absent'}, 'app': 'ksw.no_such_menu'},
                ],
            }

            def write():
                with open(os.path.join(folder, 'lessons.json'), 'w', encoding='utf-8') as handle:
                    json.dump(manifest, handle)

            write()
            result = self.Lesson._import_pack(folder)
            self.assertEqual((result['created'], result['updated'], result['skipped']),
                             (2, 0, ['test-pack/absent']))
            one = self.Lesson.search([('code', '=', 'test-pack/one')])
            self.assertEqual((one.state, one.duration, one.step_count, one.freshness),
                             ('published', 30, 4, 'current'))
            self.assertEqual(one.media_ids.mapped(lambda m: (m.lang, m.screen)),
                             [('ar', 'phone'), ('ar', 'computer')])
            self.assertEqual(one.audience_ids.code, 'pack_role')
            self.assertEqual(one.audience_ids.group_ids, self.env.ref('base.group_system'))
            if self.env['res.lang']._lang_get('ar_001'):
                self.assertEqual(one.with_context(lang='ar_001').name, 'واحد')
            # Again: nothing doubles; a lesson dropped from the pack is archived.
            manifest['lessons'] = manifest['lessons'][:1]
            manifest['lessons'][0]['duration'] = 31
            manifest['lessons'][0]['media'] = manifest['lessons'][0]['media'][1:]
            write()
            result = self.Lesson._import_pack(folder)
            self.assertEqual((result['created'], result['updated'], result['archived']), (0, 1, 1))
            self.assertEqual(one.duration, 31)
            self.assertEqual(one.media_ids.mapped('screen'), ['computer'], 'the pack dropped its phone video')
            two = self.Lesson.with_context(active_test=False).search([('code', '=', 'test-pack/two')])
            self.assertFalse(two.active)
            self.assertTrue(by_hand.active, 'the pack touched a lesson it does not own')
