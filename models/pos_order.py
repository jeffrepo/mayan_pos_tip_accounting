from odoo import models, _
from odoo.exceptions import UserError


class PosOrder(models.Model):
    _inherit = "pos.order"

    def _prepare_invoice_vals(self):
        vals = super()._prepare_invoice_vals()
        self.ensure_one()

        # A POS refund must reverse the original configuration, even if the POS
        # has since changed accounts, product, or disabled tip accounting.
        if vals.get("reversed_entry_id"):
            original = self.env["account.move"].browse(vals["reversed_entry_id"])
            vals.update(original._mayan_tip_snapshot_values())
            return vals

        config = self.config_id.with_company(self.company_id)
        product = config.tip_product_id
        if not config.tip_payable_account_id or not product:
            return vals
        if not self.lines.filtered(lambda line: line.product_id == product):
            return vals

        expense = product.product_tmpl_id.get_product_accounts(
            fiscal_pos=self.fiscal_position_id
        )["expense"]
        if not expense:
            raise UserError(_(
                "Configure la cuenta de gasto del producto de propina '%s' "
                "o de su categoría antes de facturar.", product.display_name
            ))
        vals.update({
            "mayan_tip_product_id": product.id,
            "mayan_tip_expense_account_id": expense.id,
            "mayan_tip_payable_account_id": config.tip_payable_account_id.id,
        })
        return vals
