from odoo import api, fields, models

LANGS = [
    ('ar', 'Arabic'),
    ('en', 'English'),
    ('ur', 'Urdu'),
    ('bn', 'Bengali'),
    ('hi', 'Hindi'),
]
# A pay run is done on a computer, a vehicle handover on a phone: the film shows
# the screen the work is done on, and a lesson may have both.
SCREENS = [
    ('phone', 'Phone'),
    ('computer', 'Computer'),
]


class KswLearningMedia(models.Model):
    """One video file of a lesson, in one language, filmed on one kind of
    screen. The interface has two languages; the people watching have five, so
    the file's language is its own field and not a translation."""
    _name = 'ksw.learning.media'
    _description = 'Learning Centre: Video'
    _order = 'lesson_id, sequence, id'

    lesson_id = fields.Many2one('ksw.learning.lesson', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    lang = fields.Selection(LANGS, string='Language', required=True, default='ar')
    screen = fields.Selection(
        SCREENS, string='Filmed On', required=True, default='phone',
        help='The screen the video shows. A watcher gets the one filmed on the kind of device he is using, '
             'when the lesson has both.')
    video = fields.Binary(attachment=True, required=True)
    filename = fields.Char()
    poster = fields.Image(max_width=1280, max_height=1280)
    # The lesson's own steps are written for the screen it was first filmed on.
    # On the other screen the same task reads differently (a menu bar and not a
    # menu button, "select" and not "tap"), so that video carries its own.
    steps = fields.Html(
        string='Steps for This Video', sanitize=True,
        help='The written steps shown under this video. Leave empty when the steps of the lesson fit it: '
             'fill it when the task is done differently on this screen.')

    _lesson_lang_unique = models.Constraint(
        'unique(lesson_id, lang, screen)', 'This lesson already has a video in that language for that screen.')

    @api.depends('lesson_id.name', 'lang', 'screen')
    def _compute_display_name(self):
        labels = dict(self._fields['lang']._description_selection(self.env))
        screens = dict(self._fields['screen']._description_selection(self.env))
        for media in self:
            label = labels.get(media.lang, media.lang or '')
            if media.screen == 'computer':
                label = '%s, %s' % (label, screens['computer'])
            media.display_name = '%s (%s)' % (media.lesson_id.name or '', label)

    def _steps_dir(self):
        self.ensure_one()
        return 'rtl' if self.lang in ('ar', 'ur') else 'ltr'

    def _for_screen(self, screen):
        """These videos, the ones filmed on `screen` first and, among those,
        the one in the reader's language: its poster is the lesson's picture,
        and an English reader was shown Arabic posters."""
        lang = 'ar' if (self.env.lang or '').startswith('ar') else 'en'
        return self.sorted(lambda m: (m.screen != screen, m.lang != lang))
