//! Settings → Network (mockup `SettingsNetwork`): how the printer is connected, the Wi-Fi networks it sees with their
//! signal, band, and lock, and joining one, as VO UI's Settings → Network does through the status service. A scan and
//! a join are refused during a print, with the printer's reason shown.

use super::{para, Act, Local};
use crate::data::state::State;
use crate::data::system::Network;
use crate::data::wifi::{self, Wifi};
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, Tone, BOLD, CONTROL, SEMIBOLD};

const GAP: f32 = 12.0;
const ROW: f32 = 62.0;
const BAR_ICONS: [Icon; 5] = [Icon::WifiZero, Icon::WifiLow, Icon::WifiHigh, Icon::Wifi, Icon::Wifi];

/// A network's signal icon, as VO UI picks it.
pub fn signal_icon(signal: Option<i64>) -> Icon {
    BAR_ICONS[wifi::bars(signal) as usize]
}

/// The lines over the list: a join running or its outcome, why scanning isn't available, and failures.
fn notices(n: &Network, w: &Wifi, theme: &crate::gfx::color::Theme) -> Vec<(String, Color, bool)> {
    let mut out = Vec::new();
    let busy = w.scan_state == "scanning" || n.starting;
    let joining = w.join.state == "joining";
    let ssid = w.join.ssid.clone().unwrap_or_default();
    if joining {
        let text = if n.lost {
            format!("Joining {ssid}… The screen can't reach the printer's services while it changes networks. If {ssid} doesn't work, the printer goes back to its network within two minutes.")
        } else {
            format!(
                "Joining {ssid}… This takes up to a minute. The printer stays on its network until {ssid} connects."
            )
        };
        out.push((text, theme.accent_ink, false));
    } else if matches!(w.join.state.as_str(), "joined" | "failed") && w.join.finished_at != n.dismissed {
        let (text, ok) = wifi::join_outcome(&w.join);
        out.push((text, if ok { theme.good } else { theme.bad }, true));
    }
    if !w.scan_allowed && !busy && !joining && !w.blocked_by.is_empty() {
        out.push((wifi::blocked_text(&w.blocked_by), theme.ink_3, false));
    }
    if !n.error.is_empty() && !n.lost {
        out.push((n.error.clone(), theme.bad, false));
    }
    if w.scan_state == "failed" {
        out.push((format!("The scan didn't finish: {}", w.scan_error.clone().unwrap_or_default()), theme.warn, false));
    }
    out
}

pub fn draw(ui: &mut Ui<Action>, s: &State, local: &Local) {
    let c = CONTENT;
    let n = &s.system.network;
    let t = ui.theme.clone();
    let Some(w) = n.wifi.as_ref().filter(|_| !n.absent) else {
        let text = if n.absent {
            "This printer's Valve Oil doesn't list networks. Update Valve Oil to see them here."
        } else if !n.error.is_empty() {
            n.error.as_str()
        } else {
            "Loading…"
        };
        let lines = widgets::wrap(ui, text, &TextStyle::new(15.0, 400), c.w - 32.0, 3).len();
        let r = Rect::new(c.x, c.y, c.w, 32.0 + lines as f32 * lh(15.0));
        widgets::card(ui, r);
        para(ui, r.x + 16.0, r.y + 16.0, r.w - 32.0, text, TextStyle::new(15.0, 400), t.ink_2, 3);
        return;
    };
    let busy = w.scan_state == "scanning" || n.starting;

    // How the printer is connected, and Scan.
    let head = Rect::new(c.x, c.y, c.w, 72.0);
    widgets::card(ui, head);
    let inner = head.inset_xy(16.0, 12.0);
    ui.push(Step::Icon { icon: Icon::Router, x: inner.x, y: inner.center_y() - 11.0, size: 22.0, color: t.ink_2 });
    let (title, sub) = link_text(w);
    let scan_w = 16.0 + 18.0 + 7.0 + ui.measure("Scan", &TextStyle::new(15.0, CONTROL)) + 16.0;
    let tx = inner.x + 22.0 + 12.0;
    let tw = inner.right() - scan_w - 12.0 - tx;
    let top = inner.center_y() - (lh(16.0) + lh(13.0)) / 2.0;
    widgets::text_fit(ui, tx, top, lh(16.0), &title, TextStyle::new(16.0, BOLD), t.ink, tw);
    widgets::text_fit(ui, tx, top + lh(16.0), lh(13.0), &sub, TextStyle::new(13.0, 400), t.ink_2, tw);
    if w.adapter {
        let b = Rect::new(inner.right() - scan_w, inner.center_y() - 24.0, scan_w, 48.0);
        let icon = if busy { Icon::LoaderCircle } else { Icon::RefreshCw };
        let enabled = !busy && w.scan_allowed;
        let label = Label::new("Scan", 15.0).icon(icon, 18.0);
        widgets::button(ui, b, ButtonKind::Plain, label, Action::Settings(Act::Scan), enabled);
    }
    if !w.adapter {
        return;
    }

    // The networks, with what's going on above them.
    let list_top = head.bottom() + GAP;
    let notes = notices(n, w, &t);
    let note_style = TextStyle::new(13.0, 400);
    let note_w = c.w - 32.0 - 44.0;
    let wrapped: Vec<(Vec<String>, Color, bool)> = notes
        .iter()
        .map(|(text, col, close)| (widgets::wrap(ui, text, &note_style, note_w, 3), *col, *close))
        .collect();
    let notes_h: f32 = wrapped.iter().map(|(l, _, _)| l.len() as f32 * lh(13.0) + 8.0).sum::<f32>()
        + if wrapped.is_empty() { 0.0 } else { 16.0 };
    let avail = c.bottom() - list_top - notes_h;
    let fit = (avail / ROW).floor().max(1.0) as usize;
    let total = w.networks.len();
    let per_page = if total > fit { fit.saturating_sub(1).max(1) } else { fit };
    let pages = total.div_ceil(per_page).max(1);
    let page = local.page.min(pages - 1);
    let shown: Vec<&wifi::Network> = w.networks.iter().skip(page * per_page).take(per_page).collect();
    let rows = shown.len().max(1) as f32 + if pages > 1 { 1.0 } else { 0.0 };
    let list = Rect::new(c.x, list_top, c.w, notes_h + rows * ROW);
    widgets::card(ui, list);
    let mut y = list.y;
    if !wrapped.is_empty() {
        y += 8.0;
        for (lines, color, close) in &wrapped {
            let h = lines.len() as f32 * lh(13.0);
            for (i, l) in lines.iter().enumerate() {
                widgets::text(ui, list.x + 16.0, y + 4.0 + i as f32 * lh(13.0), lh(13.0), l, note_style, *color);
            }
            if *close {
                let b = Rect::new(list.right() - 16.0 - 36.0, y + 4.0 + h / 2.0 - 16.0, 36.0, 32.0);
                let label = Label::new("", 13.0).icon(Icon::X, 16.0);
                widgets::button(ui, b, ButtonKind::Plain, label, Action::Settings(Act::DismissJoin), true);
            }
            y += h + 8.0;
        }
        y += 8.0;
    }
    if shown.is_empty() {
        let text = if busy {
            "Looking for networks…"
        } else if w.scan_state == "done" {
            "The printer didn't find any Wi-Fi networks."
        } else {
            "Scan to see the networks the printer can reach."
        };
        if !wrapped.is_empty() {
            line(ui, list.x, y, list.w);
        }
        let style = TextStyle::new(15.0, 400);
        widgets::text(ui, list.x + 16.0, y + (ROW - lh(15.0)) / 2.0, lh(15.0), text, style, t.ink_3);
        return;
    }
    let can_join = w.scan_allowed && !busy && w.join.state != "joining";
    for (i, net) in shown.iter().enumerate() {
        if i > 0 || !wrapped.is_empty() {
            line(ui, list.x, y, list.w);
        }
        network_row(ui, Rect::new(list.x, y, list.w, ROW), net, can_join);
        y += ROW;
    }
    if pages > 1 {
        line(ui, list.x, y, list.w);
        let r = Rect::new(list.x + 16.0, y, list.w - 32.0, ROW);
        let first = page * per_page + 1;
        let last = (first + per_page - 1).min(total);
        let text = format!("{first}–{last} of {total}");
        widgets::text(ui, r.x, r.center_y() - lh(14.0) / 2.0, lh(14.0), &text, TextStyle::new(14.0, 400), t.ink_3);
        let next = Rect::new(r.right() - 96.0, r.center_y() - 22.0, 96.0, 44.0);
        let prev = Rect::new(next.x - 8.0 - 96.0, next.y, 96.0, 44.0);
        let label = Label::new("Back", 15.0);
        widgets::button(
            ui,
            prev,
            ButtonKind::Plain,
            label,
            Action::Settings(Act::Page(page.saturating_sub(1))),
            page > 0,
        );
        let label = Label::new("More", 15.0);
        widgets::button(ui, next, ButtonKind::Plain, label, Action::Settings(Act::Page(page + 1)), page + 1 < pages);
    }
}

fn line(ui: &mut Ui<Action>, x: f32, y: f32, w: f32) {
    let line = ui.theme.line;
    ui.push(Step::Box { r: Rect::new(x, y, w, 1.0), radius: 0.0, fill: line, ring: None });
}

/// The header's title and line: the network the printer is on and its address, as VO UI's `wifiLinkText`.
fn link_text(w: &Wifi) -> (String, String) {
    if !w.adapter {
        let sub = "This printer has no Wi-Fi adapter.".to_string();
        return match (&w.ethernet.up, &w.ethernet.address) {
            (true, Some(a)) => ("Ethernet".into(), format!("Ethernet · {a}")),
            _ => ("Wi-Fi".into(), sub),
        };
    }
    match (&w.current, &w.wifi.address) {
        (Some(cur), Some(a)) => (cur.ssid.clone(), format!("Wi-Fi · {a}")),
        (Some(cur), None) => (cur.ssid.clone(), "Wi-Fi".into()),
        (None, _) if w.ethernet.up => {
            ("Ethernet".into(), w.ethernet.address.as_ref().map_or("Ethernet".into(), |a| format!("Ethernet · {a}")))
        }
        (None, Some(a)) => ("Wi-Fi".into(), format!("Connected, at {a}")),
        (None, None) => ("Wi-Fi".into(), "Not connected".into()),
    }
}

/// One network (the mockup's row): signal, name over band, lock, and Current or Join.
fn network_row(ui: &mut Ui<Action>, r: Rect, net: &wifi::Network, can_join: bool) {
    let t = ui.theme;
    let (ink, ink_3) = (t.ink, t.ink_3);
    let inner = r.inset_xy(16.0, 0.0);
    ui.push(Step::Icon { icon: signal_icon(net.signal), x: inner.x, y: r.center_y() - 10.0, size: 20.0, color: ink });
    let mut right = inner.right();
    if net.current {
        let (pw, ph) = widgets::pill_size(ui, "Current");
        widgets::pill(ui, right - pw, r.center_y() - ph / 2.0, "Current", Tone::Good);
        right -= pw + 12.0;
    } else if wifi::joinable(net) {
        let w = 32.0 + ui.measure("Join", &TextStyle::new(15.0, CONTROL));
        let b = Rect::new(right - w, r.center_y() - 22.0, w, 44.0);
        let action = Action::Settings(Act::Join(net.ssid.clone()));
        widgets::button(ui, b, ButtonKind::Plain, Label::new("Join", 15.0), action, can_join);
        right -= w + 12.0;
    }
    if net.security.as_deref().is_some_and(|sec| sec != "open") {
        ui.push(Step::Icon { icon: Icon::Lock, x: right - 15.0, y: r.center_y() - 7.5, size: 15.0, color: ink_3 });
        right -= 15.0 + 12.0;
    }
    let x = inner.x + 20.0 + 12.0;
    let band = wifi::band(net.frequency).unwrap_or("");
    let top = r.center_y() - (lh(16.0) + lh(12.0)) / 2.0;
    widgets::text_fit(ui, x, top, lh(16.0), &net.ssid, TextStyle::new(16.0, SEMIBOLD), ink, right - x);
    widgets::text(ui, x, top + lh(16.0), lh(12.0), band, TextStyle::new(12.0, 400), ink_3);
}
