//! Colors and VO UI's dark theme (`ui/src/styles.css` `.dark`), with the accent derived from the printer's color as
//! `ui/src/lib/identity.ts` `accentVars(color, 'dark')` does.

/// A color with straight (not premultiplied) alpha.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug, Default)]
pub struct Color {
    pub r: u8,
    pub g: u8,
    pub b: u8,
    pub a: u8,
}

impl Color {
    /// An opaque color from `0xRRGGBB`.
    pub const fn hex(rgb: u32) -> Color {
        Color { r: (rgb >> 16) as u8, g: (rgb >> 8) as u8, b: rgb as u8, a: 255 }
    }

    /// `0xRRGGBB` at an alpha from 0 to 1, as CSS's `rgb(r g b / alpha)`.
    pub fn hex_alpha(rgb: u32, alpha: f32) -> Color {
        Color { a: (alpha.clamp(0.0, 1.0) * 255.0).round() as u8, ..Color::hex(rgb) }
    }

    pub const fn rgb(r: u8, g: u8, b: u8) -> Color {
        Color { r, g, b, a: 255 }
    }

    pub const TRANSPARENT: Color = Color { r: 0, g: 0, b: 0, a: 0 };
    pub const WHITE: Color = Color::hex(0xffffff);
    pub const BLACK: Color = Color::hex(0x000000);

    /// `#rgb` or `#rrggbb` (any case, surrounding space allowed), as `normalizeHex`; None for anything else.
    pub fn parse(text: &str) -> Option<Color> {
        let t = text.trim();
        let digits = t.strip_prefix('#')?;
        if !digits.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        match digits.len() {
            6 => u32::from_str_radix(digits, 16).ok().map(Color::hex),
            3 => {
                let v = u32::from_str_radix(digits, 16).ok()?;
                let (r, g, b) = ((v >> 8) & 0xf, (v >> 4) & 0xf, v & 0xf);
                Some(Color::hex(((r * 17) << 16) | ((g * 17) << 8) | (b * 17)))
            }
            _ => None,
        }
    }

    pub fn with_alpha(self, alpha: f32) -> Color {
        Color { a: (alpha.clamp(0.0, 1.0) * 255.0).round() as u8, ..self }
    }

    pub fn is_opaque(self) -> bool {
        self.a == 255
    }

    /// This color drawn over an opaque `below`.
    pub fn over(self, below: Color) -> Color {
        let a = self.a as f32 / 255.0;
        let mix = |top: u8, bottom: u8| (top as f32 * a + bottom as f32 * (1.0 - a)).round() as u8;
        Color::rgb(mix(self.r, below.r), mix(self.g, below.g), mix(self.b, below.b))
    }

    /// `t` of the way from this color to `other`, alpha included.
    pub fn mix(self, other: Color, t: f32) -> Color {
        let m = |a: u8, b: u8| (a as f32 + (b as f32 - a as f32) * t).round().clamp(0.0, 255.0) as u8;
        Color { r: m(self.r, other.r), g: m(self.g, other.g), b: m(self.b, other.b), a: m(self.a, other.a) }
    }

    /// Perceived lightness from 0 to 1 by QIDI's weights, as `qidiColorNearBackground` uses.
    pub fn luma(self) -> f32 {
        (self.r as f32 * 299.0 + self.g as f32 * 587.0 + self.b as f32 * 114.0) / 255000.0
    }

    pub fn to_skia(self) -> tiny_skia::Color {
        tiny_skia::Color::from_rgba8(self.r, self.g, self.b, self.a)
    }
}

/// VO UI's dark theme tokens. Field names follow the CSS variables (`--ink-2` is `ink_2`); `good`, `warn`, and `bad`
/// are `--green`, `--orange`, and `--red`, as Tailwind's `text-good` and friends name them.
#[derive(Clone, Debug, PartialEq)]
pub struct Theme {
    pub page: Color,
    pub canvas: Color,
    pub surface: Color,
    pub inset: Color,
    pub hover: Color,
    pub hover_2: Color,
    pub ink: Color,
    pub ink_2: Color,
    pub ink_3: Color,
    pub line: Color,
    pub line_strong: Color,
    pub field: Color,
    pub accent: Color,
    pub accent_2: Color,
    pub accent_ink: Color,
    pub accent_tint: Color,
    pub on_accent: Color,
    pub good: Color,
    pub good_tint: Color,
    pub warn: Color,
    pub warn_tint: Color,
    pub bad: Color,
    pub bad_tint: Color,
    pub crimson: Color,
    pub info: Color,
    pub rail: Color,
    /// `--series-1` to `--series-16`; `series[0]` is `--series-1`.
    pub series: [Color; 16],
}

impl Theme {
    /// The dark theme with Valve Oil's own amber, or with the printer's accent when it has one.
    pub fn dark(accent: Option<Color>) -> Theme {
        let mut theme = Theme {
            page: Color::hex(0x0b0f15),
            canvas: Color::hex(0x0d1117),
            surface: Color::hex(0x161c25),
            inset: Color::hex(0x1d2530),
            hover: Color::hex(0x1d2530),
            hover_2: Color::hex(0x253040),
            ink: Color::hex(0xf0f0f0),
            ink_2: Color::hex(0xa3adba),
            ink_3: Color::hex(0x909dac),
            line: Color::hex(0x2b3440),
            line_strong: Color::hex(0x3a4553),
            field: Color::hex(0x11161e),
            accent: Color::hex(0xf2b05a),
            accent_2: Color::hex(0xe39a3e),
            accent_ink: Color::hex(0xf2b05a),
            accent_tint: Color::hex_alpha(0xf2b05a, 0.14),
            on_accent: Color::hex(0x14100a),
            good: Color::hex(0x62c28e),
            good_tint: Color::hex_alpha(0x62c28e, 0.14),
            warn: Color::hex(0xf2b05a),
            warn_tint: Color::hex_alpha(0xf2b05a, 0.14),
            bad: Color::hex(0xf08a97),
            bad_tint: Color::hex_alpha(0xc84a5a, 0.18),
            crimson: Color::hex(0xc84a5a),
            info: Color::hex(0x6fb3f2),
            rail: Color::hex(0x090c11),
            series: [
                0x3987e5, 0xd95926, 0x199e70, 0xc98500, 0xd55181, 0x008300, 0x9085e9, 0xe66767, 0x4fb6c8, 0xb0b84a,
                0xc27be0, 0x7fb0e0, 0xe0a3c8, 0xd9c25a, 0x8fbf9f, 0xe39a6b,
            ]
            .map(Color::hex),
        };
        if let Some(color) = accent {
            let vars = accent_vars(color);
            theme.accent = vars.accent;
            theme.accent_2 = vars.accent_2;
            theme.accent_ink = vars.accent_ink;
            theme.accent_tint = vars.accent_tint;
            theme.on_accent = vars.on_accent;
        }
        theme
    }

    /// A series color by 1-based CSS number (`series(1)` is `--series-1`), wrapping past 16.
    pub fn series(&self, n: usize) -> Color {
        self.series[(n.max(1) - 1) % 16]
    }
}

/// VO UI's accent variables for the dark theme.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct AccentVars {
    pub accent: Color,
    pub accent_2: Color,
    pub accent_ink: Color,
    pub accent_tint: Color,
    pub on_accent: Color,
}

type Rgb = [f64; 3];

fn rgb_of(c: Color) -> Rgb {
    [c.r as f64, c.g as f64, c.b as f64]
}

fn color_of(c: Rgb) -> Color {
    let v = |x: f64| x.clamp(0.0, 255.0).round() as u8;
    Color::rgb(v(c[0]), v(c[1]), v(c[2]))
}

fn mix_rgb(a: Rgb, b: Rgb, t: f64) -> Rgb {
    [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]
}

fn to_hsl([r, g, b]: Rgb) -> Rgb {
    let (r, g, b) = (r / 255.0, g / 255.0, b / 255.0);
    let max = r.max(g).max(b);
    let min = r.min(g).min(b);
    let l = (max + min) / 2.0;
    let d = max - min;
    if d == 0.0 {
        return [0.0, 0.0, l];
    }
    let s = d / (1.0 - (2.0 * l - 1.0).abs());
    let h = if max == r {
        ((g - b) / d + 6.0) % 6.0
    } else if max == g {
        (b - r) / d + 2.0
    } else {
        (r - g) / d + 4.0
    };
    [h * 60.0, s, l]
}

fn from_hsl([h, s, l]: Rgb) -> Rgb {
    let c = (1.0 - (2.0 * l - 1.0).abs()) * s;
    let x = c * (1.0 - ((h / 60.0) % 2.0 - 1.0).abs());
    let m = l - c / 2.0;
    let (r, g, b) = if h < 60.0 {
        (c, x, 0.0)
    } else if h < 120.0 {
        (x, c, 0.0)
    } else if h < 180.0 {
        (0.0, c, x)
    } else if h < 240.0 {
        (0.0, x, c)
    } else if h < 300.0 {
        (x, 0.0, c)
    } else {
        (c, 0.0, x)
    };
    [(r + m) * 255.0, (g + m) * 255.0, (b + m) * 255.0]
}

/// The color's lightness moved `t` of the way to white, keeping hue and saturation.
fn lighten(c: Rgb, t: f64) -> Rgb {
    let [h, s, l] = to_hsl(c);
    from_hsl([h, s, l + (1.0 - l) * t])
}

fn luminance(c: Color) -> f64 {
    let lin = |v: u8| {
        let s = v as f64 / 255.0;
        if s <= 0.04045 {
            s / 12.92
        } else {
            ((s + 0.055) / 1.055).powf(2.4)
        }
    };
    0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b)
}

/// WCAG contrast ratio between two opaque colors, 1 to 21.
pub fn contrast(a: Color, b: Color) -> f64 {
    let (x, y) = (luminance(a), luminance(b));
    (x.max(y) + 0.05) / (x.min(y) + 0.05)
}

const TEXT_CONTRAST: f64 = 4.5;
const DARK_BACKGROUNDS: [u32; 5] = [0x0b0f15, 0x0d1117, 0x161c25, 0x1d2530, 0x253040];
const DARK_TINT: f64 = 0.14;
const DARK_INK: Color = Color::hex(0x14100a);

/// `accentVars(color, 'dark')`: the color fills buttons and bars; text in it is lightened only as far as it needs to
/// read on every dark background and on the tint; text on it is near-black or white, whichever reads better.
pub fn accent_vars(color: Color) -> AccentVars {
    let c = rgb_of(color);
    let mut behind: Vec<Color> = DARK_BACKGROUNDS.iter().map(|&b| Color::hex(b)).collect();
    behind.extend(DARK_BACKGROUNDS.iter().map(|&b| color_of(mix_rgb(rgb_of(Color::hex(b)), c, DARK_TINT))));
    let reads = |t: f64| behind.iter().all(|&b| contrast(color_of(lighten(c, t)), b) >= TEXT_CONTRAST);
    let mut lo = 0.0;
    let mut hi = 1.0;
    if !reads(0.0) {
        for _ in 0..24 {
            let t = (lo + hi) / 2.0;
            if reads(t) {
                hi = t;
            } else {
                lo = t;
            }
        }
    } else {
        hi = 0.0;
    }
    let accent = color_of(c);
    let best = if contrast(accent, DARK_INK) >= contrast(accent, Color::WHITE) { DARK_INK } else { Color::WHITE };
    AccentVars {
        accent,
        accent_2: color_of(mix_rgb(c, [0.0; 3], 0.08)),
        accent_ink: color_of(lighten(c, hi)),
        accent_tint: Color { a: (DARK_TINT * 255.0).round() as u8, ..accent },
        on_accent: if contrast(accent, best) >= TEXT_CONTRAST { best } else { Color::BLACK },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_hex_like_normalize_hex() {
        assert_eq!(Color::parse("#30A6A6"), Some(Color::hex(0x30a6a6)));
        assert_eq!(Color::parse(" #abc "), Some(Color::hex(0xaabbcc)));
        assert_eq!(Color::parse("30a6a6"), None);
        assert_eq!(Color::parse("#30a6a"), None);
        assert_eq!(Color::parse("#gggggg"), None);
    }

    #[test]
    fn amber_reads_as_is_on_dark() {
        // VO UI's own amber already reads on every dark background, so its text color is the accent itself.
        let vars = accent_vars(Color::hex(0xf2b05a));
        assert_eq!(vars.accent_ink, Color::hex(0xf2b05a));
        assert_eq!(vars.on_accent, DARK_INK);
        assert_eq!(vars.accent_tint, Color { a: 36, ..Color::hex(0xf2b05a) });
    }

    #[test]
    fn dark_accent_text_is_lightened_until_it_reads() {
        let vars = accent_vars(Color::hex(0x3f82cf));
        assert_ne!(vars.accent_ink, vars.accent);
        for bg in DARK_BACKGROUNDS {
            assert!(contrast(vars.accent_ink, Color::hex(bg)) >= TEXT_CONTRAST - 0.05);
        }
        // Lightening keeps the hue.
        let (h0, h1) = (to_hsl(rgb_of(vars.accent))[0], to_hsl(rgb_of(vars.accent_ink))[0]);
        assert!((h0 - h1).abs() < 2.0, "{h0} {h1}");
    }

    #[test]
    fn over_and_mix() {
        let tint = Color::hex_alpha(0xf2b05a, 0.14);
        let on_surface = tint.over(Color::hex(0x161c25));
        assert_eq!(on_surface, Color::rgb(53, 49, 44));
        assert_eq!(Color::BLACK.mix(Color::WHITE, 0.5), Color::rgb(128, 128, 128));
    }
}
