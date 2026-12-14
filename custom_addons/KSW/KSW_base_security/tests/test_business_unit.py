"""Business units (Dec 2026): the companies of the group inside one CR, each
with its GM, who signs for him, its departments and its approval steps."""
from odoo.exceptions import ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestBusinessUnit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def person(login):
            user = new_test_user(cls.env, login, groups='base.group_user')
            return cls.env['hr.employee'].create({'name': login, 'user_id': user.id})

        cls.ali, cls.nazmi, cls.taha, cls.ma = (person(x) for x in ('bu2_ali', 'bu2_nazmi', 'bu2_taha', 'bu2_ma'))
        Unit = cls.env['ksw.business.unit']
        cls.default = Unit._ksw_default_unit() or Unit.create({'name': 'KSW', 'is_default': True})
        cls.default.gm_id = cls.ma
        cls.compound = Unit.create({'name': 'BU2 Compound', 'gm_id': cls.ali.id,
                                    'gm_acting_ids': [(6, 0, cls.nazmi.ids)]})
        Dept = cls.env['hr.department']
        cls.top = Dept.create({'name': 'BU2 Compound Dept', 'x_business_unit_id': cls.compound.id})
        cls.sub = Dept.create({'name': 'BU2 Compound Sub', 'parent_id': cls.top.id})
        cls.other = Dept.create({'name': 'BU2 Supply'})

    def test_unit_is_inherited_with_its_gm(self):
        self.assertEqual(self.sub.x_effective_business_unit_id, self.compound)
        self.assertEqual(self.sub.x_effective_gm_id, self.ali)
        self.assertEqual(self.sub.x_effective_gm_signer_ids, self.ali | self.nazmi)
        self.assertEqual(self.other.x_effective_business_unit_id, self.default)
        self.assertEqual(self.other.x_effective_gm_id, self.ma)

    def test_changing_the_unit_gm_reaches_its_departments(self):
        self.compound.gm_id = self.taha
        self.assertEqual(self.sub.x_effective_gm_id, self.taha)

    def test_a_department_gm_wins_over_the_unit(self):
        self.sub.x_gm_id = self.taha
        self.assertEqual(self.sub.x_effective_gm_id, self.taha)
        self.assertEqual(self.top.x_effective_gm_id, self.ali)

    def test_steps_are_configured_per_unit(self):
        steps = self.compound.step_ids
        self.assertTrue(steps, 'every installed app adds its process')
        optional = steps.filtered('can_skip')[:1]
        required = steps.filtered(lambda s: not s.can_skip)[:1]
        if optional:
            optional.is_active = False
            self.assertFalse(self.compound._ksw_step_enabled(optional.process, optional.step))
            self.assertTrue(self.default._ksw_step_enabled(optional.process, optional.step),
                            'another unit keeps its own setting')
        if required:
            with self.assertRaises(ValidationError):
                required.is_active = False

    def test_one_default_unit(self):
        with self.assertRaises(ValidationError):
            self.env['ksw.business.unit'].create({'name': 'BU2 Second Default', 'is_default': True})
