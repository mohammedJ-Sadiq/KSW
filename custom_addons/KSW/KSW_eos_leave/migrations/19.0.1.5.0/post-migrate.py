"""The EOS date is now the last working day, and that day is paid.

Requests the GM already approved were decided and paid with the date as the
first day not paid: mark them, so their figures and any recompute stay as
they were. Requests still in the chain take the new meaning.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE hr_leave l
           SET x_eos_old_date_meaning = TRUE
          FROM hr_leave_type t
         WHERE t.id = l.holiday_status_id
           AND t.is_eos_leave
           AND (l.state IN ('validate', 'validate1')
                OR l.x_annual_approval_state IN ('pending_employee_signature', 'approved'))
     RETURNING l.id
    """)
    _logger.info('EOS requests keeping the old date meaning: %s', sorted(r[0] for r in cr.fetchall()))
