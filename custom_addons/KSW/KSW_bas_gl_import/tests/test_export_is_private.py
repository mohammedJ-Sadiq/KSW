import os
import tempfile

from odoo.exceptions import AccessError
from odoo.service.model import get_public_method
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestExportIsPrivate(TransactionCase):
    """The export writes to a path, so it must not answer RPC (audit C3, Dec 2026)."""

    def test_no_public_method_takes_a_file_path(self):
        Import = self.env['ksw.bas.gl.import']
        self.assertFalse(hasattr(Import, 'action_export_missing_english'))
        with self.assertRaises(AccessError):
            get_public_method(Import, '_export_missing_english')

    def test_the_shell_route_still_works(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'missing.csv')
            result = self.env['ksw.bas.gl.import']._export_missing_english(path)
            with open(path, encoding='utf-8-sig') as handle:
                self.assertEqual(handle.readline().strip(), 'bas_code,arabic_name,english_name_TO_FILL,account_type')
            self.assertEqual(result['path'], path)
