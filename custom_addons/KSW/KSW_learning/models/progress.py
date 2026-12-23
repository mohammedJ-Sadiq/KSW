from odoo import api, fields, models


class KswLearningProgress(models.Model):
    """A user opened a lesson. Kept so the list can tick what he has seen, and
    so the editor sees which lessons are used. Not an assignment: nobody is
    chased for a how-to video."""
    _name = 'ksw.learning.progress'
    _description = 'Learning Centre: Lesson Opened'
    _order = 'last_opened desc, id desc'

    lesson_id = fields.Many2one('ksw.learning.lesson', required=True, ondelete='cascade', index=True)
    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    times = fields.Integer(string='Times Opened', default=1)
    finished = fields.Boolean(string='Watched to the End')
    last_opened = fields.Datetime(default=fields.Datetime.now)

    _lesson_user_unique = models.Constraint('unique(lesson_id, user_id)', 'One row per user and lesson.')

    @api.depends('lesson_id.name', 'user_id.name')
    def _compute_display_name(self):
        for progress in self:
            progress.display_name = '%s: %s' % (progress.user_id.name or '', progress.lesson_id.name or '')


class KswLearningSearch(models.Model):
    """What people typed into the Learning Centre, with how many lessons
    answered. A search with no answer is the next lesson to make (the one
    figure the digital-adoption tools all report)."""
    _name = 'ksw.learning.search'
    _description = 'Learning Centre: Search'
    _order = 'create_date desc, id desc'
    _rec_name = 'query'

    query = fields.Char(required=True)
    result_count = fields.Integer(string='Lessons Found')
    menu_id = fields.Many2one('ir.ui.menu', string='Searched From App', ondelete='set null')
    user_id = fields.Many2one('res.users', default=lambda self: self.env.uid, ondelete='set null')
