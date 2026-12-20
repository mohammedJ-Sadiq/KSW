from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ksw_tamm_enabled = fields.Boolean(string='Send Custody Changes to TAMM', config_parameter='ksw_tamm.enabled')
    ksw_tamm_base_url = fields.Char(string='TAMM API URL', config_parameter='ksw_tamm.base_url')
    ksw_tamm_token_url = fields.Char(string='Token URL', config_parameter='ksw_tamm.token_url')
    ksw_tamm_client_id = fields.Char(string='Client ID', config_parameter='ksw_tamm.client_id')
    ksw_tamm_client_secret = fields.Char(string='Client Secret', config_parameter='ksw_tamm.client_secret')
    ksw_tamm_user_id = fields.Char(string='TAMM User ID', config_parameter='ksw_tamm.user_id',
                                   help='Sent as X-User-Id: the ID number of the company\'s TAMM user.')
    ksw_tamm_access_token = fields.Char(string='Fixed Access Token', config_parameter='ksw_tamm.access_token',
                                        help='Only for a test server without a token URL.')
    ksw_tamm_move_to_current_branch = fields.Boolean(string='Move Vehicle to Current Branch on Removal',
                                                     config_parameter='ksw_tamm.move_to_current_branch')
    ksw_tamm_plate_code_private = fields.Integer(string='Plate Type Code: Private',
                                                 config_parameter='ksw_tamm.plate_code_private', default=1)
    ksw_tamm_plate_code_private_transport = fields.Integer(
        string='Plate Type Code: Private Transport', config_parameter='ksw_tamm.plate_code_private_transport',
        default=2)
    ksw_tamm_plate_code_public = fields.Integer(string='Plate Type Code: Public Transport',
                                                config_parameter='ksw_tamm.plate_code_public', default=3)
