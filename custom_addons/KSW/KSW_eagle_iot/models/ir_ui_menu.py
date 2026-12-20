from odoo import models

# Screens filled only by the user-login API; empty, so hidden, with the API key.
LOGIN_ONLY_MENUS = (
    'KSW_eagle_iot.menu_ksw_eagle_devices',
    'KSW_eagle_iot.menu_ksw_eagle_trailers',
    'KSW_eagle_iot.menu_ksw_eagle_geofences',
    'KSW_eagle_iot.menu_ksw_eagle_fuel_types',
    'KSW_eagle_iot.menu_ksw_eagle_reports_scheduled',
)


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    def _load_menus_blacklist(self):
        res = super()._load_menus_blacklist()
        if self.env['ksw.eagle.api'].sudo()._key_mode():
            for xmlid in LOGIN_ONLY_MENUS:
                menu = self.env.ref(xmlid, raise_if_not_found=False)
                if menu:
                    res.append(menu.id)
        return res
