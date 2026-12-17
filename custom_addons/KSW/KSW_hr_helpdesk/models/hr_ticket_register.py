"""Licence renewals raised by the document register (Requests revision, Dec 2026).

A licence is master data with an expiry; its renewal is not something a
department should have to remember to ask for (SAP's permit management
raises the compliance task itself). At the type's alert window the register
opens one request for HR, on the Licence Renewal category; confirming the
renewed document resolves it. While a request is open the register's own
expiry to-do is not kept as well: one home for the job.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools.misc import format_date

from .hr_ticket import HR_STEP

RENEWAL_CATEGORY = 'KSW_hr_helpdesk.cat_licence_renewal'


class KswDocumentType(models.Model):
    _inherit = 'ksw.document.type'

    x_raise_renewal_request = fields.Boolean(
        string='Raise a Renewal Request',
        help='At the alert window the register opens a request for HR to renew it; confirming the renewed '
             'document resolves the request.')


class KswDocument(models.Model):
    _inherit = 'ksw.document'

    def _ksw_open_renewals(self):
        """Open renewal requests for this document's owner and type."""
        self.ensure_one()
        return self.env['ksw.hr.ticket'].sudo().search([
            ('document_id', 'in', self.sudo()._owner_documents().ids),
            ('document_id.type_id', '=', self.type_id.id), ('is_closed', '=', False)])

    def action_confirm(self):
        res = super().action_confirm()
        today = fields.Date.context_today(self)
        for doc in self.sudo().filtered(lambda d: d.state == 'confirmed'):
            if doc.expiry_date and doc.expiry_date < today:
                continue
            for ticket in doc._ksw_open_renewals().filtered(lambda t: t.document_id != doc):
                ticket._ksw_resolve_by_register(doc)
        return res

    def _sync_activities(self):
        tracked = self.sudo().filtered(lambda d: d.state == 'confirmed' and d.type_id.x_raise_renewal_request
                                       and d._ksw_open_renewals())
        todo = self.env.ref('KSW_documents.mail_activity_document')
        tracked.activity_ids.filtered(lambda a: a.activity_type_id == todo).unlink()
        return super(KswDocument, self - tracked)._sync_activities()


class KswHrTicket(models.Model):
    _inherit = 'ksw.hr.ticket'

    @api.model
    def _cron_raise_renewals(self):
        """Every current licence inside its alert window, or expired, with no
        open renewal request: all of them, not only today's (gotcha #36)."""
        category = self.env.ref(RENEWAL_CATEGORY, raise_if_not_found=False)
        if not category or not category.active:
            return True
        Document = self.env['ksw.document'].sudo()
        docs = Document.search([('state', '=', 'confirmed'), ('type_id.x_raise_renewal_request', '=', True),
                                ('expiry_status', 'in', ['expiring', 'expired'])])
        for doc in docs.filtered(lambda d: d._owner_active()):
            if doc._ksw_open_renewals():
                continue
            today = fields.Date.context_today(self)
            vals = {
                'category_id': category.id, 'document_id': doc.id,
                'subject': _('Renew %s', doc.name),
                'description': _('%(doc)s expires on %(date)s. Renew it and confirm the new one in the register: '
                                 'that resolves this request.', doc=doc.name,
                                 date=format_date(self.env, doc.expiry_date)),
                'facility_id': getattr(doc, 'facility_id', False) and doc.facility_id.id,
                'vehicle_id': doc.vehicle_id.id, 'channel': 'register',
                'deadline': doc.expiry_date if doc.expiry_date and doc.expiry_date > today else False,
            }
            self.with_context(ksw_hr_step=HR_STEP).sudo().create(vals)
            doc._sync_activities()
        return True

    def _ksw_resolve_by_register(self, document):
        self.ensure_one()
        response = _('Renewed: %(doc)s, valid until %(date)s, confirmed in the register by %(who)s.',
                     doc=document.name, date=format_date(self.env, document.expiry_date) if document.expiry_date
                     else '-', who=self.env.user.name)
        self._step_write({'state': 'resolved', 'response': Markup('<p>%s</p>') % response,
                          'resolved_date': fields.Datetime.now(), 'resolved_by_id': self.env.user.id,
                          'x_step_since': fields.Datetime.now()})
        self.message_post(body=response, subtype_xmlid='mail.mt_note')
