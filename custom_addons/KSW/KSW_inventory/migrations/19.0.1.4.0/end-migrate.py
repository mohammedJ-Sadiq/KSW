from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    # One item under each code the BAS import doubled (13037). At the end of
    # the upgrade: what "in use" means is spread over modules loaded later.
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['product.product']._ksw_merge_code_twins()
