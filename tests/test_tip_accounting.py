from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.addons.point_of_sale.tests.common import TestPointOfSaleCommon


@tagged("post_install", "-at_install")
class TestTipAccounting(TestPointOfSaleCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.expense = cls.company_data["default_account_expense"]
        cls.income = cls.company_data["default_account_revenue"]
        cls.payable = cls.env["account.account"].create({
            "name": "Propinas por pagar - prueba",
            "code": "TIPTEST",
            "account_type": "liability_current",
            "company_ids": [Command.set(cls.env.company.ids)],
        })
        cls.tip_tax = cls.env["account.tax"].create({
            "name": "IVA propina 12% incluido - prueba",
            "type_tax_use": "sale",
            "amount_type": "percent",
            "amount": 12,
            "price_include_override": "tax_included",
            "company_id": cls.env.company.id,
        })
        (
            cls.tip_tax.invoice_repartition_line_ids
            | cls.tip_tax.refund_repartition_line_ids
        ).filtered(lambda line: line.repartition_type == "tax").account_id = (
            cls.company_data["default_account_tax_sale"]
        )
        # Reuse the pre-existing product. All fixture changes are rolled back.
        cls.tip = cls.env.ref("point_of_sale.product_product_tip")
        cls.tip.write({
            "property_account_income_id": cls.income.id,
            "property_account_expense_id": cls.expense.id,
            "taxes_id": [Command.set(cls.tip_tax.ids)],
        })
        cls.pos_config.write({
            "iface_tipproduct": True,
            "tip_product_id": cls.tip.id,
            "tip_payable_account_id": cls.payable.id,
        })

    def _order(self, amount=10.0, product=None, refunded_line=None):
        product = product or self.tip
        session = self.pos_config.current_session_id or self.env["pos.session"].create({
            "config_id": self.pos_config.id,
        })
        quantity = -1 if refunded_line else 1
        return self.env["pos.order"].create({
            "session_id": session.id,
            "partner_id": self.partner1.id,
            "date_order": fields.Datetime.now(),
            "amount_tax": quantity * 1.07,
            "amount_total": quantity * amount,
            "amount_paid": 0,
            "amount_return": 0,
            "lines": [Command.create({
                "product_id": product.id,
                "qty": quantity,
                "price_unit": amount,
                "price_subtotal": quantity * amount / 1.12,
                "price_subtotal_incl": quantity * amount,
                "tax_ids": [Command.set(self.tip_tax.ids)],
                "refunded_orderline_id": refunded_line.id if refunded_line else False,
            })],
        })

    def _invoice(self, amount=10.0, product=None, post=True):
        order = self._order(amount=amount, product=product)
        invoice = order._create_invoice(order._prepare_invoice_vals())
        if post:
            invoice.action_post()
        return invoice

    def _tip_items(self, move):
        return move.line_ids.filtered("mayan_tip_line_role")

    def _assert_accrual(self, move, amount):
        items = self._tip_items(move)
        self.assertEqual(len(items), 2)
        expense = items.filtered(lambda line: line.mayan_tip_line_role == "expense")
        payable = items - expense
        self.assertEqual(expense.account_id, self.expense)
        self.assertEqual(payable.account_id, self.payable)
        self.assertAlmostEqual(expense.amount_currency, amount, places=2)
        self.assertAlmostEqual(payable.amount_currency, -amount, places=2)
        self.assertAlmostEqual(sum(items.mapped("balance")), 0, places=2)
        self.assertAlmostEqual(sum(move.line_ids.mapped("balance")), 0, places=2)
        self.assertFalse(items.tax_ids)
        self.assertFalse(items.product_id)
        self.assertFalse(items & move.invoice_line_ids)

    def test_invoice_uses_net_tip_and_keeps_tax_total_and_existing_product(self):
        for anglo_saxon in (False, True):
            with self.subTest(anglo_saxon=anglo_saxon):
                self.env.company.anglo_saxon_accounting = anglo_saxon
                product_count = self.env["product.product"].search_count([])
                invoice = self._invoice()
                self._assert_accrual(invoice, 8.93)
                self.assertAlmostEqual(invoice.amount_total, 10.0, places=2)
                self.assertAlmostEqual(invoice.amount_tax, 1.07, places=2)
                self.assertAlmostEqual(invoice.amount_residual, 10.0, places=2)
                self.assertEqual(invoice.invoice_line_ids.product_id, self.tip)
                self.assertEqual(invoice.invoice_line_ids.account_id, self.income)
                self.assertAlmostEqual(invoice.invoice_line_ids.amount_currency, -8.93, places=2)
                self.assertEqual(
                    invoice.line_ids.filtered(lambda line: line.account_id == self.payable),
                    self._tip_items(invoice).filtered(lambda line: line.mayan_tip_line_role == "payable"),
                )
                self.assertEqual(self.pos_config.tip_product_id, self.tip)
                self.assertEqual(self.env["product.product"].search_count([]), product_count)

    def test_no_accrual_without_configured_account(self):
        self.pos_config.tip_payable_account_id = False
        self.assertFalse(self._tip_items(self._invoice()))

    def test_other_product_is_not_a_tip(self):
        self.assertFalse(self._tip_items(self._invoice(product=self.product3)))

    def test_zero_tip_does_not_create_empty_accounting_items(self):
        self.assertFalse(self._tip_items(self._invoice(amount=0)))

    def test_reset_edit_and_repost_does_not_duplicate(self):
        invoice = self._invoice()
        invoice.button_draft()
        self.assertFalse(self._tip_items(invoice))
        invoice.invoice_line_ids.price_unit = 22.4
        invoice.action_post()
        self._assert_accrual(invoice, 20.0)
        self.assertAlmostEqual(invoice.amount_total, 22.4, places=2)

    def test_credit_note_preserves_original_accounts_after_pos_changes(self):
        invoice = self._invoice()
        self.pos_config.tip_payable_account_id = self.payable.copy({"code": "TIPNEW"})
        refund = invoice._reverse_moves()[0]
        refund.invoice_line_ids.quantity = 0.5
        refund.action_post()
        self._assert_accrual(refund, -4.46)

    def test_cancel_and_reverse_uses_native_reversal_without_duplication(self):
        invoice = self._invoice()
        refund = invoice._reverse_moves(cancel=True)[0]
        self._assert_accrual(refund, -8.93)
        self.assertEqual(refund.state, "posted")

    def test_pos_refund_preserves_original_snapshot(self):
        invoice = self._invoice()
        self.pos_config.tip_payable_account_id = False
        order = self._order(refunded_line=invoice.pos_order_ids.lines)
        refund = order._create_invoice(order._prepare_invoice_vals())
        refund.action_post()
        self._assert_accrual(refund, -8.93)

    def test_ordinary_copy_does_not_inherit_tip_accounting(self):
        invoice = self._invoice()
        duplicate = invoice.copy()
        duplicate.action_post()
        self.assertFalse(duplicate.mayan_tip_product_id)
        self.assertFalse(self._tip_items(duplicate))

    def test_foreign_currency_uses_actual_invoice_balance(self):
        currency = self.env.ref("base.EUR")
        if currency == self.env.company.currency_id:
            currency = self.env.ref("base.USD")
        currency.active = True
        self.env["res.currency.rate"].create({
            "currency_id": currency.id,
            "company_id": self.env.company.id,
            "name": fields.Date.today(),
            "rate": 2.0,
        })
        invoice = self._invoice(post=False)
        invoice.currency_id = currency
        invoice.action_post()
        self._assert_accrual(invoice, 8.93)
        expense = self._tip_items(invoice).filtered(
            lambda line: line.mayan_tip_line_role == "expense"
        )
        self.assertEqual(expense.currency_id, currency)
        self.assertEqual(expense.balance, -invoice.invoice_line_ids.balance)

    def test_supplier_payable_account_is_rejected(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.pos_config.tip_payable_account_id = self.company_data["default_account_payable"]

    def test_other_company_account_is_rejected(self):
        other = self.payable.copy({
            "code": "TIPOTHER",
            "company_ids": [Command.set(self.company_data_2["company"].ids)],
        })
        with self.assertRaises(UserError), self.cr.savepoint():
            self.pos_config.tip_payable_account_id = other

    def test_any_liability_as_income_blocks_new_invoice(self):
        for account in (self.payable, self.payable.copy({"code": "TIPDIFFERENT"})):
            with self.subTest(account=account.code):
                invoice = self._invoice(post=False)
                invoice.invoice_line_ids.account_id = account
                with self.assertRaisesRegex(UserError, "Cuenta de ingresos del producto"), self.cr.savepoint():
                    invoice.action_post()

    def test_native_pos_tip_from_previous_version_refunds_to_same_account(self):
        self.tip.write({
            "property_account_income_id": self.payable.id,
            "property_account_expense_id": self.payable.id,
        })
        invoice = self._invoice(post=False)
        # Reproduce an invoice already posted by 18.0.1.0.2.
        with patch.object(type(invoice), "_mayan_prepare_tip_lines", return_value=[]):
            invoice.action_post()
        self.assertEqual(invoice.invoice_line_ids.account_id, self.payable)
        self.assertEqual(invoice.line_ids.filtered(lambda line: line.account_id == self.payable),
                         invoice.invoice_line_ids)
        self.assertAlmostEqual(invoice.invoice_line_ids.amount_currency, -8.93, places=2)
        self.assertAlmostEqual(invoice.amount_total, 10.0, places=2)
        self.assertAlmostEqual(invoice.amount_tax, 1.07, places=2)
        self.assertFalse(self._tip_items(invoice))

        self.tip.property_account_income_id = self.income
        self.pos_config.tip_payable_account_id = False
        order = self._order(refunded_line=invoice.pos_order_ids.lines)
        refund = order._create_invoice(order._prepare_invoice_vals())
        refund.action_post()
        self.assertEqual(refund.invoice_line_ids.account_id, self.payable)
        self.assertAlmostEqual(refund.invoice_line_ids.amount_currency, 8.93, places=2)
        self.assertFalse(self._tip_items(refund))

    def test_settings_write_to_selected_pos(self):
        settings = self.env["res.config.settings"].create({
            "pos_config_id": self.pos_config.id,
            "pos_tip_payable_account_id": self.payable.id,
        })
        self.assertEqual(settings.pos_tip_payable_account_id, self.pos_config.tip_payable_account_id)
