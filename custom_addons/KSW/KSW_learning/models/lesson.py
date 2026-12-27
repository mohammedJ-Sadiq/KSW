import base64
import json
import logging
import os
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.addons.KSW_form_guide import at_field

_logger = logging.getLogger(__name__)

EDITOR_GROUP = 'KSW_learning.group_learning_editor'
NEW_DAYS = 30
# A module version is 19.0.MAJOR.MINOR.PATCH: a patch does not change a screen
# enough to doubt a lesson, a minor or major release may.
_REVIEW_PARTS = 4


def _version(text):
    """'19.0.13.6.0' -> (19, 0, 13, 6, 0); anything unreadable sorts lowest."""
    parts = []
    for part in (text or '').split('.'):
        try:
            parts.append(int(part))
        except ValueError:
            parts.append(0)
    return tuple(parts)


class KswLearningLesson(models.Model):
    """One situation a person meets at work, and how to get through it.

    The unit is the task, not the course (D365 task guides, SAP Companion
    tiles, Oracle Guided Learning process guides): a 30 second video, its
    written steps, or a rule the system applies. It is tagged with the app and
    the screens it helps on, so the help button can offer it where it is
    needed, and with the versions it was made on, so it neither shows before
    the screens it describes are installed nor stays unchecked after they
    change.
    """
    _name = 'ksw.learning.lesson'
    _description = 'Learning Centre: Lesson'
    _order = 'sequence, id'

    name = fields.Char(string='Title', required=True, translate=True)
    summary = fields.Char(
        string='When You Need It', translate=True,
        help='One line: the situation, in the words of the person in it.')
    kind = fields.Selection([
        ('task', 'How to do it'),
        ('rule', 'How it works'),
        ('start', 'Getting started'),
    ], string='Type', required=True, default='task')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('published', 'Published'),
    ], string='Status', required=True, default='draft', copy=False)
    sequence = fields.Integer(default=100)
    active = fields.Boolean(default=True)
    published_on = fields.Date(copy=False)

    menu_id = fields.Many2one(
        'ir.ui.menu', string='App', domain="[('parent_id', '=', False)]", ondelete='set null',
        help='The lesson is offered to the people who have this app on their menu. '
             'Leave empty for a lesson about the system as a whole.')
    model_names = fields.Char(
        string='Screens',
        help='Technical model names, separated by commas (hr.leave, ksw.workshop.request). '
             'The help button puts the lesson first on these screens.')
    action_xmlid = fields.Char(
        string='Where It Starts',
        help='XML id of the screen the task starts on. The lesson offers to open it, '
             'when the user may open it.')
    audience_ids = fields.Many2many('ksw.learning.audience', string='For')

    body_ar = fields.Html(string='Steps (Arabic)', sanitize=True)
    body_en = fields.Html(string='Steps (English)', sanitize=True)
    media_ids = fields.One2many('ksw.learning.media', 'lesson_id', string='Videos')
    duration = fields.Integer(string='Seconds')
    step_count = fields.Integer(string='Steps')

    code = fields.Char(copy=False, help='Key of the lesson in its content pack.')
    pack = fields.Char(copy=False, help='The content pack this lesson came from.')
    filmed_versions = fields.Char(
        string='Made On Versions', copy=False,
        help='JSON {module: version}: the modules whose screens the lesson shows, '
             'and the version of each when it was made or last checked.')
    freshness = fields.Selection([
        ('current', 'Matches the system'),
        ('ahead', 'Waiting for the update'),
        ('review', 'To check after an update'),
    ], compute='_compute_freshness', string='Up To Date')
    freshness_note = fields.Char(compute='_compute_freshness')
    opened_count = fields.Integer(compute='_compute_opened_count', string='People Who Opened It')

    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_x_is_pending_my_action',
        search='_search_x_is_pending_my_action')

    _code_unique = models.Constraint('unique(code)', 'Another lesson already has this pack key.')

    # ------------------------------------------------------------------
    # Freshness: the versions a lesson was made on against what is installed
    # ------------------------------------------------------------------
    def _filmed(self):
        self.ensure_one()
        try:
            data = json.loads(self.filmed_versions or '{}')
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    @api.constrains('filmed_versions')
    def _check_filmed_versions(self):
        for lesson in self.filtered('filmed_versions'):
            try:
                data = json.loads(lesson.filmed_versions)
            except ValueError as exc:
                raise ValidationError(self.env._('Made On Versions must be JSON: %s', exc)) from exc
            if not isinstance(data, dict):
                raise ValidationError(self.env._('Made On Versions must be a JSON object.'))

    @api.model
    def _installed_versions(self):
        modules = self.env['ir.module.module'].sudo().search_read(
            [('state', '=', 'installed')], ['name', 'latest_version'])
        return {m['name']: m['latest_version'] or '' for m in modules}

    def _compute_freshness(self):
        installed = self._installed_versions()
        for lesson in self:
            ahead, review = [], []
            for module, filmed in lesson._filmed().items():
                have = installed.get(module)
                if have is None:
                    ahead.append(module)
                elif _version(have) < _version(filmed):
                    ahead.append('%s %s < %s' % (module, have, filmed))
                elif _version(have)[:_REVIEW_PARTS] > _version(filmed)[:_REVIEW_PARTS]:
                    review.append('%s %s > %s' % (module, have, filmed))
            lesson.freshness = 'ahead' if ahead else 'review' if review else 'current'
            lesson.freshness_note = ', '.join(ahead or review)

    def _pending_domain(self):
        """Lessons the content editor has to look at again: published, and an
        app they show has moved on since they were made."""
        if not self.env.user.has_group(EDITOR_GROUP):
            return Domain.FALSE
        lessons = self.sudo().search([('state', '=', 'published')])
        return Domain('id', 'in', lessons.filtered(lambda l: l.freshness == 'review').ids)

    @api.depends_context('uid')
    def _compute_x_is_pending_my_action(self):
        pending = self.search(self._pending_domain() & Domain('id', 'in', self.ids)) if self.ids else self.browse()
        for lesson in self:
            lesson.x_is_pending_my_action = lesson in pending

    def _search_x_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if positive else ~domain

    def _compute_opened_count(self):
        counts = dict(self.env['ksw.learning.progress'].sudo()._read_group(
            [('lesson_id', 'in', self.ids)], ['lesson_id'], ['__count']))
        for lesson in self:
            lesson.opened_count = counts.get(lesson, 0)

    # ------------------------------------------------------------------
    # Editor actions
    # ------------------------------------------------------------------
    def _check_editor(self):
        if not self.env.su and not self.env.user.has_group(EDITOR_GROUP):
            raise UserError(self.env._('Only a Learning Centre editor can do this.'))

    def action_publish(self):
        self._check_editor()
        for lesson in self:
            if not lesson.media_ids and not (lesson.body_ar or lesson.body_en):
                raise at_field(UserError(self.env._(
                    '"%s" has no video and no written steps yet.', lesson.display_name)), lesson, 'media_ids')
        self.filtered(lambda l: not l.published_on).write({'published_on': fields.Date.context_today(self)})
        self.write({'state': 'published'})

    def action_unpublish(self):
        self._check_editor()
        self.write({'state': 'draft'})

    def action_mark_checked(self):
        """The editor looked at the lesson against today's screens: it is made
        on today's versions from now on."""
        self._check_editor()
        installed = self._installed_versions()
        for lesson in self:
            filmed = lesson._filmed()
            lesson.filmed_versions = json.dumps(
                {module: installed.get(module, version) for module, version in filmed.items()},
                sort_keys=True)

    def action_preview(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.client', 'tag': 'ksw_learning',
            'name': self.env._('Learning Centre'),
            'context': {'ksw_learn_lesson': self.id},
        }

    # ------------------------------------------------------------------
    # What a user sees
    # ------------------------------------------------------------------
    @api.model
    def _visible_lessons(self):
        """Published lessons the current user is offered: the app is on his
        menu and the database runs the screens the lesson shows. An editor is
        offered everything that is published, plus drafts and what waits for
        an update, marked as such."""
        editor = self.env.user.has_group(EDITOR_GROUP)
        lessons = self.sudo().search([] if editor else [('state', '=', 'published')])
        if editor:
            return lessons
        menus = self.env['ir.ui.menu']._visible_menu_ids()
        return lessons.filtered(
            lambda l: (not l.menu_id or l.menu_id.id in menus) and l.freshness != 'ahead')

    def _body(self):
        self.ensure_one()
        arabic = (self.env.lang or '').startswith('ar')
        first, second = (self.body_ar, self.body_en) if arabic else (self.body_en, self.body_ar)
        return first or second or ''

    def _body_dir(self):
        self.ensure_one()
        arabic = (self.env.lang or '').startswith('ar')
        if arabic:
            return 'rtl' if self.body_ar else 'ltr'
        return 'ltr' if self.body_en else 'rtl'

    def _card(self, mine, watched, today, model, screen='phone'):
        self.ensure_one()
        media = self.media_ids._for_screen(screen)[:1]
        screens = [name.strip() for name in (self.model_names or '').split(',') if name.strip()]
        return {
            'id': self.id,
            'name': self.name,
            'summary': self.summary or '',
            'kind': self.kind,
            'app': self.menu_id.id or 0,
            'audiences': self.audience_ids.mapped('name'),
            'for_me': bool(not self.audience_ids or (self.audience_ids & mine)),
            'here': bool(model and model in screens),
            'duration': self.duration,
            'steps': self.step_count,
            'video': bool(media),
            'poster': media.poster and '/web/image/ksw.learning.media/%s/poster' % media.id or '',
            'wide': media.screen == 'computer',
            'watched': self.id in watched,
            'new': bool(self.published_on and self.published_on >= today - timedelta(days=NEW_DAYS)),
            'state': self.state,
            'freshness': self.freshness,
        }

    @api.model
    def ksw_learning_data(self, model=None, screen='phone'):
        """Everything the Learning Centre lists, in one round trip. `screen`
        is the watcher's device ('phone' or 'computer'): a lesson filmed on
        both shows that one's picture."""
        if screen not in ('phone', 'computer'):
            screen = 'phone'
        lessons = self._visible_lessons()
        mine = self.env['ksw.learning.audience']._of_user()
        watched = set(self.env['ksw.learning.progress'].sudo().search(
            [('user_id', '=', self.env.uid), ('lesson_id', 'in', lessons.ids)]).lesson_id.ids)
        today = fields.Date.context_today(self)
        cards = [lesson._card(mine, watched, today, model, screen) for lesson in lessons]
        apps = []
        for menu in lessons.menu_id.sorted(lambda m: (m.sequence, m.id)):
            apps.append({'id': menu.id, 'name': menu.name})
        return {
            'lessons': cards,
            'apps': apps,
            'editor': self.env.user.has_group(EDITOR_GROUP),
        }

    @api.model
    def ksw_learning_open(self, lesson_id):
        """One lesson, ready to play; and the user has now opened it."""
        lesson = self._visible_lessons().filtered(lambda l: l.id == lesson_id)
        if not lesson:
            raise AccessError(self.env._('This lesson is not available to you.'))
        Progress = self.env['ksw.learning.progress'].sudo()
        row = Progress.search([('lesson_id', '=', lesson.id), ('user_id', '=', self.env.uid)], limit=1)
        if row:
            row.write({'times': row.times + 1, 'last_opened': fields.Datetime.now()})
        else:
            Progress.create({'lesson_id': lesson.id, 'user_id': self.env.uid})
        labels = dict(self.env['ksw.learning.media']._fields['lang']._description_selection(self.env))
        return {
            'id': lesson.id,
            'name': lesson.name,
            'summary': lesson.summary or '',
            'kind': lesson.kind,
            'body': lesson._body(),
            'body_dir': lesson._body_dir(),
            'media': [{
                'id': media.id,
                'lang': media.lang,
                'screen': media.screen,
                'label': labels.get(media.lang, media.lang),
                'url': '/web/content/ksw.learning.media/%s/video?filename=%s' % (
                    media.id, media.filename or 'lesson.mp4'),
                'poster': media.poster and '/web/image/ksw.learning.media/%s/poster' % media.id or '',
                # Its own steps when the task is done differently on this screen.
                'body': media.steps or '',
                'body_dir': media._steps_dir(),
            } for media in lesson.media_ids],
            'action': lesson._start_action(),
        }

    def _start_action(self):
        """The screen the task starts on, if the user may open it: a button
        that leads somewhere he cannot go is a broken promise."""
        self.ensure_one()
        xmlid = self.sudo().action_xmlid
        if not xmlid:
            return False
        # Asked as the user, never as superuser: the lesson was read with sudo.
        env = self.env(su=False)
        action = env.ref(xmlid, raise_if_not_found=False)
        if not action:
            return False
        if action._name == 'ir.actions.act_window':
            return env['res.users']._ksw_launcher_action({'xmlid': xmlid})
        if action._name == 'ir.actions.client':
            return xmlid
        return False

    @api.model
    def ksw_learning_finished(self, lesson_id):
        self.env['ksw.learning.progress'].sudo().search([
            ('lesson_id', '=', lesson_id), ('user_id', '=', self.env.uid),
        ]).write({'finished': True})
        return True

    @api.model
    def ksw_learning_searched(self, query, found, menu_id=False):
        query = (query or '').strip()[:120]
        if len(query) < 3:
            return False
        menu = self.env['ir.ui.menu'].sudo().browse(menu_id or []).exists()
        self.env['ksw.learning.search'].sudo().create({
            'query': query, 'result_count': int(found or 0),
            'menu_id': menu.id or False, 'user_id': self.env.uid,
        })
        return True

    # ------------------------------------------------------------------
    # Content packs: a folder with lessons.json and the media beside it
    # ------------------------------------------------------------------
    @api.model
    def _import_pack(self, path):
        """Load or refresh a content pack from a folder on the server.

        Private on purpose (it reads the server's disk): run it from the Odoo
        shell. A pack owns its rows: every lesson it lists is created or
        brought in line by its `code`, and a lesson of the same pack it no
        longer lists is archived. Lessons made by hand are never touched.
        Returns {'created': n, 'updated': n, 'archived': n, 'skipped': [...]}.
        """
        with open(os.path.join(path, 'lessons.json'), encoding='utf-8') as handle:
            manifest = json.load(handle)
        pack = manifest['pack']
        Audience = self.env['ksw.learning.audience'].sudo()
        Lesson = self.sudo().with_context(active_test=False)
        result = {'created': 0, 'updated': 0, 'archived': 0, 'skipped': []}

        for spec in manifest.get('audiences', []):
            groups = self.env['res.groups']
            for xmlid in spec.get('groups', []):
                group = self.env.ref(xmlid, raise_if_not_found=False)
                if group:
                    groups |= group
            vals = {
                'name': spec['name']['en'], 'code': spec['code'], 'sequence': spec.get('sequence', 10),
                'group_ids': [(6, 0, groups.ids)], 'managers': bool(spec.get('managers')),
                'everyone': bool(spec.get('everyone')),
            }
            audience = Audience.with_context(active_test=False).search([('code', '=', spec['code'])], limit=1)
            if audience:
                audience.write(vals)
            else:
                audience = Audience.create(vals)
            self._pack_translate(audience, 'name', spec['name'])
        audiences = {a.code: a for a in Audience.search([])}

        def read(relative):
            with open(os.path.join(path, relative), 'rb') as handle:
                return base64.b64encode(handle.read())

        seen = []
        for spec in manifest.get('lessons', []):
            menu = self.env.ref(spec['app'], raise_if_not_found=False) if spec.get('app') else False
            if spec.get('app') and not menu:
                # The app is not installed here: nobody could use the lesson.
                result['skipped'].append(spec['code'])
                continue
            vals = {
                'name': spec['name']['en'],
                'summary': (spec.get('summary') or {}).get('en') or False,
                'kind': spec.get('kind', 'task'),
                'sequence': spec.get('sequence', 100),
                'menu_id': menu.id if menu else False,
                'model_names': ','.join(spec.get('models', [])) or False,
                'action_xmlid': spec.get('action') or False,
                'audience_ids': [(6, 0, [audiences[c].id for c in spec.get('audiences', []) if c in audiences])],
                'body_ar': (spec.get('body') or {}).get('ar') or False,
                'body_en': (spec.get('body') or {}).get('en') or False,
                'duration': spec.get('duration', 0),
                'step_count': spec.get('steps', 0),
                'filmed_versions': json.dumps(spec.get('versions') or {}, sort_keys=True),
                'pack': pack,
                'active': True,
            }
            lesson = Lesson.search([('code', '=', spec['code'])], limit=1)
            if lesson:
                lesson.write(vals)
                result['updated'] += 1
            else:
                lesson = Lesson.create(dict(vals, code=spec['code']))
                result['created'] += 1
            self._pack_translate(lesson, 'name', spec['name'])
            if spec.get('summary'):
                self._pack_translate(lesson, 'summary', spec['summary'])
            wanted = {(m['lang'], m.get('screen', 'phone')): m for m in spec.get('media', [])}
            lesson.media_ids.filtered(lambda m: (m.lang, m.screen) not in wanted).unlink()
            for (lang, screen), media in wanted.items():
                media_vals = {
                    'video': read(media['video']),
                    'filename': os.path.basename(media['video']),
                    'poster': read(media['poster']) if media.get('poster') else False,
                    'steps': media.get('body') or False,
                }
                existing = lesson.media_ids.filtered(lambda m: m.lang == lang and m.screen == screen)
                if existing:
                    existing.write(media_vals)
                else:
                    lesson.media_ids.create(dict(media_vals, lesson_id=lesson.id, lang=lang, screen=screen))
            if spec.get('published', True) and lesson.state != 'published':
                lesson.write({
                    'state': 'published',
                    'published_on': spec.get('published_on') or lesson.published_on
                                    or fields.Date.context_today(self),
                })
            seen.append(lesson.id)

        gone = Lesson.search([('pack', '=', pack), ('id', 'not in', seen), ('active', '=', True),
                              ('code', 'not in', result['skipped'])])
        gone.write({'active': False})
        result['archived'] = len(gone)
        _logger.info('Learning pack %s from %s: %s', pack, path, result)
        return result

    @api.model
    def _pack_translate(self, record, field, texts):
        """Write a pack's {lang: text} onto a translated field, for the
        languages installed here (ar -> ar_001)."""
        installed = dict(self.env['res.lang'].get_installed())
        for code in installed:
            short = code.split('_')[0]
            if code != 'en_US' and texts.get(short):
                record.with_context(lang=code).write({field: texts[short]})
