import json

from odoo import http
from odoo.http import content_disposition, request


class CollectionTargetController(http.Controller):

    @http.route('/ksw/collection_target/xlsx', type='http', auth='user', methods=['POST'])
    def collection_target_xlsx(self, options='{}', **kw):
        Report = request.env['ksw.collection.target']
        data = Report.get_report(json.loads(options or '{}'))
        filename = f"{request.env._('Collection Target')} {data['month_label'].replace('/', '-')}.xlsx"
        return request.make_response(Report._xlsx(data), headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
        ])

    @http.route('/ksw/sales_target/xlsx', type='http', auth='user', methods=['POST'])
    def sales_target_xlsx(self, options='{}', **kw):
        Report = request.env['ksw.sales.target']
        data = Report.get_report(json.loads(options or '{}'))
        filename = f"{request.env._('Sales Target')} {data['month_label'].replace('/', '-')}.xlsx"
        return request.make_response(Report._xlsx(data), headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
        ])
