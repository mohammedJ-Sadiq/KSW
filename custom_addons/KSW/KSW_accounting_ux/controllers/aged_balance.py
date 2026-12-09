import io
import json

import xlsxwriter

from odoo import fields, http
from odoo.http import content_disposition, request


class AgedBalanceController(http.Controller):

    @http.route('/ksw/aged_balance/xlsx', type='http', auth='user', methods=['POST'])
    def aged_balance_xlsx(self, options='{}', **kw):
        options = json.loads(options or '{}')
        Report = request.env['ksw.aged.balance']
        data = Report.get_report(options)
        content = Report._xlsx(data, options.get('columns') or {})
        title = Report._title(data['options']['mode'])
        filename = f"{title} {data['options']['date_at']}.xlsx"
        return request.make_response(content, headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
        ])
