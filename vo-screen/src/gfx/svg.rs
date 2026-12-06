//! SVG documents drawn as an `<img>` draws them: scaled to fit the box, centered, aspect kept. Used for lucide icons
//! and the printer's icon from VO UI. Nothing in a document is fetched: images and fonts in it are left out.

use tiny_skia::{Pixmap, Transform};

/// The largest SVG accepted, as VO UI's `ICON_MAX_BYTES`.
pub const MAX_BYTES: usize = 64 * 1024;

/// The document drawn into a `width` by `height` pixmap (premultiplied RGBA), or None when it isn't a usable SVG.
pub fn render(svg: &str, width: u32, height: u32) -> Option<Pixmap> {
    if svg.len() > MAX_BYTES || width == 0 || height == 0 {
        return None;
    }
    let tree = resvg::usvg::Tree::from_str(svg, &resvg::usvg::Options::default()).ok()?;
    let size = tree.size();
    let scale = (width as f32 / size.width()).min(height as f32 / size.height());
    let dx = (width as f32 - size.width() * scale) / 2.0;
    let dy = (height as f32 - size.height() * scale) / 2.0;
    let mut pixmap = Pixmap::new(width, height)?;
    resvg::render(&tree, Transform::from_row(scale, 0.0, 0.0, scale, dx, dy), &mut pixmap.as_mut());
    Some(pixmap)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fits_and_centers() {
        let svg = r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10" fill="#f00"/></svg>"##;
        let p = render(svg, 20, 40).unwrap();
        let alpha = |x: u32, y: u32| p.pixel(x, y).unwrap().alpha();
        assert_eq!(alpha(10, 20), 255);
        assert_eq!(alpha(10, 5), 0, "a square in a tall box leaves room above");
        assert_eq!(alpha(10, 35), 0);
    }

    #[test]
    fn refuses_what_isnt_svg() {
        assert!(render("<html></html>", 10, 10).is_none());
        assert!(render(&"x".repeat(MAX_BYTES + 1), 10, 10).is_none());
    }
}
