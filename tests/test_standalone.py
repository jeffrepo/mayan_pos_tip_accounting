"""Exercise the real addon methods with in-memory records, without an Odoo DB.

These tests check accounting values and routing, not ORM behavior. The separate
test_tip_accounting.py suite verifies invoices, taxes and the ORM in Odoo 18.
"""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest


ROOT = Path(__file__).resolve().parents[1]


class UserError(Exception):
    pass


class ValidationError(UserError):
    pass


class Records(list):
    def filtered(self, predicate):
        if isinstance(predicate, str):
            return Records(item for item in self if getattr(item, predicate, False))
        return Records(item for item in self if predicate(item))

    def __getattr__(self, name):
        result = Records()
        for item in self:
            value = getattr(item, name)
            result.extend(value if isinstance(value, list) else [value])
        return result

    def unlink(self):
        for item in list(self):
            item.owner.line_ids.remove(item)


class Model:
    def __init__(self, **values):
        self.__dict__.update(values)

    def __iter__(self):
        yield self

    def __getitem__(self, key):
        return getattr(self, key)

    def ensure_one(self):
        pass

    def with_company(self, company):
        return self

    def filtered(self, predicate):
        return Records([self]).filtered(predicate)

    def _stock_account_prepare_anglo_saxon_out_lines_vals(self):
        return list(getattr(self, "native_stock_lines", []))

    def _post(self, soft=True):
        return self

    def _prepare_invoice_vals(self):
        return dict(self.base_invoice_values)

    def _reverse_moves(self, default_values_list=None, cancel=False):
        return default_values_list, cancel


class Empty:
    id = False

    def __bool__(self):
        return False


def translation(message, *args, **kwargs):
    return message % (kwargs or args) if args or kwargs else message


def load_models():
    odoo = ModuleType("odoo")
    odoo.Command = SimpleNamespace(CREATE=0)
    odoo.models = SimpleNamespace(Model=Model, TransientModel=Model)
    odoo.fields = SimpleNamespace(
        Many2one=lambda *a, **k: None, Selection=lambda *a, **k: None,
    )
    odoo.api = SimpleNamespace(constrains=lambda *args: lambda function: function)
    odoo._ = translation
    errors = ModuleType("odoo.exceptions")
    errors.UserError, errors.ValidationError = UserError, ValidationError
    modules = {}
    old = {key: sys.modules.get(key) for key in ("odoo", "odoo.exceptions")}
    try:
        sys.modules.update({"odoo": odoo, "odoo.exceptions": errors})
        for name in ("account_move", "pos_order", "pos_config"):
            spec = importlib.util.spec_from_file_location(name, ROOT / "models" / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            modules[name] = module
    finally:
        for key, value in old.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value
    return modules


MODELS = load_models()


def account(identifier, kind):
    return SimpleNamespace(id=identifier, account_type=kind, deprecated=False,
                           display_name=f"Cuenta {identifier}")


def fixture(amount=-8.93, balance=None):
    currency = SimpleNamespace(id=1, is_zero=lambda amount: abs(amount) < 0.005)
    expense = account(100, "expense")
    payable = account(200, "liability_current")
    product = SimpleNamespace(id=300, display_name="Propinas")
    product.product_tmpl_id = SimpleNamespace(
        get_product_accounts=lambda **kwargs: {"expense": expense},
    )
    source = SimpleNamespace(
        id=400, product_id=product, display_type="product", amount_currency=amount,
        balance=amount if balance is None else balance, currency_id=currency,
        account_id=account(500, "income"), analytic_distribution={"8": 100},
        mayan_tip_line_role=False,
    )
    move = MODELS["account_move"].AccountMove(
        id=600, state="draft", move_type="out_invoice", reversed_entry_id=False,
        mayan_tip_product_id=product, mayan_tip_expense_account_id=expense,
        mayan_tip_payable_account_id=payable, invoice_line_ids=Records([source]),
        currency_id=currency, company_currency_id=currency,
        commercial_partner_id=SimpleNamespace(id=700), line_ids=Records([source]),
        env=SimpleNamespace(context={}),
    )
    config = MODELS["pos_config"].PosConfig(
        tip_product_id=product, tip_payable_account_id=payable,
    )
    order = MODELS["pos_order"].PosOrder(
        company_id=1, config_id=config, fiscal_position_id=False,
        lines=Records([source]), base_invoice_values={"move_type": "out_invoice"},
    )
    return move, source, config, order


class TestStandaloneAccounting(unittest.TestCase):
    def test_pdf_net_amount_and_balanced_pair(self):
        move, source, _, _ = fixture()
        debit, credit = move._mayan_prepare_tip_lines()
        self.assertEqual((debit["balance"], credit["balance"]), (8.93, -8.93))
        self.assertEqual((debit["account_id"], credit["account_id"]), (100, 200))
        self.assertEqual(debit["analytic_distribution"], {"8": 100})
        self.assertNotIn("analytic_distribution", credit)
        for values in (debit, credit):
            self.assertEqual(values["tax_ids"], [])
            self.assertFalse(values["product_id"])
            self.assertEqual(values["display_type"], "cogs")
            self.assertEqual(values["cogs_origin_id"], source.id)
        self.assertEqual(source.amount_currency, -8.93)

    def test_foreign_currency_preserves_the_invoices_actual_rate_and_rounding(self):
        move, _, _, _ = fixture(amount=-8.93, balance=-68.74)
        debit, credit = move._mayan_prepare_tip_lines()
        self.assertEqual(debit["amount_currency"], 8.93)
        self.assertEqual(debit["balance"], 68.74)
        self.assertEqual(credit["amount_currency"], -8.93)
        self.assertEqual(credit["balance"], -68.74)

    def test_refund_and_negative_invoice_line_reverse_the_signs(self):
        for move_type in ("out_invoice", "out_refund"):
            with self.subTest(move_type=move_type):
                move, _, _, _ = fixture(amount=4.46)
                move.move_type = move_type
                debit, credit = move._stock_account_prepare_anglo_saxon_out_lines_vals()
                self.assertEqual(debit["balance"], -4.46)
                self.assertEqual(credit["balance"], 4.46)

    def test_zero_tip_and_other_product_are_ignored(self):
        for amount, same_product in ((0, True), (-8.93, False)):
            move, source, _, _ = fixture(amount=amount)
            if not same_product:
                source.product_id = SimpleNamespace(id=301)
            self.assertEqual(move._mayan_prepare_tip_lines(), [])

    def test_no_side_effects_on_stock_costs_or_other_move_types(self):
        move, _, _, _ = fixture()
        stock = {"account_id": 999, "balance": 75}
        move.native_stock_lines = [stock]
        self.assertEqual(move._stock_account_prepare_anglo_saxon_out_lines_vals()[0], stock)
        for move_type in ("entry", "in_invoice", "in_refund"):
            move.move_type = move_type
            self.assertEqual(move._stock_account_prepare_anglo_saxon_out_lines_vals(), [stock])
        move.move_type, move.state = "out_invoice", "posted"
        self.assertEqual(move._stock_account_prepare_anglo_saxon_out_lines_vals(), [stock])

    def test_invalid_accounts_are_rejected(self):
        for field, kind in (
            ("mayan_tip_expense_account_id", "income"),
            ("mayan_tip_payable_account_id", "liability_payable"),
        ):
            move, _, _, _ = fixture()
            getattr(move, field).account_type = kind
            with self.assertRaises(UserError):
                move._mayan_prepare_tip_lines()
        move, source, _, _ = fixture()
        source.account_id.account_type = "liability_current"
        with self.assertRaises(UserError):
            move._mayan_prepare_tip_lines()

    def test_direct_payable_blocks_new_invoice_until_income_account_is_set(self):
        move, tip, _, _ = fixture(amount=-1.16)
        income = tip.account_id
        tip.account_id = move.mayan_tip_payable_account_id
        with self.assertRaisesRegex(UserError, "Cuenta de ingresos del producto"):
            move._mayan_prepare_tip_lines()

        tip.account_id = income
        expense, payable = move._mayan_prepare_tip_lines()
        self.assertEqual((tip.balance, expense["balance"], payable["balance"]), (-1.16, 1.16, -1.16))
        self.assertEqual((tip.account_id.id, expense["account_id"], payable["account_id"]), (500, 100, 200))

    def test_refund_for_legacy_direct_tip_has_no_accrual_to_reverse(self):
        original, tip, _, _ = fixture(amount=-1.16)
        tip.account_id = original.mayan_tip_payable_account_id
        refund, refunded_tip, _, _ = fixture(amount=1.16)
        refund.move_type = "out_refund"
        refund.reversed_entry_id = original
        refund.mayan_tip_product_id = refunded_tip.product_id = tip.product_id
        refund.mayan_tip_payable_account_id = refunded_tip.account_id = tip.account_id
        refund.mayan_tip_expense_account_id = Empty()
        self.assertEqual(refund._mayan_prepare_tip_lines(), [])
        self.assertEqual(refunded_tip.balance, 1.16)

    def test_post_cleanup_only_removes_our_draft_items(self):
        for state, cancelling, expected in (
            ("draft", False, 1), ("posted", False, 3), ("draft", True, 3),
        ):
            move, _, _, _ = fixture()
            move.state = state
            move.env.context["move_reverse_cancel"] = cancelling
            move.line_ids.extend([
                SimpleNamespace(owner=move, mayan_tip_line_role="expense"),
                SimpleNamespace(owner=move, mayan_tip_line_role="payable"),
            ])
            move._post()
            self.assertEqual(len(move.line_ids), expected)

    def test_snapshot_reuses_existing_product_and_accounts(self):
        move, _, _, order = fixture()
        vals = order._prepare_invoice_vals()
        self.assertEqual(vals, {"move_type": "out_invoice", **move._mayan_tip_snapshot_values()})

    def test_unconfigured_pos_is_opt_in(self):
        _, _, config, order = fixture()
        config.tip_payable_account_id = Empty()
        self.assertEqual(order._prepare_invoice_vals(), {"move_type": "out_invoice"})

    def test_missing_expense_is_an_actionable_error(self):
        move, _, config, order = fixture()
        config.tip_product_id.product_tmpl_id.get_product_accounts = lambda **kw: {"expense": Empty()}
        self.assertFalse(order._prepare_invoice_vals()["mayan_tip_expense_account_id"])
        move.mayan_tip_expense_account_id = Empty()
        with self.assertRaisesRegex(UserError, "cuenta de gasto"):
            move._mayan_prepare_tip_lines()

    def test_pos_refund_reuses_snapshot_even_when_config_disabled(self):
        move, _, config, order = fixture()
        order.base_invoice_values.update(move_type="out_refund", reversed_entry_id=move.id)
        order.env = {"account.move": SimpleNamespace(browse=lambda identifier: move)}
        config.tip_payable_account_id = Empty()
        self.assertEqual(order._prepare_invoice_vals()["mayan_tip_payable_account_id"], 200)

    def test_pos_refund_for_direct_tip_carries_the_original_payable_account(self):
        move, source, _, order = fixture()
        source.account_id = move.mayan_tip_payable_account_id
        order.env = {"account.move": SimpleNamespace(browse=lambda identifier: move)}
        order.base_invoice_values.update(
            move_type="out_refund", reversed_entry_id=move.id,
            invoice_line_ids=[(0, 0, {"product_id": 300}), (0, 0, {"product_id": 301})],
        )
        tip, other = order._prepare_invoice_vals()["invoice_line_ids"]
        self.assertEqual(tip[2]["account_id"], move.mayan_tip_payable_account_id.id)
        self.assertNotIn("account_id", other[2])

    def test_credit_note_defaults_preserve_snapshot_without_mutating_input(self):
        move, _, _, _ = fixture()
        caller_defaults = [{"ref": "Devolución parcial"}]
        result, cancel = move._reverse_moves(default_values_list=caller_defaults)
        self.assertEqual(caller_defaults, [{"ref": "Devolución parcial"}])
        self.assertEqual(result[0]["mayan_tip_payable_account_id"], 200)
        self.assertFalse(cancel)

    def test_config_rejects_payable_type_and_missing_product(self):
        _, _, config, _ = fixture()
        config._check_tip_payable_account()
        config.tip_payable_account_id.account_type = "liability_payable"
        with self.assertRaises(ValidationError):
            config._check_tip_payable_account()
        config.tip_payable_account_id.account_type = "liability_current"
        config.tip_product_id = Empty()
        with self.assertRaises(ValidationError):
            config._check_tip_payable_account()


if __name__ == "__main__":
    unittest.main(verbosity=2)
