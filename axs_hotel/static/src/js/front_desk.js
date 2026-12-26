/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const DAY = 86400000;

export class AxhFrontDesk extends Component {
    static template = "axs_hotel.FrontDesk";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, hotelId: null, dateFrom: null, days: 14, loading: true });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("axh.dashboard", "get_data", [], {
            hotel_id: this.state.hotelId,
            date_from: this.state.dateFrom,
            days: this.state.days,
        });
        this.state.data = data;
        this.state.hotelId = data.hotel_id;
        this.state.dateFrom = data.date_from;
        this.state.loading = false;
    }

    index(dateString) {
        return Math.round((Date.parse(dateString + "T00:00:00Z") - Date.parse(this.state.dateFrom + "T00:00:00Z")) / DAY);
    }

    shift(step) {
        const date = new Date(this.state.dateFrom + "T00:00:00Z");
        date.setUTCDate(date.getUTCDate() + step);
        this.state.dateFrom = date.toISOString().slice(0, 10);
        this.load();
    }

    goToday() {
        this.state.dateFrom = null;
        this.load();
    }

    setDays(days) {
        this.state.days = days;
        this.load();
    }

    onHotel(ev) {
        this.state.hotelId = parseInt(ev.target.value);
        this.load();
    }

    onDate(ev) {
        if (ev.target.value) {
            this.state.dateFrom = ev.target.value;
            this.load();
        }
    }

    get gridStyle() {
        return `grid-template-columns: 9rem repeat(${this.state.data.days}, minmax(2.6rem, 1fr));`;
    }

    dayLabel(dateString) {
        const date = new Date(dateString + "T00:00:00Z");
        return { day: date.getUTCDate(), weekday: date.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" }) };
    }

    stayStyle(stay, row) {
        const start = this.index(stay.from) + 2;
        const end = this.index(stay.to) + 2;
        return `grid-row: ${row}; grid-column: ${start} / ${end};`;
    }

    openBooking(bookingId) {
        this.action.doAction({ type: "ir.actions.act_window", res_model: "axh.booking", res_id: bookingId,
            views: [[false, "form"]], target: "current" });
    }

    newBooking(dateString) {
        const date = new Date(dateString + "T00:00:00Z");
        date.setUTCDate(date.getUTCDate() + 1);
        this.action.doAction({ type: "ir.actions.act_window", res_model: "axh.booking", views: [[false, "form"]],
            target: "current", context: { default_hotel_id: this.state.hotelId, default_checkin_date: dateString,
                default_checkout_date: date.toISOString().slice(0, 10) } });
    }

    money(value) {
        const currency = (this.state.data.owner && this.state.data.owner.currency) || "";
        return `${currency} ${Number(value || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`.trim();
    }
}

registry.category("actions").add("axh_front_desk", AxhFrontDesk);
