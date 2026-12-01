from odoo import Command, models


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
            if payable := original._mayan_direct_tip_account():
                # POS refunds rebuild invoice lines using the current product setup.
                # Restore the original account when the tip was posted directly.
                tip_product_id = original.mayan_tip_product_id.id
                for command, _, line_vals in vals.get("invoice_line_ids", []):
                    if command == Command.CREATE and line_vals.get("product_id") == tip_product_id:
                        line_vals["account_id"] = payable.id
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
        # The posting hook validates the accounts on nonzero tip lines.
        vals.update({
            "mayan_tip_product_id": product.id,
            "mayan_tip_expense_account_id": expense.id if expense else False,
            "mayan_tip_payable_account_id": config.tip_payable_account_id.id,
        })
        return vals
