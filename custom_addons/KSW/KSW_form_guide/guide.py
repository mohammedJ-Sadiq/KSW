def at_field(error, record, field):
    """`error` (a UserError or ValidationError) is about `field` of `record`
    being empty or wrong: return it knowing so. Raise what is returned.

    The error keeps its class, message and arguments; the place travels in
    `context`, which Odoo sends to the client with every error.
    """
    record = record[:1]
    if field not in record._fields:
        return error
    # Only a user who may fill it is offered the way there.
    can_open = bool(record.id and isinstance(record.id, int) and not record._transient
                    and record.sudo(False).has_access('write'))
    error.context = {'ksw_field': {
        'model': record._name, 'id': record.id if isinstance(record.id, int) else False,
        'field': field, 'can_open': can_open,
    }}
    return error
