from . import models


def _post_init_hook(env):
    env['hr.employee']._ksw_link_personal_accounts()
