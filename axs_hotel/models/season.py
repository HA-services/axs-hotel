from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class Season(models.Model):
    _name = 'axh.season'
    _description = 'Seasonal Price'
    _order = 'sequence, date_from'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10, help='When seasons overlap, the first one in this order applies.')
    active = fields.Boolean(default=True)
    hotel_id = fields.Many2one('axh.hotel', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='hotel_id.company_id', store=True)
    date_from = fields.Date('From', required=True)
    date_to = fields.Date('To', required=True, help='Last night included in the season.')
    room_type_ids = fields.Many2many('axh.room.type', string='Room Types', help='Empty means all room types.')
    adjust_type = fields.Selection([('fixed', 'Fixed price per night'), ('percent', 'Change of the base price (%)')],
                                   required=True, default='percent')
    value = fields.Float(required=True, help='Price per night, or percentage added (negative for a discount).')
    min_nights = fields.Integer('Minimum Stay (nights)', default=0)

    @api.constrains('date_from', 'date_to', 'adjust_type', 'value')
    def _check_values(self):
        for season in self:
            if season.date_to < season.date_from:
                raise ValidationError(_('The season ends before it starts.'))
            if season.adjust_type == 'fixed' and season.value < 0:
                raise ValidationError(_('A fixed season price cannot be negative.'))
            if season.adjust_type == 'percent' and season.value <= -100:
                raise ValidationError(_('A season cannot reduce the price by 100 percent or more.'))

    @api.model
    def _for_stay(self, hotel, date_from, date_to):
        """Seasons of the hotel overlapping the nights from ``date_from`` to the night before ``date_to``."""
        return self.search([('hotel_id', '=', hotel.id), ('date_from', '<', date_to), ('date_to', '>=', date_from)])

    def _match(self, room_type, day):
        for season in self:
            if season.date_from <= day <= season.date_to and (
                    not season.room_type_ids or room_type in season.room_type_ids):
                return season
        return self.browse()
