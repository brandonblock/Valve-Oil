//! VO UI's components, drawn as `ui/src/styles.css` draws them: `.card`, `.btn` and its variants, `.estop`, `.pill`,
//! `.section-label`, `.rail-item`, bars, the spool, and sparklines. Each takes the box it fills (layout is the
//! caller's) and records steps and, for controls, a touch target.
//!
//! Sizes are CSS pixels on the upright 800x480 screen, the mockups' units.

use super::frame::Ui;
use super::step::{Item, Ring, SpoolLook, Step};
use crate::data::printer::TempLog;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, Fonts, TextStyle, LINE_NORMAL};
use std::cell::RefCell;
use std::collections::VecDeque;
use std::rc::Rc;

/// Font weights VO UI uses.
pub const REGULAR: u16 = 400;
pub const SEMIBOLD: u16 = 600;
/// `.btn`, `.pill`, `.rail-item`, and `.seg` text.
pub const CONTROL: u16 = 650;
pub const BOLD: u16 = 700;

/// `.section-label`: 11 px bold capitals spaced 0.07 em.
pub const SECTION_LABEL: TextStyle = TextStyle::new(11.0, BOLD).tracking(0.07);

/// The height of a line of text at `size` where nothing sets one: Tailwind's base `line-height: 1.5`, which VO UI
/// and the mockups inherit. Classes such as `leading-tight` (1.25) and `leading-none` (1) set their own.
pub fn lh(size: f32) -> f32 {
    1.5 * size
}

/// The height of a line with CSS `line-height: normal` (Montserrat's ascender plus descender).
pub fn lh_normal(size: f32) -> f32 {
    LINE_NORMAL * size
}

/// Text in a line box `line_height` tall at `top`, from `x`. Returns its width.
pub fn text<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    x: f32,
    top: f32,
    line_height: f32,
    s: &str,
    style: TextStyle,
    color: Color,
) -> f32 {
    if s.is_empty() {
        return 0.0;
    }
    let w = ui.measure(s, &style);
    ui.push_text(x, baseline(top, line_height, style.size), s.to_string(), style, color, w);
    w
}

/// Text cut to `width` with an ellipsis (CSS `truncate`). Returns the width drawn.
pub fn text_fit<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    x: f32,
    top: f32,
    line_height: f32,
    s: &str,
    style: TextStyle,
    color: Color,
    width: f32,
) -> f32 {
    let fitted = ui.fit(s, &style, width);
    text(ui, x, top, line_height, &fitted, style, color)
}

/// Text ending at `right`. Returns its left edge.
pub fn text_right<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    right: f32,
    top: f32,
    line_height: f32,
    s: &str,
    style: TextStyle,
    color: Color,
) -> f32 {
    let w = ui.measure(s, &style);
    if !s.is_empty() {
        ui.push_text(right - w, baseline(top, line_height, style.size), s.to_string(), style, color, w);
    }
    right - w
}

/// Runs of text in different styles set on one baseline, as `<span>`s in a line: (text, style, color, gap before).
pub fn text_runs<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    x: f32,
    base: f32,
    runs: &[(&str, TextStyle, Color, f32)],
) -> f32 {
    let mut pen = x;
    for (s, style, color, gap) in runs {
        pen += gap;
        if s.is_empty() {
            continue;
        }
        let w = ui.measure(s, style);
        ui.push_text(pen, base, s.to_string(), *style, *color, w);
        pen += w;
    }
    pen - x
}

/// The width of runs as [`text_runs`] sets them.
pub fn runs_width<A: Clone + PartialEq>(ui: &Ui<A>, runs: &[(&str, TextStyle, Color, f32)]) -> f32 {
    runs.iter().map(|(s, style, _, gap)| gap + ui.measure(s, style)).sum()
}

/// `.card`: the surface color, 14 px corners, and a 1 px line around it.
pub fn card<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect) {
    let t = ui.theme;
    let (fill, line) = (t.surface, t.line);
    ui.push(Step::Box { r, radius: 14.0, fill, ring: Some(Ring::outset(line, 1.0)) });
}

/// A plain rounded box.
pub fn rounded<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, radius: f32, fill: Color) {
    ui.push(Step::Box { r, radius, fill, ring: None });
}

/// `.section-label`, its line box at `top`. Returns its width.
pub fn section_label<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, top: f32, s: &str) -> f32 {
    let color = ui.theme.ink_3;
    text(ui, x, top, lh(11.0), &s.to_uppercase(), SECTION_LABEL, color)
}

/// The looks of `.btn`.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum ButtonKind {
    /// `.btn`: inset color with a strong line.
    Plain,
    /// `.btn-primary`: filled with the accent.
    Primary,
    /// `.btn-danger`: crimson line, red text.
    Danger,
    /// `.btn.tool-on`: the chosen option, accent tint with an accent ring.
    On,
    /// `.hot`: a move with no limits, a red tint over the inset color with red text.
    Hot,
    /// `.nohome.on`: a switch to moves with no limits, on: filled red.
    DangerOn,
}

/// A button's content: an optional icon and label, and its text size.
#[derive(Clone, Copy, Debug)]
pub struct Label<'s> {
    pub icon: Option<Icon>,
    pub icon_size: f32,
    pub text: &'s str,
    pub size: f32,
}

impl<'s> Label<'s> {
    pub fn new(text: &'s str, size: f32) -> Label<'s> {
        Label { icon: None, icon_size: 0.0, text, size }
    }

    pub fn icon(self, icon: Icon, size: f32) -> Label<'s> {
        Label { icon: Some(icon), icon_size: size, ..self }
    }
}

/// An icon and text centered in `r` with `gap` between them, in one color.
pub fn centered_label<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    r: Rect,
    label: &Label,
    weight: u16,
    gap: f32,
    color: Color,
) {
    let style = TextStyle::new(label.size, weight);
    let tw = if label.text.is_empty() { 0.0 } else { ui.measure(label.text, &style) };
    let iw = if label.icon.is_some() { label.icon_size } else { 0.0 };
    let between = if iw > 0.0 && tw > 0.0 { gap } else { 0.0 };
    let mut x = r.center_x() - (iw + between + tw) / 2.0;
    if let Some(icon) = label.icon {
        ui.push(Step::Icon { icon, x, y: r.center_y() - iw / 2.0, size: iw, color });
        x += iw + between;
    }
    if tw > 0.0 {
        let lh = lh(label.size);
        ui.push_text(x, baseline(r.center_y() - lh / 2.0, lh, label.size), label.text.to_string(), style, color, tw);
    }
}

/// `.btn` in `r` that sends `action` when tapped; drawn pressed while held and faded when `enabled` is false.
pub fn button<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, kind: ButtonKind, label: Label, action: A, enabled: bool) {
    let t = ui.theme;
    let pressed = enabled && ui.is_pressed(&action);
    let (mut fill, mut ring, mut ink) = match kind {
        ButtonKind::Plain => (if pressed { t.hover_2 } else { t.inset }, Ring::outset(t.line_strong, 1.0), t.ink),
        ButtonKind::Primary => (
            if pressed { t.accent.mix(Color::WHITE, 0.12) } else { t.accent },
            Ring::outset(t.accent, 1.0),
            t.on_accent,
        ),
        ButtonKind::Danger => {
            (if pressed { t.bad_tint } else { Color::TRANSPARENT }, Ring::outset(t.crimson, 1.0), t.bad)
        }
        ButtonKind::On => (t.accent_tint, Ring::inset(t.accent, 1.5), t.accent_ink),
        ButtonKind::Hot => {
            (t.inset.mix(t.bad, if pressed { 0.36 } else { 0.2 }), Ring::outset(t.bad.with_alpha(0.45), 1.0), t.bad)
        }
        ButtonKind::DangerOn => {
            (if pressed { t.bad.mix(Color::WHITE, 0.12) } else { t.bad }, Ring::outset(t.bad, 1.0), t.surface)
        }
    };
    if !enabled {
        fill = fill.with_alpha(fill.a as f32 / 255.0 * 0.45);
        ring.color = ring.color.with_alpha(0.45);
        ink = ink.with_alpha(0.45);
    }
    ui.push(Step::Box { r, radius: 10.0, fill, ring: Some(ring) });
    centered_label(ui, r, &label, CONTROL, 7.0, ink);
    if enabled {
        ui.hit(r, action);
    }
}

/// The width `.estop` needs for `label` with 12 px sides, an 18 px icon, and a 6 px gap.
pub fn estop_width<A: Clone + PartialEq>(ui: &Ui<A>, label: &str, size: f32) -> f32 {
    12.0 + 18.0 + 6.0 + ui.measure(label, &TextStyle::new(size, BOLD)) + 12.0 + 2.0
}

/// `.estop`: VO UI's emergency stop, red on a red tint inside a crimson border.
pub fn estop<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, label: &str, size: f32, action: A) {
    let t = ui.theme;
    let fill = if ui.is_pressed(&action) { t.crimson.with_alpha(0.3) } else { t.bad_tint };
    let (crimson, red) = (t.crimson, t.bad);
    ui.push(Step::Box { r, radius: 10.0, fill, ring: Some(Ring::inset(crimson, 1.0)) });
    centered_label(ui, r, &Label::new(label, size).icon(Icon::OctagonX, 18.0), BOLD, 6.0, red);
    ui.hit(r, action);
}

/// `.pill` tones.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Tone {
    Accent,
    Good,
    Warn,
    Bad,
    Muted,
}

/// The size `.pill` takes for `s`: 9 px left, 11 px right, 4 px above and below 12.5 px text.
pub fn pill_size<A: Clone + PartialEq>(ui: &Ui<A>, s: &str) -> (f32, f32) {
    (9.0 + ui.measure(s, &TextStyle::new(12.5, CONTROL)) + 11.0, lh(12.5) + 8.0)
}

/// `.pill` with its top-left at (x, y). Returns its width.
pub fn pill<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, y: f32, s: &str, tone: Tone) -> f32 {
    let t = ui.theme;
    let (fill, ink, ring) = match tone {
        Tone::Accent => (t.accent_tint, t.accent_ink, None),
        Tone::Good => (t.good_tint, t.good, None),
        Tone::Warn => (t.warn_tint, t.warn, None),
        Tone::Bad => (t.bad_tint, t.bad, None),
        Tone::Muted => (t.inset, t.ink_2, Some(Ring::inset(t.line, 1.0))),
    };
    let (w, h) = pill_size(ui, s);
    ui.push(Step::Box { r: Rect::new(x, y, w, h), radius: h / 2.0, fill, ring });
    text(ui, x + 9.0, y + 4.0, lh(12.5), s, TextStyle::new(12.5, CONTROL), ink);
    w
}

/// `.rail-item`: an icon over its name, in the accent on its tint when it's the screen shown.
pub fn rail_item<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, icon: Icon, name: &str, on: bool, action: A) {
    let t = ui.theme;
    let (ink, fill) = if on {
        (t.accent_ink, t.accent_tint)
    } else {
        (t.ink_3, if ui.is_pressed(&action) { t.hover } else { Color::TRANSPARENT })
    };
    if fill.a > 0 {
        ui.push(Step::Box { r, radius: 12.0, fill, ring: None });
    }
    let size = 13.0;
    let line = size * 1.1;
    let top = r.center_y() - (24.0 + 4.0 + line) / 2.0;
    ui.push(Step::Icon { icon, x: r.center_x() - 12.0, y: top, size: 24.0, color: ink });
    let style = TextStyle::new(size, CONTROL);
    let w = ui.measure(name, &style);
    ui.push_text(r.center_x() - w / 2.0, baseline(top + 28.0, line, size), name.to_string(), style, ink, w);
    ui.hit(r, action);
}

/// A rounded progress bar: the inset track and the accent filled to `fraction`.
pub fn bar<A: Clone + PartialEq>(ui: &mut Ui<A>, r: Rect, fraction: f32) {
    let t = ui.theme;
    let (track, fill) = (t.inset, t.accent);
    ui.push(Step::Box { r, radius: r.h / 2.0, fill: track, ring: None });
    let w = (r.w * fraction.clamp(0.0, 1.0)).round();
    if w > 0.0 {
        ui.push(Step::Box { r: Rect::new(r.x, r.y, w, r.h), radius: r.h / 2.0, fill, ring: None });
    }
}

/// A heater's color swatch: 4 by 18 with rounded ends.
pub fn swatch<A: Clone + PartialEq>(ui: &mut Ui<A>, x: f32, y: f32, color: Color) {
    ui.push(Step::Box { r: Rect::new(x, y, 4.0, 18.0), radius: 2.0, fill: color, ring: None });
}

/// A spool `size` across (VO UI's `Spool`, without the 3 px padding), centred at (cx, cy).
pub fn spool<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    cx: f32,
    cy: f32,
    size: f32,
    color: Option<Color>,
    present: bool,
    loaded: bool,
) {
    let t = ui.theme;
    ui.push(Step::Spool(SpoolLook {
        cx,
        cy,
        r: size / 2.0,
        color,
        present,
        loaded,
        surface: t.surface,
        ink_3: t.ink_3,
        line_strong: t.line_strong,
        accent: t.accent,
    }));
}

/// The mockups' `Spark`: a heater's last temperatures as a 2 px line in `r`, at least `span` degrees tall, with the
/// target as a dashed line when there is one. Samples are thinned to about one per pixel, keeping every `step`th by
/// their absolute number on the log's clock, so a new sample moves the line only when a kept one arrives. Samples at
/// 0 °C or below are gaps (Moonraker records 0 °C while Klipper restarts), so the line breaks there and they don't
/// count toward its scale.
///
/// The steps are kept with the log ([`SparkMemo`]) and recorded again only when what they show changes: another kept
/// sample, the box, the color, the target, or the span.
pub fn spark<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    r: Rect,
    log: &TempLog,
    color: Color,
    target: Option<f32>,
    span: f32,
) {
    let cap = log.temps.len() as u64;
    if cap < 2 || r.w < 2.0 {
        return;
    }
    // Every `step`th sample by absolute number, ending at the last multiple of `step`: the same samples are kept
    // until the next multiple arrives.
    let step = ((cap as f32 / r.w).floor() as u64).max(1);
    let last = log.first + cap - 1;
    let end = last - last % step;
    let count = cap / step;
    let start = end.saturating_sub((count - 1) * step).max(log.first);
    let key = SparkKey { r, start, end, step, color, target, span };
    let mut memo = log.spark.0.borrow_mut();
    let items = match memo.as_ref() {
        Some((k, items)) if *k == key => items.clone(),
        _ => {
            let items = spark_items(ui.fonts, &key, &log.temps, log.first);
            *memo = Some((key, items.clone()));
            items
        }
    };
    for item in items.iter() {
        ui.push_item(item.clone());
    }
}

/// What a sparkline was recorded from. A log's samples never change once taken, so the kept samples' numbers stand
/// for their values.
#[derive(Clone, Copy, PartialEq, Debug)]
struct SparkKey {
    r: Rect,
    start: u64,
    end: u64,
    step: u64,
    color: Color,
    target: Option<f32>,
    span: f32,
}

/// A log's sparkline as last recorded ([`spark`]).
#[derive(Default)]
pub struct SparkMemo(RefCell<Option<(SparkKey, Rc<[Item]>)>>);

impl std::fmt::Debug for SparkMemo {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("SparkMemo")
    }
}

/// The steps of [`spark`]'s line for the samples `key` keeps.
fn spark_items(fonts: &Fonts, key: &SparkKey, values: &VecDeque<f32>, first_index: u64) -> Rc<[Item]> {
    let SparkKey { r, start, end, step, color, target, span } = *key;
    let mut items = Vec::new();
    let kept: Vec<f32> = (start..=end).step_by(step as usize).map(|abs| values[(abs - first_index) as usize]).collect();
    if kept.len() < 2 {
        return Rc::from(items);
    }
    let valid = |v: &f32| *v > 0.0 && v.is_finite();
    if kept.iter().filter(|v| valid(v)).count() < 2 {
        return Rc::from(items);
    }
    let mut lo = kept.iter().copied().filter(valid).fold(f32::MAX, f32::min);
    let mut hi = kept.iter().copied().filter(valid).fold(f32::MIN, f32::max);
    if let Some(t) = target.filter(|t| *t > 0.0) {
        lo = lo.min(t);
        hi = hi.max(t);
    }
    if hi - lo < span {
        let mid = (hi + lo) / 2.0;
        lo = mid - span / 2.0;
        hi = mid + span / 2.0;
    }
    let tenth = |v: f32| (v * 10.0).round() / 10.0;
    let y = |v: f32| tenth(r.y + 2.0 + (r.h - 4.0) * (1.0 - (v - lo) / (hi - lo)));
    if let Some(t) = target.filter(|t| *t > 0.0) {
        let ty = y(t);
        let step = Step::Polyline {
            points: Rc::from(vec![(r.x, ty), (r.right(), ty)]),
            color: color.with_alpha(0.45),
            width: 1.0,
            dash: Some((3.0, 4.0)),
        };
        items.push(Item::new(step, fonts));
    }
    let n = kept.len() as f32 - 1.0;
    let mut run: Vec<(f32, f32)> = Vec::with_capacity(kept.len());
    for (i, v) in kept.iter().enumerate() {
        if valid(v) {
            run.push((tenth(r.x + i as f32 / n * r.w), y(*v)));
        }
        if !valid(v) || i == kept.len() - 1 {
            if run.len() >= 2 {
                let step = Step::Polyline { points: Rc::from(run.as_slice()), color, width: 2.0, dash: None };
                items.push(Item::new(step, fonts));
            }
            run.clear();
        }
    }
    Rc::from(items)
}

/// Text broken into at most `max_lines` lines of `width` at spaces, the last cut with an ellipsis when the text
/// doesn't fit (CSS `line-clamp`).
pub fn wrap<A: Clone + PartialEq>(ui: &Ui<A>, s: &str, style: &TextStyle, width: f32, max_lines: usize) -> Vec<String> {
    let mut lines: Vec<String> = Vec::new();
    let mut current = String::new();
    let words: Vec<&str> = s.split_whitespace().collect();
    for (i, word) in words.iter().enumerate() {
        let candidate = if current.is_empty() { word.to_string() } else { format!("{current} {word}") };
        if current.is_empty() || ui.measure(&candidate, style) <= width {
            current = candidate;
            continue;
        }
        lines.push(std::mem::take(&mut current));
        if lines.len() == max_lines {
            let rest = words[i..].join(" ");
            let last = lines.pop().unwrap_or_default();
            lines.push(ui.fit(&format!("{last} {rest}"), style, width));
            return lines;
        }
        current = word.to_string();
    }
    if !current.is_empty() {
        lines.push(ui.fit(&current, style, width));
    }
    lines
}

/// A dimmed screen behind a dialog, as the mockups' `Dim`: black at 60%.
pub fn dim<A: Clone + PartialEq>(ui: &mut Ui<A>, screen: Rect) {
    ui.push(Step::Box { r: screen, radius: 0.0, fill: Color::hex_alpha(0x000000, 0.6), ring: None });
}

/// A one-line question with two answers, as the mockups' confirm dialogs ask (`CancelAsk`): a card 440 wide in the
/// middle of `screen`, the question in 20 px bold, and the two buttons 56 tall. Touching outside the card sends
/// `dismiss`.
pub fn confirm<A: Clone + PartialEq>(
    ui: &mut Ui<A>,
    screen: Rect,
    question: &str,
    keep: Label,
    act: (Label, ButtonKind),
    on_keep: A,
    on_act: A,
) {
    dim(ui, screen);
    ui.hit(screen, on_keep.clone());
    let h = 20.0 + lh(20.0) + 12.0 + 8.0 + 56.0 + 20.0;
    let r = screen.center(440.0, h);
    card(ui, r);
    ui.hit(r, on_keep.clone());
    let inner = r.inset(20.0);
    let ink = ui.theme.ink;
    text_fit(ui, inner.x, inner.y, lh(20.0), question, TextStyle::new(20.0, BOLD), ink, inner.w);
    let row = Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0);
    let half = (row.w - 12.0) / 2.0;
    button(ui, Rect::new(row.x, row.y, half, row.h), ButtonKind::Plain, keep, on_keep, true);
    button(ui, Rect::new(row.x + half + 12.0, row.y, half, row.h), act.1, act.0, on_act, true);
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Theme;
    use crate::gfx::text::Fonts;

    #[test]
    fn buttons_are_targets_only_when_enabled() {
        let fonts = Fonts::new();
        let theme = Theme::dark(None);
        let mut ui: Ui<u8> = Ui::new(&fonts, &theme, None);
        button(&mut ui, Rect::new(0.0, 0.0, 100.0, 52.0), ButtonKind::Plain, Label::new("Pause", 16.0), 1, true);
        button(&mut ui, Rect::new(0.0, 60.0, 100.0, 52.0), ButtonKind::Plain, Label::new("Tune", 16.0), 2, false);
        let f = ui.finish();
        assert_eq!(f.hit_at(10.0, 10.0), Some(1));
        assert_eq!(f.hit_at(10.0, 70.0), None);
    }

    #[test]
    fn pressed_buttons_look_pressed() {
        let fonts = Fonts::new();
        let theme = Theme::dark(None);
        let fill_of = |pressed: Option<u8>| {
            let mut ui: Ui<u8> = Ui::new(&fonts, &theme, pressed);
            button(&mut ui, Rect::new(0.0, 0.0, 100.0, 52.0), ButtonKind::Plain, Label::new("Pause", 16.0), 1, true);
            match &ui.finish().items[0].step {
                Step::Box { fill, .. } => *fill,
                _ => unreachable!(),
            }
        };
        assert_eq!(fill_of(None), theme.inset);
        assert_eq!(fill_of(Some(1)), theme.hover_2);
    }

    fn log_of(values: &[f32], first: u64) -> TempLog {
        TempLog { first, temps: values.iter().copied().collect(), ..TempLog::default() }
    }

    /// The same samples with nothing remembered, to record a sparkline from scratch.
    fn fresh(log: &TempLog) -> TempLog {
        TempLog { first: log.first, temps: log.temps.clone(), targets: log.targets.clone(), ..TempLog::default() }
    }

    fn record(log: &TempLog, r: Rect, color: Color, target: Option<f32>) -> Vec<Item> {
        let fonts = Fonts::new();
        let theme = Theme::dark(None);
        let mut ui: Ui<u8> = Ui::new(&fonts, &theme, None);
        spark(&mut ui, r, log, color, target, 10.0);
        ui.finish().items
    }

    fn same(a: &[Item], b: &[Item]) -> bool {
        a.len() == b.len() && a.iter().zip(b).all(|(a, b)| a.step == b.step && a.hash == b.hash && a.bounds == b.bounds)
    }

    /// Whether two recordings share their lines' points, as one taken from the memo does.
    fn shared(a: &[Item], b: &[Item]) -> bool {
        let points = |items: &[Item]| -> Vec<*const (f32, f32)> {
            items
                .iter()
                .filter_map(|i| match &i.step {
                    Step::Polyline { points, .. } => Some(Rc::as_ptr(points) as *const (f32, f32)),
                    _ => None,
                })
                .collect()
        };
        !points(a).is_empty() && points(a) == points(b)
    }

    #[test]
    fn spark_breaks_at_gaps_and_scales_without_them() {
        let theme = Theme::dark(None);
        let mut values = vec![24.0f32; 100];
        values[30..40].fill(0.0);
        let items = record(&log_of(&values, 0), Rect::new(0.0, 0.0, 100.0, 28.0), theme.series(1), None);
        let lines: Vec<Vec<(f32, f32)>> = items
            .into_iter()
            .filter_map(|i| match i.step {
                Step::Polyline { points, .. } => Some(points.to_vec()),
                _ => None,
            })
            .collect();
        assert_eq!(lines.len(), 2, "one line each side of the gap");
        assert!(lines.iter().flatten().all(|(_, y)| *y == 14.0), "the flat 24° line sits mid-height: {lines:?}");
    }

    #[test]
    fn spark_moves_only_when_a_kept_sample_arrives() {
        let color = Theme::dark(None).series(1);
        let r = Rect::new(0.0, 0.0, 196.0, 28.0);
        let samples: Vec<f32> = (0..700).map(|i| 30.0 + (i as f32 * 0.3).sin()).collect();
        // One log taking a sample at a time, as the printer's does, so the line comes from its memo when it can.
        let mut log = log_of(&samples[0..600], 0);
        let mut lines = vec![record(&log, r, color, None)];
        for v in &samples[600..604] {
            log.push(*v, 0.0);
            let items = record(&log, r, color, None);
            assert!(same(&items, &record(&fresh(&log), r, color, None)), "the memo's line is the one drawn afresh");
            lines.push(items);
        }
        let hash = |items: &[Item]| items.last().map(|i| i.hash);
        let [a, b, c, d, e] = [0, 1, 2, 3, 4].map(|i| hash(&lines[i]));
        // 600 samples on 196 px keep every third: the line ends at sample 597 until 600 arrives, then stays until 603.
        assert_ne!(a, b, "sample 600 is kept, so the line moves");
        assert_eq!(b, c, "sample 601 isn't, so it doesn't");
        assert_eq!(c, d, "nor 602");
        assert_ne!(d, e);
        assert!(shared(&lines[1], &lines[2]) && shared(&lines[2], &lines[3]), "unkept samples reuse the memo");
        assert!(!shared(&lines[3], &lines[4]), "a kept sample records the line again");
    }

    #[test]
    fn spark_memo_follows_what_the_line_shows() {
        let theme = Theme::dark(None);
        let r = Rect::new(0.0, 0.0, 196.0, 28.0);
        let samples: Vec<f32> = (0..600).map(|i| 200.0 + (i as f32 * 0.1).sin() * 3.0).collect();
        let log = log_of(&samples, 40);
        let base = record(&log, r, theme.series(1), Some(205.0));
        assert!(shared(&base, &record(&log, r, theme.series(1), Some(205.0))), "nothing changed: from the memo");
        // Each change records the line again, as drawing it afresh would.
        let changes: [(Rect, Color, Option<f32>); 5] = [
            (r, theme.series(1), Some(230.0)),
            (r, theme.series(1), None),
            (r, theme.series(2), None),
            (Rect::new(0.0, 0.0, 150.0, 28.0), theme.series(2), None),
            (Rect::new(10.0, 40.0, 150.0, 30.0), theme.series(2), None),
        ];
        let mut last = base;
        for (r, color, target) in changes {
            let items = record(&log, r, color, target);
            assert!(!same(&items, &last), "{r:?} {color:?} {target:?} looks different");
            assert!(same(&items, &record(&fresh(&log), r, color, target)), "{r:?} {color:?} {target:?}");
            last = items;
        }

        // While a log fills, every sample can change which are kept.
        let mut log = log_of(&samples[..300], 0);
        for v in &samples[300..320] {
            log.push(*v, 0.0);
            let items = record(&log, r, theme.series(1), None);
            assert!(same(&items, &record(&fresh(&log), r, theme.series(1), None)));
        }
    }
}
