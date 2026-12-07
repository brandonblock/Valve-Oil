//! VO UI's toast (`components/toast.tsx`): a short message on the surface color with a 1 px strong line around it, a
//! green tick or a red alert before the text, and an X. On the VO screen it sits at the top of the content area,
//! centred, and goes by itself after VO UI's times (3.5 seconds, 8 for an error) or when tapped.

use super::frame::Ui;
use super::step::{Ring, Step};
use super::widgets::{self, lh, CONTROL};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use std::time::{Duration, Instant};

/// How long a toast shows: VO UI's 3.5 seconds, and 8 for an error.
const SHOWN: Duration = Duration::from_millis(3500);
const SHOWN_ERROR: Duration = Duration::from_secs(8);
/// VO UI's `max-w-[520px]`, with 14 px across and 10 down, a 17 px icon, and 10 px between it and the text.
const MAX_W: f32 = 520.0;
const PAD_X: f32 = 14.0;
const PAD_Y: f32 = 10.0;
const ICON: f32 = 17.0;
const GAP: f32 = 10.0;
const SIZE: f32 = 15.0;
const CLOSE: f32 = 15.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tone {
    Ok,
    Error,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Toast {
    pub text: String,
    pub tone: Tone,
    /// When it goes.
    pub until: Instant,
}

impl Toast {
    pub fn new(text: impl Into<String>, tone: Tone, now: Instant) -> Toast {
        let shown = if tone == Tone::Error { SHOWN_ERROR } else { SHOWN };
        Toast { text: text.into(), tone, until: now + shown }
    }

    pub fn ok(text: impl Into<String>, now: Instant) -> Toast {
        Toast::new(text, Tone::Ok, now)
    }

    pub fn error(text: impl Into<String>, now: Instant) -> Toast {
        Toast::new(text, Tone::Error, now)
    }
}

/// Draws `toast` centred at the top of `area`, up to three lines. Tapping it sends `dismiss`.
pub fn toast<A: Clone + PartialEq>(ui: &mut Ui<A>, area: Rect, toast: &Toast, dismiss: A) {
    let t = ui.theme;
    let style = TextStyle::new(SIZE, CONTROL);
    let text_max = MAX_W.min(area.w - 32.0) - 2.0 * PAD_X - ICON - GAP - GAP - CLOSE;
    let lines = widgets::wrap(ui, &toast.text, &style, text_max, 3);
    let text_w = lines.iter().map(|l| ui.measure(l, &style)).fold(0.0, f32::max);
    let w = 2.0 * PAD_X + ICON + GAP + text_w + GAP + CLOSE;
    let h = 2.0 * PAD_Y + lh(SIZE) * lines.len().max(1) as f32;
    let r = Rect::new((area.center_x() - w / 2.0).round(), area.y + 8.0, w.ceil(), h);
    ui.push(Step::Box { r, radius: 12.0, fill: t.surface, ring: Some(Ring::outset(t.line_strong, 1.0)) });
    let (icon, color) = match toast.tone {
        Tone::Ok => (Icon::CircleCheck, t.good),
        Tone::Error => (Icon::CircleAlert, t.bad),
    };
    let first = r.y + PAD_Y + (lh(SIZE) - ICON) / 2.0;
    ui.push(Step::Icon { icon, x: r.x + PAD_X, y: first, size: ICON, color });
    let x = r.x + PAD_X + ICON + GAP;
    for (i, line) in lines.iter().enumerate() {
        widgets::text(ui, x, r.y + PAD_Y + i as f32 * lh(SIZE), lh(SIZE), line, style, t.ink);
    }
    let close_x = r.right() - PAD_X - CLOSE;
    ui.push(Step::Icon {
        icon: Icon::X,
        x: close_x,
        y: r.y + PAD_Y + (lh(SIZE) - CLOSE) / 2.0,
        size: CLOSE,
        color: t.ink_3,
    });
    ui.hit(r, dismiss);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;

    #[test]
    fn errors_stay_longer_and_a_tap_dismisses() {
        let now = Instant::now();
        assert_eq!(Toast::ok("Printing a", now).until, now + Duration::from_millis(3500));
        assert_eq!(Toast::error("X is at the end of its travel.", now).until, now + Duration::from_secs(8));
        let fonts = Fonts::new();
        let theme = Theme::dark(None);
        let mut ui: Ui<u8> = Ui::new(&fonts, &theme, None);
        toast(&mut ui, Rect::new(84.0, 56.0, 716.0, 424.0), &Toast::ok("Printing a", now), 7);
        let f = ui.finish();
        assert_eq!(f.hit_at(442.0, 80.0), Some(7));
        assert_eq!(f.hit_at(442.0, 300.0), None);
    }
}
