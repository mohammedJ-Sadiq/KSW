from . import models
from . import wizard


def uninstall_hook(env):
    """Inventory ▸ Products goes back to the way Odoo opens it: the list
    this module puts first there leaves with it."""
    action = env.ref('stock.product_template_action_product', raise_if_not_found=False)
    if action:
        action.write({
            'view_mode': 'kanban,list,form',
            'context': """{"search_default_goods": 1, 'default_is_storable': True}""",
        })
