from odoo import fields, models, _
from odoo.exceptions import UserError


TIP_SNAPSHOT_FIELDS = (
    "mayan_tip_product_id",
    "mayan_tip_expense_account_id",
    "mayan_tip_payable_account_id",
)


class AccountMove(models.Model):
    _inherit = "account.move"

    # Preserve the accounts used by each invoice. Ordinary invoice copies do
    # not inherit POS accounting; credit notes explicitly inherit the snapshot.
    mayan_tip_product_id = fields.Many2one(
        "product.product", copy=False, readonly=True, check_company=True,
        ondelete="restrict",
    )
    mayan_tip_expense_account_id = fields.Many2one(
        "account.account", copy=False, readonly=True, check_company=True,
        ondelete="restrict",
    )
    mayan_tip_payable_account_id = fields.Many2one(
        "account.account", copy=False, readonly=True, check_company=True,
        ondelete="restrict",
    )

    def _mayan_tip_snapshot_values(self):
        self.ensure_one()
        return {name: self[name].id for name in TIP_SNAPSHOT_FIELDS}

    def _reverse_moves(self, default_values_list=None, cancel=False):
        defaults = default_values_list or [{} for move in self]
        defaults = [
            {**values, **move._mayan_tip_snapshot_values()}
            for move, values in zip(self, defaults)
        ]
        return super()._reverse_moves(default_values_list=defaults, cancel=cancel)

    def _post(self, soft=True):
        if not self.env.context.get("move_reverse_cancel"):
            # Scheduled/draft invoices can be posted again after an edit.
            # Only our own draft items may be rebuilt; never touch posted ones.
            self.filtered(lambda move: move.state == "draft").line_ids.filtered(
                "mayan_tip_line_role"
            ).unlink()
        return super()._post(soft=soft)

    def _stock_account_prepare_anglo_saxon_out_lines_vals(self):
        vals = super()._stock_account_prepare_anglo_saxon_out_lines_vals()
        # stock_account invokes this hook for all invoices, also when the
        # company does not use Anglo-Saxon accounting. Its cogs lifecycle
        # excludes these items from invoice totals/taxes and removes them on
        # reset to draft. Cancel-and-reverse copies and reverses them natively.
        for move in self:
            if move.state != "draft" or move.move_type not in ("out_invoice", "out_refund"):
                continue
            if not move.mayan_tip_product_id:
                continue
            vals.extend(move._mayan_prepare_tip_lines())
        return vals

    def _mayan_tip_invoice_lines(self):
        self.ensure_one()
        return self.invoice_line_ids.filtered(
            lambda line: line.display_type == "product"
            and line.product_id == self.mayan_tip_product_id
            and (not self.currency_id.is_zero(line.amount_currency)
                 or not self.company_currency_id.is_zero(line.balance))
        )

    def _mayan_prepare_tip_lines(self):
        lines = self._mayan_tip_invoice_lines()
        if not lines:
            return []
        payable = self.mayan_tip_payable_account_id
        if not payable or payable.deprecated or payable.account_type != "liability_current":
            raise UserError(_(
                "La cuenta de propinas por pagar debe estar activa y ser de tipo "
                "Pasivos corrientes. Revise la configuración del punto de venta."
            ))

        # A tip posted directly to this liability already has its payable entry.
        lines = lines.filtered(lambda line: line.account_id != payable)
        if not lines:
            return []
        if any(line.account_id.account_type not in ("income", "income_other") for line in lines):
            raise UserError(_(
                "La línea de propina debe usar una cuenta de tipo Ingresos u Otros ingresos, "
                "o la misma cuenta de propinas por pagar configurada en el punto de venta."
            ))
        expense = self.mayan_tip_expense_account_id
        if not expense or expense.deprecated or expense.account_type not in (
            "expense", "expense_depreciation", "expense_direct_cost"
        ):
            raise UserError(_(
                "El producto de propina debe tener una cuenta de gasto activa "
                "en el producto o en su categoría."
            ))
        vals = []
        for line in lines:
            common = {
                "move_id": self.id,
                "currency_id": line.currency_id.id,
                "partner_id": self.commercial_partner_id.id,
                "display_type": "cogs",
                "cogs_origin_id": line.id,
                # No product or quantity: these are accounting items, not
                # additional sales, stock costs, or taxable invoice lines.
                "product_id": False,
                "quantity": 0.0,
                "price_unit": 0.0,
                "tax_ids": [],
            }
            # Reuse the actual untaxed amounts and exchange rate already
            # rounded by Odoo. Refunds and negative invoice lines invert the
            # signs automatically; never recalculate the tip percentage here.
            vals.extend([
                {
                    **common,
                    "name": _("Propina (gasto)"),
                    "account_id": expense.id,
                    "balance": -line.balance,
                    "amount_currency": -line.amount_currency,
                    "analytic_distribution": line.analytic_distribution,
                    "mayan_tip_line_role": "expense",
                },
                {
                    **common,
                    "name": _("Propinas por pagar"),
                    "account_id": payable.id,
                    "balance": line.balance,
                    "amount_currency": line.amount_currency,
                    "mayan_tip_line_role": "payable",
                },
            ])
        return vals


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    mayan_tip_line_role = fields.Selection(
        [("expense", "Gasto de propina"), ("payable", "Propinas por pagar")],
        readonly=True,
    )
