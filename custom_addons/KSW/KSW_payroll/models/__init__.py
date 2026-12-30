from . import attendance_sheet
from . import hr_attendance
from . import hr_employee
from . import hr_leave
from . import hr_payslip
from . import hr_payslip_input
from . import hr_payslip_run
from . import hr_payslip_run_journal   # the batch as a BAS journal entry
from . import hr_salary_rule
from . import ksw_bas_journal          # the nine-column sheet BAS imports
from . import hr_version
from . import biometric_attendance_sync
from . import res_config_settings
from . import res_partner_bank
from . import salary_bank_account      # only the Payroll Administrator changes a salary IBAN
from . import ksw_payslip_revision_request
from . import ksw_revision_bank_file       # one bank file for many revisions
from . import payslip_value_lock        # Officers review, Managers change, paid is sealed
from . import payslip_bank_freeze       # an exported payslip is frozen: what the bank was sent
from . import payslip_run_steps         # the pay run as one document with steps
from . import payslip_postponed         # a salary left out of this transfer, still owed
from . import revision_request_page     # who acts now + the approvals as one card
from . import payslip_advance           # salaries paid before the month ends
from . import ksw_advance_review        # and the days paid ahead, settled afterwards
from . import ir_ui_menu
from . import ksw_business_unit
