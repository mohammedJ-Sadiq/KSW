from . import models
from . import wizard


def uninstall_hook(env):
    """Odoo's own Stock entry was put away for Stock on Hand: give it back."""
    menu = env.ref('stock.menu_product_stock', raise_if_not_found=False)
    if menu:
        menu.active = True
