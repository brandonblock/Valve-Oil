//! Lucide icons, as VO UI draws them through lucide-react: a 24-unit box, 2-unit round strokes in the text color,
//! scaled with the icon. The path data is lucide's (lucide-react 1.71.0, ISC license); add an icon by copying its
//! elements from `ui/node_modules/lucide-react/dist/esm/icons/<name>.mjs` without the `key` attributes.
//!
//! Icons are rasterized once per size into coverage masks and drawn in any color.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

/// The icons the VO screen draws, named as lucide-react names them.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
pub enum Icon {
    ArrowBigUp,
    ArrowBigUpDash,
    ArrowDown,
    ArrowDownToLine,
    ArrowDownWideNarrow,
    ArrowLeft,
    ArrowRight,
    ArrowUp,
    ArrowUpFromLine,
    ArrowUpToLine,
    Box,
    Check,
    ChevronDown,
    ChevronRight,
    Circle,
    CircleAlert,
    CircleCheck,
    CircleX,
    Delete,
    Droplets,
    Eject,
    Eye,
    EyeOff,
    Fan,
    Flame,
    Folder,
    HardDrive,
    House,
    Info,
    Layers,
    LayoutGrid,
    Lightbulb,
    List,
    LoaderCircle,
    Lock,
    LockOpen,
    Minus,
    Monitor,
    Move,
    Nfc,
    OctagonX,
    Pause,
    Pencil,
    Play,
    Plus,
    Power,
    Printer,
    RefreshCw,
    RotateCcw,
    Router,
    Scissors,
    SlidersHorizontal,
    Snowflake,
    Square,
    SquareCheck,
    Thermometer,
    Wifi,
    WifiHigh,
    WifiLow,
    WifiZero,
    X,
    TriangleAlert,
    /// VO UI's own Write spool tag icon (`WriteTagIcon`): the NFC waves with a pen.
    WriteTag,
}

const DATA: &[(Icon, &str)] = &[
    (
        Icon::ArrowBigUp,
        r#"<path d="M9 19a1 1 0 0 0 1 1h4a1 1 0 0 0 1-1v-6a1 1 0 0 1 1-1h3.293a.707.707 0 0 0 .5-1.207l-7.086-7.086a1 1 0 0 0-1.414 0l-7.086 7.086a.707.707 0 0 0 .5 1.207H8a1 1 0 0 1 1 1z"/>"#,
    ),
    (
        Icon::ArrowBigUpDash,
        r#"<path d="M14 16a1 1 0 0 0 1-1v-2a1 1 0 0 1 1-1h3.293a.707.707 0 0 0 .5-1.207l-6.939-6.939a1.207 1.207 0 0 0-1.708 0l-6.94 6.94a.707.707 0 0 0 .5 1.206H8a1 1 0 0 1 1 1v2a1 1 0 0 0 1 1z"/><path d="M9 20h6"/>"#,
    ),
    (Icon::ArrowDown, r#"<path d="M12 5v14"/><path d="m19 12-7 7-7-7"/>"#),
    (Icon::ArrowDownToLine, r#"<path d="M12 17V3"/><path d="m6 11 6 6 6-6"/><path d="M19 21H5"/>"#),
    (
        Icon::ArrowDownWideNarrow,
        r#"<path d="m3 16 4 4 4-4"/><path d="M7 20V4"/><path d="M11 4h10"/><path d="M11 8h7"/><path d="M11 12h4"/>"#,
    ),
    (Icon::ArrowLeft, r#"<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>"#),
    (Icon::ArrowRight, r#"<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>"#),
    (Icon::ArrowUp, r#"<path d="m5 12 7-7 7 7"/><path d="M12 19V5"/>"#),
    (Icon::ArrowUpFromLine, r#"<path d="m18 9-6-6-6 6"/><path d="M12 3v14"/><path d="M5 21h14"/>"#),
    (Icon::ArrowUpToLine, r#"<path d="M5 3h14"/><path d="m18 13-6-6-6 6"/><path d="M12 7v14"/>"#),
    (
        Icon::Box,
        r#"<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>"#,
    ),
    (Icon::Check, r#"<path d="M20 6 9 17l-5-5"/>"#),
    (Icon::ChevronDown, r#"<path d="m6 9 6 6 6-6"/>"#),
    (Icon::ChevronRight, r#"<path d="m9 18 6-6-6-6"/>"#),
    (Icon::Circle, r#"<circle cx="12" cy="12" r="10"/>"#),
    (Icon::CircleCheck, r#"<circle cx="12" cy="12" r="10"/><path d="m16 9-5.5 5.5L8 12"/>"#),
    (Icon::CircleX, r#"<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>"#),
    (
        Icon::CircleAlert,
        r#"<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>"#,
    ),
    (
        Icon::Delete,
        r#"<path d="M10 5a2 2 0 0 0-1.344.519l-6.328 5.74a1 1 0 0 0 0 1.481l6.328 5.741A2 2 0 0 0 10 19h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2z"/><path d="m12 9 6 6"/><path d="m18 9-6 6"/>"#,
    ),
    (
        Icon::Droplets,
        r#"<path d="M7 16.3c2.2 0 4-1.83 4-4.05 0-1.16-.57-2.26-1.71-3.19S7.29 6.75 7 5.3c-.29 1.45-1.14 2.84-2.29 3.76S3 11.1 3 12.25c0 2.22 1.8 4.05 4 4.05z"/><path d="M12.56 6.6A10.97 10.97 0 0 0 14 3.02c.5 2.5 2 4.9 4 6.5s3 3.5 3 5.5a6.98 6.98 0 0 1-11.91 4.97"/>"#,
    ),
    (
        Icon::Eject,
        r#"<path d="M4 13a1 1 0 0 1-.72-1.695l7.257-7.668a2 2 0 0 1 2.926 0l7.256 7.668A1 1 0 0 1 20 13z"/><rect x="3" y="17" width="18" height="4" rx="1"/>"#,
    ),
    (
        Icon::Eye,
        r#"<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/>"#,
    ),
    (
        Icon::EyeOff,
        r#"<path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49"/><path d="M14.084 14.158a3 3 0 0 1-4.242-4.242"/><path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143"/><path d="m2 2 20 20"/>"#,
    ),
    (
        Icon::Fan,
        r#"<path d="M10.827 16.379a6.082 6.082 0 0 1-8.618-7.002l5.412 1.45a6.082 6.082 0 0 1 7.002-8.618l-1.45 5.412a6.082 6.082 0 0 1 8.618 7.002l-5.412-1.45a6.082 6.082 0 0 1-7.002 8.618l1.45-5.412Z"/><path d="M12 12v.01"/>"#,
    ),
    (
        Icon::Flame,
        r#"<path d="M12 3q1 4 4 6.5t3 5.5a1 1 0 0 1-14 0 5 5 0 0 1 1-3 1 1 0 0 0 5 0c0-2-1.5-3-1.5-5q0-2 2.5-4"/>"#,
    ),
    (
        Icon::Folder,
        r#"<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>"#,
    ),
    (
        Icon::HardDrive,
        r#"<path d="M10 16h.01"/><path d="M2.212 11.577a2 2 0 0 0-.212.896V18a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-5.527a2 2 0 0 0-.212-.896L18.55 5.11A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><path d="M21.946 12.013H2.054"/><path d="M6 16h.01"/>"#,
    ),
    (
        Icon::House,
        r#"<path d="M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8"/><path d="M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>"#,
    ),
    (Icon::Info, r#"<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>"#),
    (
        Icon::Layers,
        r#"<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12"/><path d="M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17"/>"#,
    ),
    (
        Icon::LayoutGrid,
        r#"<rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/><rect width="7" height="7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/>"#,
    ),
    (
        Icon::Lightbulb,
        r#"<path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5"/><path d="M9 18h6"/><path d="M10 22h4"/>"#,
    ),
    (
        Icon::List,
        r#"<path d="M3 5h.01"/><path d="M3 12h.01"/><path d="M3 19h.01"/><path d="M8 5h13"/><path d="M8 12h13"/><path d="M8 19h13"/>"#,
    ),
    (Icon::LoaderCircle, r#"<path d="M21 12a9 9 0 1 1-6.219-8.56"/>"#),
    (Icon::Lock, r#"<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>"#),
    (Icon::LockOpen, r#"<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/>"#),
    (
        Icon::Monitor,
        r#"<rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/>"#,
    ),
    (
        Icon::Move,
        r#"<path d="M12 2v20"/><path d="m15 19-3 3-3-3"/><path d="m19 9 3 3-3 3"/><path d="M2 12h20"/><path d="m5 9-3 3 3 3"/><path d="m9 5 3-3 3 3"/>"#,
    ),
    (
        Icon::Nfc,
        r#"<path d="M6 8.32a7.43 7.43 0 0 1 0 7.36"/><path d="M9.46 6.21a11.76 11.76 0 0 1 0 11.58"/><path d="M12.91 4.1a15.91 15.91 0 0 1 .01 15.8"/><path d="M16.37 2a20.16 20.16 0 0 1 0 20"/>"#,
    ),
    (
        Icon::OctagonX,
        r#"<path d="m15 9-6 6"/><path d="M2.586 16.726A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2h6.624a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586z"/><path d="m9 9 6 6"/>"#,
    ),
    (
        Icon::Pause,
        r#"<rect x="14" y="3" width="5" height="18" rx="1"/><rect x="5" y="3" width="5" height="18" rx="1"/>"#,
    ),
    (
        Icon::Pencil,
        r#"<path d="M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z"/><path d="m15 5 4 4"/>"#,
    ),
    (Icon::Play, r#"<path d="M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z"/>"#),
    (Icon::Power, r#"<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>"#),
    (
        Icon::RefreshCw,
        r#"<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>"#,
    ),
    (Icon::RotateCcw, r#"<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/>"#),
    (
        Icon::Router,
        r#"<rect width="20" height="8" x="2" y="14" rx="2"/><path d="M6.01 18H6"/><path d="M10.01 18H10"/><path d="M15 10v4"/><path d="M17.84 7.17a4 4 0 0 0-5.66 0"/><path d="M20.66 4.34a8 8 0 0 0-11.31 0"/>"#,
    ),
    (
        Icon::Printer,
        r#"<path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><path d="M6 9V3a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v6"/><rect x="6" y="14" width="12" height="8" rx="1"/>"#,
    ),
    (
        Icon::Scissors,
        r#"<circle cx="6" cy="6" r="3"/><path d="M8.12 8.12 12 12"/><path d="M20 4 8.12 15.88"/><circle cx="6" cy="18" r="3"/><path d="M14.8 14.8 20 20"/>"#,
    ),
    (
        Icon::SlidersHorizontal,
        r#"<path d="M10 5H3"/><path d="M12 19H3"/><path d="M14 3v4"/><path d="M16 17v4"/><path d="M21 12h-9"/><path d="M21 19h-5"/><path d="M21 5h-7"/><path d="M8 10v4"/><path d="M8 12H3"/>"#,
    ),
    (Icon::Square, r#"<rect width="18" height="18" x="3" y="3" rx="2"/>"#),
    (
        Icon::Snowflake,
        r#"<path d="m10 20-1.25-2.5L6 18"/><path d="M10 4 8.75 6.5 6 6"/><path d="m14 20 1.25-2.5L18 18"/><path d="m14 4 1.25 2.5L18 6"/><path d="m17 21-3-6h-4"/><path d="m17 3-3 6 1.5 3"/><path d="M2 12h6.5L10 9"/><path d="m20 10-1.5 2 1.5 2"/><path d="M22 12h-6.5L14 15"/><path d="m4 10 1.5 2L4 14"/><path d="m7 21 3-6-1.5-3"/><path d="m7 3 3 6h4"/>"#,
    ),
    (Icon::Minus, r#"<path d="M5 12h14"/>"#),
    (Icon::Plus, r#"<path d="M5 12h14"/><path d="M12 5v14"/>"#),
    (
        Icon::WriteTag,
        r#"<path d="M6 8.32a7.43 7.43 0 0 1 0 7.36"/><path d="M9.46 6.21a11.76 11.76 0 0 1 0 11.58"/><path d="m20.5 12.5-6.6 6.6-3 .9.9-3 6.6-6.6a1.5 1.5 0 0 1 2.1 2.1Z"/>"#,
    ),
    (Icon::Square, r#"<rect width="18" height="18" x="3" y="3" rx="2"/>"#),
    (Icon::SquareCheck, r#"<rect width="18" height="18" x="3" y="3" rx="2"/><path d="m16 9-5.5 5.5L8 12"/>"#),
    (Icon::Thermometer, r#"<path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0Z"/>"#),
    (
        Icon::Wifi,
        r#"<path d="M12 20h.01"/><path d="M2 8.82a15 15 0 0 1 20 0"/><path d="M5 12.859a10 10 0 0 1 14 0"/><path d="M8.5 16.429a5 5 0 0 1 7 0"/>"#,
    ),
    (
        Icon::WifiHigh,
        r#"<path d="M12 20h.01"/><path d="M5 12.859a10 10 0 0 1 14 0"/><path d="M8.5 16.429a5 5 0 0 1 7 0"/>"#,
    ),
    (Icon::WifiLow, r#"<path d="M12 20h.01"/><path d="M8.5 16.429a5 5 0 0 1 7 0"/>"#),
    (Icon::WifiZero, r#"<path d="M12 20h.01"/>"#),
    (Icon::X, r#"<path d="M18 6 6 18"/><path d="m6 6 12 12"/>"#),
    (
        Icon::TriangleAlert,
        r#"<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>"#,
    ),
];

impl Icon {
    /// The icon's SVG elements.
    pub fn elements(self) -> &'static str {
        DATA.iter().find(|(icon, _)| *icon == self).map(|(_, svg)| *svg).unwrap_or("")
    }

    /// A whole SVG document for the icon at `size` pixels, white on transparent.
    pub fn svg(self, size: u32) -> String {
        format!(
            r##"<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{}</svg>"##,
            self.elements()
        )
    }
}

/// A coverage mask: one byte of alpha per pixel.
pub struct Mask {
    pub width: usize,
    pub height: usize,
    pub coverage: Vec<u8>,
}

/// Rasterized icons by icon and size, the layers of steps that are slow to draw ([`crate::gfx::canvas::Canvas::layer`]),
/// and the screensavers' still parts ([`crate::gfx::canvas::Canvas::still`]), which the app drops when they no
/// longer show.
#[derive(Default)]
pub struct Icons {
    cache: RefCell<HashMap<(Icon, u32), Rc<Mask>>>,
    pub layers: RefCell<crate::gfx::hash::FxHashMap<u64, Rc<crate::gfx::image::Image>>>,
    pub stills: RefCell<crate::gfx::hash::FxHashMap<u64, Rc<crate::gfx::image::Image>>>,
    /// The coverage buffer circles and lines are worked out in, kept so each shape doesn't allocate its own.
    pub coverage: RefCell<Vec<f32>>,
}

impl Icons {
    /// The icon's mask at `size` CSS pixels (rounded to a whole pixel).
    pub fn mask(&self, icon: Icon, size: f32) -> Rc<Mask> {
        let px = size.round().max(1.0) as u32;
        if let Some(m) = self.cache.borrow().get(&(icon, px)) {
            return m.clone();
        }
        let mask = Rc::new(match crate::gfx::svg::render(&icon.svg(px), px, px) {
            Some(pixmap) => Mask {
                width: px as usize,
                height: px as usize,
                coverage: pixmap.pixels().iter().map(|p| p.alpha()).collect(),
            },
            None => Mask { width: 0, height: 0, coverage: Vec::new() },
        });
        self.cache.borrow_mut().insert((icon, px), mask.clone());
        mask
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_icon_has_data_and_draws() {
        let icons = Icons::default();
        for (icon, svg) in DATA {
            assert!(!svg.is_empty(), "{icon:?}");
            let mask = icons.mask(*icon, 24.0);
            assert_eq!((mask.width, mask.height), (24, 24));
            assert!(mask.coverage.iter().any(|&a| a > 128), "{icon:?} drew nothing");
        }
    }
}
