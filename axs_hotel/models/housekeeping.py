from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HousekeepingTask(models.Model):
    _name = 'axh.housekeeping.task'
    _description = 'Housekeeping Task'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date desc, priority desc, room_id'

    name = fields.Char(compute='_compute_name', store=True)
    room_id = fields.Many2one('axh.room', required=True, index=True)
    hotel_id = fields.Many2one(related='room_id.hotel_id', store=True, index=True)
    company_id = fields.Many2one(related='room_id.company_id', store=True)
    floor = fields.Char(related='room_id.floor', store=True)
    booking_id = fields.Many2one('axh.booking')
    date = fields.Date(required=True, default=fields.Date.context_today, index=True)
    task_type = fields.Selection([('daily', 'Daily Cleaning'), ('checkout', 'Check-out Cleaning'),
                                  ('manual', 'Other')], 'Type', required=True, default='manual')
    priority = fields.Selection([('0', 'Normal'), ('1', 'Urgent')], default='0')
    state = fields.Selection([('todo', 'To Do'), ('in_progress', 'In Progress'), ('done', 'Done'),
                              ('cancel', 'Cancelled')], default='todo', required=True, tracking=True, index=True)
    user_id = fields.Many2one('res.users', 'Assigned To', tracking=True, index=True)
    line_ids = fields.One2many('axh.housekeeping.line', 'task_id', 'Checklist')
    progress = fields.Integer(compute='_compute_progress')
    note = fields.Text()
    done_at = fields.Datetime(readonly=True)

    @api.depends('room_id', 'task_type', 'date')
    def _compute_name(self):
        labels = dict(self._fields['task_type'].selection)
        for task in self:
            task.name = '%s %s' % (labels.get(task.task_type, ''), task.room_id.name or '')

    @api.depends('line_ids.done')
    def _compute_progress(self):
        for task in self:
            total = len(task.line_ids)
            task.progress = int(100 * len(task.line_ids.filtered('done')) / total) if total else 0

    @api.model_create_multi
    def create(self, vals_list):
        tasks = super().create(vals_list)
        for task in tasks.filtered(lambda t: not t.line_ids):
            task.line_ids = [(0, 0, {'item_id': item.id}) for item in task.room_id.hotel_id.cleaning_item_ids]
        tasks.filtered(lambda t: t.task_type != 'manual').room_id.write({'cleaning_state': 'dirty'})
        return tasks

    @api.model
    def _create_for_rooms(self, rooms, task_type, booking=None, day=None):
        day = day or fields.Date.context_today(self)
        existing = self.search([('room_id', 'in', rooms.ids), ('date', '=', day), ('state', '!=', 'cancel'),
                                ('task_type', '=', task_type)])
        vals = []
        for room in rooms - existing.room_id:
            team = room.hotel_id.housekeeper_ids
            vals.append({'room_id': room.id, 'task_type': task_type, 'date': day,
                         'booking_id': booking.id if booking else False,
                         'priority': '1' if task_type == 'checkout' else '0',
                         'user_id': team[:1].id if len(team) == 1 else False})
        return self.create(vals)

    def action_start(self):
        self.write({'state': 'in_progress', 'user_id': self.user_id.id or self.env.user.id})

    def action_done(self):
        for task in self:
            if task.state in ('done', 'cancel'):
                continue
            task.line_ids.write({'done': True})
            task.write({'state': 'done', 'done_at': fields.Datetime.now(), 'user_id': task.user_id.id or self.env.uid})
            open_tasks = self.search_count([('room_id', '=', task.room_id.id), ('state', 'in', ('todo', 'in_progress'))])
            if not open_tasks:
                task.room_id.sudo().cleaning_state = 'clean'

    def action_cancel(self):
        if self.filtered(lambda t: t.state == 'done'):
            raise UserError(_('Done tasks cannot be cancelled.'))
        self.write({'state': 'cancel'})

    @api.model
    def _cron_daily(self):
        """Daily cleaning of occupied rooms for hotels working with daily cleaning."""
        today = fields.Date.context_today(self)
        hotels = self.env['axh.hotel'].search([('housekeeping_mode', 'in', ('daily', 'both'))])
        lines = self.env['axh.booking.line'].search([
            ('hotel_id', 'in', hotels.ids), ('state', '=', 'checked_in'), ('room_id', '!=', False),
            ('date_from', '<', today), ('date_to', '>', today)])
        for line in lines:
            self._create_for_rooms(line.room_id, 'daily', line.booking_id, today)
        return True


class HousekeepingLine(models.Model):
    _name = 'axh.housekeeping.line'
    _description = 'Housekeeping Checklist Line'
    _order = 'sequence, id'

    task_id = fields.Many2one('axh.housekeeping.task', required=True, ondelete='cascade', index=True)
    item_id = fields.Many2one('axh.cleaning.item', required=True)
    sequence = fields.Integer(related='item_id.sequence', store=True)
    done = fields.Boolean()
