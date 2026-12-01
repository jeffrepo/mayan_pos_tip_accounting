from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PosConfig(models.Model):
    _inherit = "pos.config"

    tip_payable_account_id = fields.Many2one(
        "account.account",
        string="Cuenta de propinas por pagar",
        domain="[('deprecated', '=', False), ('account_type', '=', 'liability_current')]",
        check_company=True,
        ondelete="restrict",
        help="Activa el registro del gasto y el pasivo de las propinas en las facturas "
        "de este punto de venta. Seleccione una cuenta de Pasivos corrientes. "
        "El producto y el porcentaje de propina son los que ya están configurados.",
    )

    @api.constrains("tip_payable_account_id", "tip_product_id")
    def _check_tip_payable_account(self):
        for config in self:
            account = config.tip_payable_account_id
            if not account:
                continue
            if account.deprecated or account.account_type != "liability_current":
                raise ValidationError(_(
                    "La cuenta de propinas por pagar debe ser una cuenta activa "
                    "de tipo Pasivos corrientes."
                ))
            if not config.tip_product_id:
                raise ValidationError(_(
                    "Seleccione el producto de propina existente antes de configurar "
                    "la cuenta de propinas por pagar."
                ))
