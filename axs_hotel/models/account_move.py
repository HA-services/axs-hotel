from odoo import fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    axh_booking_id = fields.Many2one('axh.booking', 'Hotel Booking', copy=False, index=True, readonly=True)
    axh_is_advance = fields.Boolean('Booking Advance', copy=False, readonly=True)

    def _invoice_paid_hook(self):
        res = super()._invoice_paid_hook()
        self.filtered('axh_is_advance').axh_booking_id.sudo()._on_advance_paid()
        return res
