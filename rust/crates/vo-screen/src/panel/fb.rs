//! The framebuffer, mapped into memory. The Max 4's is 800x480 landscape; the Plus 5's and Smart 5's are 480x800
//! with the panel mounted turned, so the upright screen is turned as it's copied in: upright (x, y) shows at
//! framebuffer (y, height - 1 - x), as QIDI's app draws it (`installer/runtime/update_screen.py`).
//!
//! Rockchip's kernel keeps the bootloader's logo on the display until a program sets the framebuffer's mode, so the VO
//! screen sets it as it is once its first frame is in ([`Framebuffer::show`]), as QIDI's app and the boot animation
//! (`installer/system/vo_boot_animation.py`) do. Without that, a boot the animation doesn't play leaves the logo showing
//! over everything the VO screen draws.

use crate::gfx::geom::IRect;
use crate::ui::frame::Panel;
use std::fs::{File, OpenOptions};
use std::os::unix::io::AsRawFd;
use std::path::Path;
use vo_common::device;

const FBIOGET_VSCREENINFO: u64 = 0x4600;
const FBIOPUT_VSCREENINFO: u64 = 0x4601;
const FBIOGET_FSCREENINFO: u64 = 0x4602;
/// `fb_var_screeninfo.activate`, as u32s in, and the flag that sets the mode now even when it is unchanged.
const ACTIVATE: usize = 21;
const FB_ACTIVATE_FORCE: u32 = 128;

/// Where a framebuffer's pixels are and how they're laid out.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Geometry {
    pub width: usize,
    pub height: usize,
    /// Bytes per pixel: 2, 3, or 4.
    pub pixel_bytes: usize,
    /// Bit offset and length of red, green, and blue in a pixel.
    pub channels: [(u32, u32); 3],
    /// Bytes from one row to the next.
    pub stride: usize,
    /// Byte offset of the visible screen's first pixel.
    pub start: usize,
}

impl Geometry {
    /// The panel is mounted turned: a portrait framebuffer showing the upright landscape screen.
    pub fn turned(&self) -> bool {
        self.height > self.width
    }

    /// The upright screen's size.
    pub fn upright(&self) -> (usize, usize) {
        if self.turned() {
            (self.height, self.width)
        } else {
            (self.width, self.height)
        }
    }

    /// Whether the VO screen can draw on this framebuffer: an 800x480 screen either way round in 16, 24, or 32 bits.
    pub fn supported(&self) -> Result<(), String> {
        if self.upright() != (800, 480) {
            return Err(format!("the screen is {}x{}, not 800x480", self.width, self.height));
        }
        if !matches!(self.pixel_bytes, 2..=4)
            || self.channels.iter().any(|(o, l)| *l == 0 || *l > 8 || o + l > self.pixel_bytes as u32 * 8)
        {
            return Err(format!("unsupported pixel format: {} bytes, RGB {:?}", self.pixel_bytes, self.channels));
        }
        if self.stride < self.width * self.pixel_bytes {
            return Err(format!("row stride {} is shorter than a row", self.stride));
        }
        Ok(())
    }

    /// The framebuffer pixel an upright (x, y) shows at.
    pub fn to_fb(&self, x: usize, y: usize) -> (usize, usize) {
        if self.turned() {
            (y, self.height - 1 - x)
        } else {
            (x, y)
        }
    }

    /// Packs an opaque RGB pixel into `out` (`pixel_bytes` long).
    #[inline]
    pub fn pack(&self, r: u8, g: u8, b: u8, out: &mut [u8]) {
        let mut v: u32 = 0;
        for ((offset, length), c) in self.channels.iter().zip([r, g, b]) {
            v |= ((c as u32) >> (8 - length)) << offset;
        }
        out.copy_from_slice(&v.to_le_bytes()[..self.pixel_bytes]);
    }
}

/// Reads the geometry of the framebuffer device opened from `path`.
pub fn geometry(file: &File, path: &Path) -> Result<Geometry, String> {
    let mut var = [0u32; 40];
    let mut fix = [0u8; 80];
    // Each buffer is as large as the kernel struct its ioctl fills (160 and 80 bytes, on a 64-bit kernel).
    device::ioctl(file, path, FBIOGET_VSCREENINFO, bytemuck::cast_slice_mut(&mut var))
        .map_err(|e| format!("FBIOGET_VSCREENINFO: {}", device::strerror(&e)))?;
    device::ioctl(file, path, FBIOGET_FSCREENINFO, &mut fix)
        .map_err(|e| format!("FBIOGET_FSCREENINFO: {}", device::strerror(&e)))?;
    parse(&var, &fix)
}

/// `var`, the framebuffer's mode as it is, set again by FBIOPUT_VSCREENINFO: now, even though nothing changed.
pub fn forced(mut var: [u32; 40]) -> [u32; 40] {
    var[ACTIVATE] = FB_ACTIVATE_FORCE;
    var
}

/// `struct fb_var_screeninfo` (as u32s) and `struct fb_fix_screeninfo` (as bytes, 64-bit layout).
pub fn parse(var: &[u32; 40], fix: &[u8; 80]) -> Result<Geometry, String> {
    let (width, height, xoffset, yoffset, bits) =
        (var[0] as usize, var[1] as usize, var[4] as usize, var[5] as usize, var[6]);
    let channels = [(var[8], var[9]), (var[11], var[12]), (var[14], var[15])];
    if !matches!(bits, 16 | 24 | 32) || width == 0 || height == 0 {
        return Err(format!("unsupported framebuffer: {width}x{height} at {bits} bits"));
    }
    let pixel_bytes = bits as usize / 8;
    // line_length follows id[16], smem_start (8), smem_len, type, type_aux, visual, and three u16 pan steps.
    let line_length = u32::from_le_bytes([fix[48], fix[49], fix[50], fix[51]]) as usize;
    let stride = if line_length > 0 { line_length } else { var[2] as usize * pixel_bytes };
    Ok(Geometry { width, height, pixel_bytes, channels, stride, start: yoffset * stride + xoffset * pixel_bytes })
}

/// The framebuffer as a panel the renderer draws on.
pub struct Framebuffer {
    pub geometry: Geometry,
    map: *mut u8,
    len: usize,
    file: File,
    path: std::path::PathBuf,
    /// The turned copy's lines, kept between writes.
    lines: Vec<u32>,
}

impl Framebuffer {
    /// Opens and maps the framebuffer; Err with why when the VO screen can't draw on it.
    pub fn open(path: &Path) -> Result<Framebuffer, String> {
        let file =
            OpenOptions::new().read(true).write(true).open(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let geometry = geometry(&file, path)?;
        geometry.supported()?;
        let len = geometry.start + geometry.stride * geometry.height;
        // SAFETY: a shared mapping of the device's first `len` bytes, which the kernel checks against its memory.
        let map = unsafe {
            libc::mmap(
                std::ptr::null_mut(),
                len,
                libc::PROT_READ | libc::PROT_WRITE,
                libc::MAP_SHARED,
                file.as_raw_fd(),
                0,
            )
        };
        if map == libc::MAP_FAILED {
            return Err(format!("mmap {}: {}", path.display(), std::io::Error::last_os_error()));
        }
        Ok(Framebuffer { geometry, map: map as *mut u8, len, file, path: path.to_path_buf(), lines: Vec::new() })
    }

    fn memory(&mut self) -> &mut [u8] {
        // SAFETY: the mapping is `len` bytes, lives as long as self, and only this process writes through it.
        unsafe { std::slice::from_raw_parts_mut(self.map, self.len) }
    }
}

impl Drop for Framebuffer {
    fn drop(&mut self) {
        // SAFETY: unmaps exactly what open() mapped.
        unsafe { libc::munmap(self.map as *mut libc::c_void, self.len) };
    }
}

impl Panel for Framebuffer {
    fn write(&mut self, region: IRect, bgra: &[u8]) {
        let g = self.geometry;
        let mut lines = std::mem::take(&mut self.lines);
        blit_with(&g, self.memory(), region, bgra, &mut lines);
        self.lines = lines;
    }

    fn show(&mut self) -> Result<(), String> {
        let mut var = [0u32; 40];
        device::ioctl(&self.file, &self.path, FBIOGET_VSCREENINFO, bytemuck::cast_slice_mut(&mut var))
            .map_err(|e| format!("FBIOGET_VSCREENINFO: {}", device::strerror(&e)))?;
        let mut var = forced(var);
        device::ioctl(&self.file, &self.path, FBIOPUT_VSCREENINFO, bytemuck::cast_slice_mut(&mut var))
            .map_err(|e| format!("FBIOPUT_VSCREENINFO: {}", device::strerror(&e)))
    }
}

/// The printers' 32-bit pixel format: red at bit 16, green at 8, blue at 0, so B, G, R, X bytes in memory, as the
/// canvas keeps its pixels.
const BGRX: [(u32, u32); 3] = [(16, 8), (8, 8), (0, 8)];

/// The canvas's fourth byte is 255 and the framebuffer's is left 0, as QIDI's app writes it.
const RGB: u32 = u32::from_ne_bytes([255, 255, 255, 0]);

/// [`RGB`] for four pixels.
const MASK: u128 = u128::from_ne_bytes([255, 255, 255, 0, 255, 255, 255, 0, 255, 255, 255, 0, 255, 255, 255, 0]);

/// `dst` from `src`, less each pixel's fourth byte, four pixels at a time.
#[inline]
fn copy_rgb(dst: &mut [u8], src: &[u8]) {
    let (mut d16, mut s16) = (dst.chunks_exact_mut(16), src.chunks_exact(16));
    for (d, s) in (&mut d16).zip(&mut s16) {
        let v = u128::from_ne_bytes(s.try_into().expect("16 bytes")) & MASK;
        d.copy_from_slice(&v.to_ne_bytes());
    }
    for (d, s) in d16.into_remainder().chunks_exact_mut(4).zip(s16.remainder().chunks_exact(4)) {
        d.copy_from_slice(&[s[0], s[1], s[2], 0]);
    }
}

/// Copies an upright region (premultiplied opaque B, G, R, A bytes) into framebuffer memory, turning it when the
/// panel is turned.
pub fn blit(g: &Geometry, memory: &mut [u8], region: IRect, bgra: &[u8]) {
    blit_with(g, memory, region, bgra, &mut Vec::new());
}

/// [`blit`], with the turned copy's lines in `lines`, kept by the caller between writes.
fn blit_with(g: &Geometry, memory: &mut [u8], region: IRect, bgra: &[u8], lines: &mut Vec<u32>) {
    let (rw, rh) = (region.w as usize, region.h as usize);
    let pb = g.pixel_bytes;
    let bgrx = pb == 4 && g.channels == BGRX;
    if !g.turned() {
        for y in 0..rh {
            let row = g.start + (region.y as usize + y) * g.stride + region.x as usize * pb;
            let src = &bgra[y * rw * 4..(y + 1) * rw * 4];
            let dst = &mut memory[row..row + rw * pb];
            if bgrx {
                // The canvas's own order: a row is a copy, less the fourth byte.
                copy_rgb(dst, src);
            } else {
                for (d, s) in dst.chunks_exact_mut(pb).zip(src.chunks_exact(4)) {
                    g.pack(s[2], s[1], s[0], d);
                }
            }
        }
        return;
    }
    // Turned: each upright column becomes a framebuffer row, read bottom to top.
    if bgrx && rh > 0 {
        lines.clear();
        lines.resize(4 * rh, 0);
        blit_turned_bgrx(g, memory, region, bgra, lines);
        return;
    }
    let mut line = vec![0u8; rh * pb];
    for x in 0..rw {
        let ux = region.x as usize + x;
        for y in 0..rh {
            let s = &bgra[(y * rw + x) * 4..][..4];
            g.pack(s[2], s[1], s[0], &mut line[y * pb..(y + 1) * pb]);
        }
        let (fx, fy) = g.to_fb(ux, region.y as usize);
        let at = g.start + fy * g.stride + fx * pb;
        memory[at..at + rh * pb].copy_from_slice(&line);
    }
}

/// The turned copy for 32-bit BGRX, the Plus 5's and Smart 5's: four upright columns at a time, each upright row's four
/// pixels read in one 16-byte load and spread over four lines, and each line written to its framebuffer row in one run.
fn blit_turned_bgrx(g: &Geometry, memory: &mut [u8], region: IRect, src: &[u8], lines: &mut [u32]) {
    let (rw, rh) = (region.w as usize, region.h as usize);
    let mut x = 0;
    while x < rw {
        let n = 4.min(rw - x);
        let (l0, rest) = lines.split_at_mut(rh);
        let (l1, rest) = rest.split_at_mut(rh);
        let (l2, l3) = rest.split_at_mut(rh);
        if n == 4 {
            let rows = src.chunks_exact(rw * 4).map(|row| &row[x * 4..x * 4 + 16]);
            let lines = l0.iter_mut().zip(l1.iter_mut()).zip(l2.iter_mut()).zip(l3.iter_mut());
            for (px, (((a, b), c), d)) in rows.zip(lines) {
                let v = u128::from_ne_bytes(px.try_into().expect("16 bytes")) & MASK;
                [*a, *b, *c, *d] = bytemuck::cast::<u128, [u32; 4]>(v);
            }
        } else {
            for (k, line) in [l0, l1, l2].into_iter().take(n).enumerate() {
                for (y, p) in line.iter_mut().enumerate() {
                    let at = (y * rw + x + k) * 4;
                    *p = u32::from_ne_bytes(src[at..at + 4].try_into().expect("4 bytes")) & RGB;
                }
            }
        }
        for (k, line) in lines.chunks_exact(rh).take(n).enumerate() {
            let (fx, fy) = g.to_fb(region.x as usize + x + k, region.y as usize);
            let at = g.start + fy * g.stride + fx * 4;
            memory[at..at + rh * 4].copy_from_slice(bytemuck::cast_slice(line));
        }
        x += n;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn var(width: u32, height: u32) -> [u32; 40] {
        let mut v = [0u32; 40];
        v[0] = width;
        v[1] = height;
        v[2] = width;
        v[3] = height * 2;
        v[6] = 32;
        v[8] = 16;
        v[9] = 8;
        v[11] = 8;
        v[12] = 8;
        v[14] = 0;
        v[15] = 8;
        v
    }

    fn fix(stride: u32) -> [u8; 80] {
        let mut f = [0u8; 80];
        f[48..52].copy_from_slice(&stride.to_le_bytes());
        f
    }

    #[test]
    fn showing_sets_the_mode_as_it_is_now() {
        let v = var(480, 800);
        let shown = forced(v);
        // xres through the four color fields are 20 u32s, then nonstd, then activate.
        assert_eq!(shown[21], 128, "FB_ACTIVATE_NOW with FB_ACTIVATE_FORCE");
        assert_eq!(shown[..21], v[..21], "the mode itself is unchanged");
        assert_eq!(shown[22..], v[22..]);
    }

    #[test]
    fn reads_both_panels() {
        let max4 = parse(&var(800, 480), &fix(3200)).unwrap();
        assert!(!max4.turned() && max4.supported().is_ok());
        let plus5 = parse(&var(480, 800), &fix(1920)).unwrap();
        assert!(plus5.turned() && plus5.supported().is_ok());
        assert_eq!(plus5.upright(), (800, 480));
        assert!(parse(&var(1024, 600), &fix(4096)).unwrap().supported().is_err(), "another size isn't supported");
    }

    #[test]
    fn the_turned_copy_by_tiles_matches_a_pixel_at_a_time() {
        let g = parse(&var(480, 800), &fix(1920)).unwrap();
        // Widths that leave none to three columns over from the copy's groups of four.
        for w in 40..44 {
            let region = IRect::new(37, 11, w as i32, 23);
            let bgra: Vec<u8> = (0..w * 23 * 4).map(|i| (i * 7 % 251) as u8).collect();
            let mut tiled = vec![0u8; 1920 * 800];
            blit(&g, &mut tiled, region, &bgra);
            let mut reference = vec![0u8; 1920 * 800];
            for y in 0..23 {
                for x in 0..w {
                    let s = &bgra[(y * w + x) * 4..][..4];
                    let (fx, fy) = g.to_fb(37 + x, 11 + y);
                    g.pack(s[2], s[1], s[0], &mut reference[fy * 1920 + fx * 4..][..4]);
                }
            }
            assert!(tiled == reference, "{w} wide");
        }
    }

    #[test]
    fn turned_panels_show_upright_pixels_where_qidis_app_does() {
        let g = parse(&var(480, 800), &fix(1920)).unwrap();
        // Upright top-left shows at the framebuffer's bottom-left; upright top-right at its top-left.
        assert_eq!(g.to_fb(0, 0), (0, 799));
        assert_eq!(g.to_fb(799, 0), (0, 0));
        assert_eq!(g.to_fb(799, 479), (479, 0));
        let mut memory = vec![0u8; 1920 * 800];
        // A 2x1 region at upright (10, 20): red then green, as the canvas keeps them.
        blit(&g, &mut memory, IRect::new(10, 20, 2, 1), &[0, 0, 255, 255, 0, 255, 0, 255]);
        let px = |x: usize, y: usize| &memory[y * 1920 + x * 4..][..4];
        assert_eq!(px(20, 789), &[0, 0, 255, 0], "red at bit 16: B G R X bytes");
        assert_eq!(px(20, 788), &[0, 255, 0, 0]);
    }

    #[test]
    fn landscape_blit_and_16_bit_packing() {
        let g = parse(&var(800, 480), &fix(3200)).unwrap();
        let mut memory = vec![0u8; 3200 * 480];
        blit(&g, &mut memory, IRect::new(1, 2, 1, 1), &[1, 2, 3, 255]);
        assert_eq!(&memory[2 * 3200 + 4..][..4], &[1, 2, 3, 0]);
        let rgb565 = Geometry { pixel_bytes: 2, channels: [(11, 5), (5, 6), (0, 5)], ..g };
        let mut out = [0u8; 2];
        rgb565.pack(255, 255, 255, &mut out);
        assert_eq!(out, [0xff, 0xff]);
    }

    /// Colors drawn on the canvas every way it draws (a fill, tiny-skia's paths, a decoded picture) land in each
    /// panel's bytes as themselves, with red and blue where the panel keeps them.
    #[test]
    fn canvas_colors_land_in_the_framebuffer_unswapped() {
        use crate::gfx::canvas::{rrect_path, Canvas};
        use crate::gfx::color::Color;
        use crate::gfx::geom::Rect;
        use crate::gfx::icons::Icons;
        use crate::gfx::image::Image;
        use crate::gfx::text::Fonts;

        let (fonts, icons) = (Fonts::new(), Icons::default());
        let region = IRect::new(100, 40, 30, 10);
        let mut data = vec![0u32; 30 * 10];
        let mut c = Canvas::new(&mut data, region, &fonts, &icons);
        // #123456 everywhere, #c81e0a from tiny-skia over x 110 to 119, and #0a64f0 from a picture over x 120 on.
        c.clear(Color::hex(0x123456));
        let path = rrect_path(Rect::new(110.0, 40.0, 10.0, 10.0), [0.0; 4]).unwrap();
        c.fill_path(&path, Color::hex(0xc81e0a), tiny_skia::FillRule::Winding);
        let picture = Image::new(1, 10, 10, [10, 100, 240, 255].repeat(100));
        c.image(&picture, 120, 40, Rect::new(120.0, 40.0, 10.0, 10.0), [0.0; 4], 1.0);
        let bgra: &[u8] = bytemuck::cast_slice(&data);
        let expect = [(105, [0x56, 0x34, 0x12, 0]), (115, [0x0a, 0x1e, 0xc8, 0]), (125, [0xf0, 0x64, 0x0a, 0])];

        let max4 = parse(&var(800, 480), &fix(3200)).unwrap();
        let plus5 = parse(&var(480, 800), &fix(1920)).unwrap();
        for g in [max4, plus5] {
            let mut memory = vec![0u8; g.stride * g.height];
            blit(&g, &mut memory, region, bgra);
            for (x, bytes) in expect {
                let (fx, fy) = g.to_fb(x, 45);
                assert_eq!(&memory[fy * g.stride + fx * 4..][..4], &bytes, "upright x {x}, turned {}", g.turned());
            }
        }
        // A 16-bit panel packs red at the top.
        let rgb565 = Geometry { pixel_bytes: 2, channels: [(11, 5), (5, 6), (0, 5)], stride: 1600, ..max4 };
        let mut memory = vec![0u8; 1600 * 480];
        blit(&rgb565, &mut memory, IRect::new(0, 0, 1, 1), &[0, 0, 255, 255]);
        assert_eq!(&memory[..2], &0xf800u16.to_le_bytes(), "pure red in RGB565");
    }
}
