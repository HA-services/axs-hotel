from odoo import fields, models


class MealReport(models.TransientModel):
    _name = 'axh.meal.report'
    _description = 'Meal Preparation Report'

    hotel_id = fields.Many2one('axh.hotel', required=True, default=lambda self: self.env['axh.hotel'].search([], limit=1))
    date = fields.Date(required=True, default=fields.Date.context_today)

    def _rows(self):
        self.ensure_one()
        rows = []
        for meal, persons in self.env['axh.meal']._to_prepare(self.hotel_id, self.date):
            rows.append({'meal': meal.name, 'time': dict(meal._fields['meal_time'].selection)[meal.meal_time],
                         'persons': persons})
        return rows

    def action_print(self):
        return self.env.ref('axs_hotel.action_report_meals').report_action(self, config=False)
