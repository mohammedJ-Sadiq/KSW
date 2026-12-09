from . import models


def _post_init_hook(env):
    env['ksw.bas.customer'].sudo()._apply_reps_to_partners(adopt=True)
