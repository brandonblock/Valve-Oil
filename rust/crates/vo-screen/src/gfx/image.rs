//! Pictures: G-code thumbnails decoded from PNG and the printer's rasterized icon, kept at the size they are drawn
//! and in the canvas's byte order (blue, green, red, alpha), so drawing an opaque one is a copy.

use std::hash::{Hash, Hasher};

/// Premultiplied pixels with an id that tells one picture from another for frame diffs.
pub struct Image {
    pub id: u64,
    pub width: usize,
    pub height: usize,
    /// Every pixel is opaque, so drawing it can copy instead of blend.
    pub opaque: bool,
    /// Blue, green, red, alpha bytes, row by row.
    bgra: Vec<u8>,
}

impl PartialEq for Image {
    fn eq(&self, other: &Self) -> bool {
        self.id == other.id && self.width == other.width && self.height == other.height
    }
}

impl std::fmt::Debug for Image {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Image({:x}, {}x{})", self.id, self.width, self.height)
    }
}

/// An id from anything hashable, such as a file's path and modification time.
pub fn image_id<T: Hash>(source: &T) -> u64 {
    let mut h = std::collections::hash_map::DefaultHasher::new();
    source.hash(&mut h);
    h.finish()
}

impl Image {
    /// From premultiplied RGBA rows, as decoders give them; an empty size makes a 1 by 1 transparent picture.
    pub fn new(id: u64, width: usize, height: usize, mut rgba: Vec<u8>) -> Image {
        rgba.chunks_exact_mut(4).for_each(|p| p.swap(0, 2));
        Image::from_bgra(id, width, height, rgba)
    }

    /// From premultiplied rows already in the canvas's byte order.
    pub fn from_bgra(id: u64, width: usize, height: usize, bgra: Vec<u8>) -> Image {
        if width == 0 || height == 0 || bgra.len() != width * height * 4 {
            return Image { id, width: 1, height: 1, opaque: false, bgra: vec![0; 4] };
        }
        let opaque = bgra.chunks_exact(4).all(|p| p[3] == 255);
        Image { id, width, height, opaque, bgra }
    }

    /// Premultiplied blue, green, red, alpha bytes, row by row.
    pub fn bgra(&self) -> &[u8] {
        &self.bgra
    }

    /// Decodes a PNG of up to `max_side` pixels a side; None when it isn't one.
    pub fn from_png(data: &[u8], id: u64, max_side: u32) -> Option<Image> {
        let mut decoder = png::Decoder::new(std::io::Cursor::new(data));
        decoder.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);
        let mut reader = decoder.read_info().ok()?;
        let info = reader.info();
        if info.width > max_side || info.height > max_side {
            return None;
        }
        let mut buf = vec![0; reader.output_buffer_size()];
        let frame = reader.next_frame(&mut buf).ok()?;
        let (w, h) = (frame.width as usize, frame.height as usize);
        let channels = frame.color_type.samples();
        let mut rgba = Vec::with_capacity(w * h * 4);
        for px in buf[..frame.buffer_size()].chunks_exact(channels) {
            let (r, g, b, a) = match channels {
                1 => (px[0], px[0], px[0], 255),
                2 => (px[0], px[0], px[0], px[1]),
                3 => (px[0], px[1], px[2], 255),
                _ => (px[0], px[1], px[2], px[3]),
            };
            let pm = |c: u8| ((c as u16 * a as u16 + 127) / 255) as u8;
            rgba.extend_from_slice(&[pm(r), pm(g), pm(b), a]);
        }
        Some(Image::new(id, w, h, rgba))
    }

    /// Decodes a PNG straight to `w` by `h`, a row at a time, averaging the source pixels under each new one, so a
    /// large thumbnail never sits in memory whole. Smaller or interlaced PNGs are decoded whole and resized.
    pub fn from_png_fit(data: &[u8], id: u64, w: usize, h: usize, max_side: u32) -> Option<Image> {
        let mut decoder = png::Decoder::new(std::io::Cursor::new(data));
        decoder.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);
        let mut reader = decoder.read_info().ok()?;
        let (sw, sh, interlaced) = {
            let info = reader.info();
            (info.width as usize, info.height as usize, info.interlaced)
        };
        if sw > max_side as usize || sh > max_side as usize || sw == 0 || sh == 0 {
            return None;
        }
        if interlaced || sw < w || sh < h {
            drop(reader);
            return Image::from_png(data, id, max_side).map(|img| {
                if img.width == w && img.height == h {
                    img
                } else {
                    img.resized(w, h)
                }
            });
        }
        let channels = reader.output_color_type().0.samples();
        let mut out = vec![0u8; w * h * 4];
        let mut acc = vec![0u32; w * 4];
        let mut counts = vec![0u32; w];
        let mut current = 0usize;
        let flush = |out: &mut Vec<u8>, acc: &mut Vec<u32>, counts: &mut Vec<u32>, row: usize| {
            for x in 0..w {
                let n = counts[x].max(1);
                for c in 0..4 {
                    out[(row * w + x) * 4 + c] = ((acc[x * 4 + c] + n / 2) / n) as u8;
                }
            }
            acc.iter_mut().for_each(|v| *v = 0);
            counts.iter_mut().for_each(|v| *v = 0);
        };
        let mut y = 0usize;
        while let Ok(Some(row)) = reader.next_row() {
            let target = (y * h / sh).min(h - 1);
            if target != current {
                flush(&mut out, &mut acc, &mut counts, current);
                current = target;
            }
            for (sx, px) in row.data().chunks_exact(channels).take(sw).enumerate() {
                let (r, g, b, a) = match channels {
                    1 => (px[0], px[0], px[0], 255),
                    2 => (px[0], px[0], px[0], px[1]),
                    3 => (px[0], px[1], px[2], 255),
                    _ => (px[0], px[1], px[2], px[3]),
                };
                let x = (sx * w / sw).min(w - 1);
                let a32 = a as u32;
                let pm = |c: u8| (c as u32 * a32 + 127) / 255;
                acc[x * 4] += pm(r);
                acc[x * 4 + 1] += pm(g);
                acc[x * 4 + 2] += pm(b);
                acc[x * 4 + 3] += a32;
                counts[x] += 1;
            }
            y += 1;
        }
        if y == 0 {
            return None;
        }
        flush(&mut out, &mut acc, &mut counts, current);
        Some(Image::new(image_id(&(id, w, h)), w, h, out))
    }

    /// From a tiny-skia pixmap (already premultiplied).
    pub fn from_pixmap(pixmap: &tiny_skia::Pixmap, id: u64) -> Image {
        Image::new(id, pixmap.width() as usize, pixmap.height() as usize, pixmap.data().to_vec())
    }

    /// Resized to `w` by `h` by averaging the source pixels under each new one (or bilinear when enlarging).
    pub fn resized(&self, w: usize, h: usize) -> Image {
        let mut out = vec![0u8; w * h * 4];
        if self.width == 0 || self.height == 0 || w == 0 || h == 0 {
            return Image::from_bgra(self.id ^ 0x5157, w, h, out);
        }
        let sx = self.width as f32 / w as f32;
        let sy = self.height as f32 / h as f32;
        for y in 0..h {
            for x in 0..w {
                let mut acc = [0f32; 4];
                let mut weight = 0f32;
                if sx > 1.0 || sy > 1.0 {
                    let (x0, x1) = ((x as f32 * sx) as usize, (((x + 1) as f32 * sx).ceil() as usize).min(self.width));
                    let (y0, y1) = ((y as f32 * sy) as usize, (((y + 1) as f32 * sy).ceil() as usize).min(self.height));
                    for yy in y0..y1.max(y0 + 1) {
                        for xx in x0..x1.max(x0 + 1) {
                            let i = (yy * self.width + xx) * 4;
                            for (c, a) in acc.iter_mut().enumerate() {
                                *a += self.bgra[i + c] as f32;
                            }
                            weight += 1.0;
                        }
                    }
                } else {
                    let fx = ((x as f32 + 0.5) * sx - 0.5).max(0.0);
                    let fy = ((y as f32 + 0.5) * sy - 0.5).max(0.0);
                    let (ix, iy) = (fx as usize, fy as usize);
                    let (tx, ty) = (fx - ix as f32, fy - iy as f32);
                    for (dx, dy, wgt) in [
                        (0, 0, (1.0 - tx) * (1.0 - ty)),
                        (1, 0, tx * (1.0 - ty)),
                        (0, 1, (1.0 - tx) * ty),
                        (1, 1, tx * ty),
                    ] {
                        let (xx, yy) = ((ix + dx).min(self.width - 1), (iy + dy).min(self.height - 1));
                        let i = (yy * self.width + xx) * 4;
                        for (c, a) in acc.iter_mut().enumerate() {
                            *a += self.bgra[i + c] as f32 * wgt;
                        }
                        weight += wgt;
                    }
                }
                let o = (y * w + x) * 4;
                for c in 0..4 {
                    out[o + c] = (acc[c] / weight).round().clamp(0.0, 255.0) as u8;
                }
            }
        }
        Image::from_bgra(image_id(&(self.id, w, h)), w, h, out)
    }

    /// A canvas's pixels (`sw` by `sh`, as the canvas keeps them) shrunk to `w` by `h`, the same pixels
    /// [`Image::resized`] gives for a picture of them, without copying them into one first: each new pixel's source
    /// span is worked out as `resized` works it out, and summed in integers. A size that isn't smaller goes through
    /// `resized`.
    pub fn shrunk(id: u64, src: &[u32], sw: usize, sh: usize, w: usize, h: usize) -> Image {
        let (sx, sy) = (sw as f32 / w.max(1) as f32, sh as f32 / h.max(1) as f32);
        if sw == 0 || sh == 0 || w == 0 || h == 0 || src.len() != sw * sh || !(sx > 1.0 || sy > 1.0) {
            let bgra = bytemuck::cast_slice::<u32, u8>(src).to_vec();
            let img = Image::from_bgra(id, sw, sh, bgra).resized(w, h);
            return Image { id, ..img };
        }
        let span = |i: usize, k: f32, n: usize| {
            let a = (i as f32 * k) as usize;
            let b = (((i + 1) as f32 * k).ceil() as usize).min(n);
            (a, b.max(a + 1))
        };
        let cols: Vec<(usize, usize)> = (0..w).map(|x| span(x, sx, sw)).collect();
        let mut out = vec![0u8; w * h * 4];
        let mut acc = vec![[0u32; 4]; w];
        for y in 0..h {
            let (y0, y1) = span(y, sy, sh);
            acc.fill([0; 4]);
            for row in src[y0 * sw..y1 * sw].chunks_exact(sw) {
                for (a, &(x0, x1)) in acc.iter_mut().zip(&cols) {
                    for p in &row[x0..x1] {
                        let b = p.to_ne_bytes();
                        a[0] += b[0] as u32;
                        a[1] += b[1] as u32;
                        a[2] += b[2] as u32;
                        a[3] += b[3] as u32;
                    }
                }
            }
            for (x, (a, &(x0, x1))) in acc.iter().zip(&cols).enumerate() {
                let n = ((x1 - x0) * (y1 - y0)) as u32;
                for c in 0..4 {
                    // Rounded half up, as resized's division and round() give for these sums.
                    out[(y * w + x) * 4 + c] = ((2 * a[c] + n) / (2 * n)) as u8;
                }
            }
        }
        Image::from_bgra(id, w, h, out)
    }

    /// CSS `grayscale(1)` with `opacity`, as VO UI's faded thumbnail behind the part printed so far.
    pub fn grayscale(&self, opacity: f32) -> Image {
        let mut bgra = self.bgra.clone();
        for px in bgra.chunks_exact_mut(4) {
            let l = 0.2126 * px[2] as f32 + 0.7152 * px[1] as f32 + 0.0722 * px[0] as f32;
            let v = (l * opacity).round() as u8;
            px[0] = v;
            px[1] = v;
            px[2] = v;
            px[3] = (px[3] as f32 * opacity).round() as u8;
        }
        Image::from_bgra(image_id(&(self.id, "gray", (opacity * 1000.0) as u32)), self.width, self.height, bgra)
    }

    /// This picture drawn over an opaque `background`, so drawing it is a copy.
    pub fn over(&self, background: crate::gfx::color::Color) -> Image {
        let mut bgra = self.bgra.clone();
        let bg = [background.b, background.g, background.r];
        for px in bgra.chunks_exact_mut(4) {
            let ia = 255 - px[3] as u32;
            for (c, b) in px.iter_mut().zip(bg) {
                *c = (*c as u32 + (b as u32 * ia + 127) / 255).min(255) as u8;
            }
            px[3] = 255;
        }
        Image::from_bgra(image_id(&(self.id, "over", background)), self.width, self.height, bgra)
    }

    /// The rows from `top` to `bottom` (exclusive) of the picture whose bottom-most non-transparent row is found,
    /// as the slicer's picture of a part sits in its thumbnail. None for an empty picture.
    pub fn opaque_rows(&self) -> Option<(usize, usize)> {
        let row_has_ink = |y: usize| (0..self.width).any(|x| self.bgra[(y * self.width + x) * 4 + 3] > 16);
        let top = (0..self.height).find(|&y| row_has_ink(y))?;
        let bottom = (0..self.height).rev().find(|&y| row_has_ink(y))? + 1;
        Some((top, bottom))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn png_of(w: u32, h: u32, rgba: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        let mut enc = png::Encoder::new(&mut out, w, h);
        enc.set_color(png::ColorType::Rgba);
        enc.set_depth(png::BitDepth::Eight);
        enc.write_header().unwrap().write_image_data(rgba).unwrap();
        out
    }

    #[test]
    fn decodes_and_premultiplies() {
        let data = png_of(2, 1, &[255, 0, 0, 255, 255, 255, 255, 128]);
        let img = Image::from_png(&data, 1, 300).unwrap();
        assert_eq!(img.bgra(), vec![0, 0, 255, 255, 128, 128, 128, 128], "red, then half-covered white, as B G R A");
        assert!(Image::from_png(&data, 1, 1).is_none(), "too large");
        assert!(Image::from_png(b"not a png", 1, 300).is_none());
    }

    #[test]
    fn decodes_large_pngs_a_row_at_a_time() {
        // 4x4 of white on the left half and black on the right, to 2x2.
        let mut rgba = Vec::new();
        for _ in 0..4 {
            rgba.extend([255, 255, 255, 255, 255, 255, 255, 255, 0, 0, 0, 255, 0, 0, 0, 255]);
        }
        let img = Image::from_png_fit(&png_of(4, 4, &rgba), 1, 2, 2, 300).unwrap();
        assert_eq!(img.bgra(), [255, 255, 255, 255, 0, 0, 0, 255, 255, 255, 255, 255, 0, 0, 0, 255]);
        // A smaller one is enlarged.
        assert_eq!(Image::from_png_fit(&png_of(1, 1, &[9, 9, 9, 255]), 1, 2, 2, 300).unwrap().width, 2);
    }

    #[test]
    fn resizes_by_averaging() {
        let img =
            Image::new(1, 2, 2, [[0, 0, 0, 255], [255, 255, 255, 255], [0, 0, 0, 255], [255, 255, 255, 255]].concat());
        let one = img.resized(1, 1);
        assert_eq!(one.bgra(), vec![128, 128, 128, 255]);
    }

    #[test]
    fn shrinking_a_canvas_matches_resizing_a_picture_of_it() {
        let mut seed = 0x2545_f491_4f6c_dd1du64;
        let mut next = || {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            seed
        };
        for (sw, sh, w, h) in
            [(800, 480, 184, 110), (800, 480, 60, 36), (97, 41, 30, 13), (64, 64, 63, 20), (8, 8, 16, 4)]
        {
            // Runs of one color with noise between, as drawings have, and every channel's extremes.
            let src: Vec<u32> = (0..sw * sh)
                .map(|i| match next() % 4 {
                    0 => 0xffff_ffff,
                    1 => 0xff00_0000 | (i as u32 / 7).wrapping_mul(0x0101_0101) & 0x00ff_ffff,
                    _ => 0xff00_0000 | (next() as u32 & 0x00ff_ffff),
                })
                .collect();
            let picture = Image::from_bgra(1, sw, sh, bytemuck::cast_slice::<u32, u8>(&src).to_vec());
            let resized = picture.resized(w, h);
            let shrunk = Image::shrunk(1, &src, sw, sh, w, h);
            assert_eq!((shrunk.width, shrunk.height, shrunk.opaque), (resized.width, resized.height, resized.opaque));
            assert!(shrunk.bgra() == resized.bgra(), "{sw}x{sh} to {w}x{h}");
        }
    }

    #[test]
    fn finds_the_part() {
        let mut rgba = vec![0u8; 4 * 4 * 4];
        for y in 1..3 {
            rgba[(y * 4 + 1) * 4 + 3] = 255;
        }
        let img = Image::new(1, 4, 4, rgba);
        assert_eq!(img.opaque_rows(), Some((1, 3)));
    }
}
