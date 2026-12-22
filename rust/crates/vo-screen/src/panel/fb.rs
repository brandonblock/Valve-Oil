//! The framebuffer, mapped into memory. The Max 4's is 800x480 landscape; the Plus 5's and Smart 5's are 480x800
//! with the panel mounted turned, so the upright screen is turned as it's copied in: upright (x, y) shows at
//! framebuffer (y, height - 1 - x), as QIDI's app draws it (`installer/runtime/update_screen.py`). The Q2's is 480x272
//! landscape, which the screen is scaled down to ([`Scale::for_panel`]).
//!
//! Rockchip's kernel keeps the bootloader's logo on the display until a program sets the framebuffer's mode, so the VO
//! screen sets it as it is once its first frame is in ([`Framebuffer::show`]), as QIDI's app and the boot animation
//! (`installer/system/vo_boot_animation.py`) do. Without that, a boot the animation doesn't play leaves the logo showing
//! over everything the VO screen draws.

use crate::gfx::geom::{IRect, Scale};
use crate::ui::frame::Panel;
use std::fs::{File, OpenOptions};
use std::os::unix::io::AsRawFd;
use std::path::Path;
use std::time::{Duration, Instant};
use vo_common::device;

const FBIOGET_VSCREENINFO: u64 = 0x4600;
const FBIOPUT_VSCREENINFO: u64 = 0x4601;
const FBIOGET_FSCREENINFO: u64 = 0x4602;
const FBIO_WAITFORVSYNC: u64 = 0x4004_4620;
/// Rockchip's kernel gives up waiting for a refresh after 100 ms and still answers that one came. The panels refresh
/// about every 17 ms.
const NO_REFRESH: Duration = Duration::from_millis(90);
/// `fb_var_screeninfo.activate`, as u32s in, and the flag that sets the mode now even when it is unchanged.
const ACTIVATE: usize = 21;
const FB_ACTIVATE_FORCE: u32 = 128;

/// The upright screen sizes the VO screen draws on, each with a [`Scale::for_panel`].
const UPRIGHT: [(usize, usize); 2] = [(800, 480), (480, 272)];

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

    /// Whether the VO screen can draw on this framebuffer: a screen of an [`UPRIGHT`] size either way round in 16, 24,
    /// or 32 bits. Ok with how the logical screen sits on it.
    pub fn supported(&self) -> Result<Scale, String> {
        let (w, h) = self.upright();
        let Some(scale) = UPRIGHT.contains(&(w, h)).then(|| Scale::for_panel(w as i32, h as i32)).flatten() else {
            return Err(format!("the screen is {}x{}, not 800x480 or 480x272", self.width, self.height));
        };
        if !matches!(self.pixel_bytes, 2..=4)
            || self.channels.iter().any(|(o, l)| *l == 0 || *l > 8 || o + l > self.pixel_bytes as u32 * 8)
        {
            return Err(format!("unsupported pixel format: {} bytes, RGB {:?}", self.pixel_bytes, self.channels));
        }
        if self.stride < self.width * self.pixel_bytes {
            return Err(format!("row stride {} is shorter than a row", self.stride));
        }
        Ok(scale)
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
    /// How the logical screen sits on it, for the renderer and the touchscreen.
    pub scale: Scale,
    map: *mut u8,
    len: usize,
    file: File,
    path: std::path::PathBuf,
    /// The display says when it refreshes, as far as is known.
    refreshes: bool,
}

impl Framebuffer {
    /// Opens and maps the framebuffer; Err with why when the VO screen can't draw on it.
    pub fn open(path: &Path) -> Result<Framebuffer, String> {
        let file =
            OpenOptions::new().read(true).write(true).open(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let geometry = geometry(&file, path)?;
        let scale = geometry.supported()?;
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
        Ok(Framebuffer { geometry, scale, map: map as *mut u8, len, file, path: path.to_path_buf(), refreshes: true })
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
        blit(&g, self.memory(), region, bgra);
    }

    fn wait_refresh(&mut self) -> bool {
        if self.refreshes {
            let asked = Instant::now();
            let waited = device::ioctl(&self.file, &self.path, FBIO_WAITFORVSYNC, &mut [0u8; 4]);
            self.refreshes = waited.is_ok() && asked.elapsed() < NO_REFRESH;
        }
        self.refreshes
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

/// Four pixels' red, green, and blue. The canvas's fourth byte is 255 and the framebuffer's is left 0, as QIDI's app
/// writes it.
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
    let (uw, uh) = g.upright();
    if !IRect::new(0, 0, uw as i32, uh as i32).contains_rect(&region) || bgra.len() < region.area() as usize * 4 {
        debug_assert!(false, "{region:?} is not inside the {uw}x{uh} screen");
        return;
    }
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
    // Turned: each upright column becomes a framebuffer row, read bottom to top. On the printers whole squares of four
    // by four pixels go first, and the columns and rows left over a pixel at a time.
    #[cfg(target_arch = "aarch64")]
    let (across, down) = if bgrx { squares::copy(g, memory, region, bgra) } else { (0, 0) };
    #[cfg(not(target_arch = "aarch64"))]
    let (across, down) = (0, 0);
    for y in 0..rh {
        for x in if y < down { across } else { 0 }..rw {
            let s = &bgra[(y * rw + x) * 4..][..4];
            let (fx, fy) = g.to_fb(region.x as usize + x, region.y as usize + y);
            g.pack(s[2], s[1], s[0], &mut memory[g.start + fy * g.stride + fx * pb..][..pb]);
        }
    }
}

/// The turned copy for 32-bit BGRX, the Plus 5's and Smart 5's, by squares of four by four pixels turned in NEON
/// registers. The framebuffer isn't cached, so each of its rows gets up to four squares' pixels in one run.
#[cfg(target_arch = "aarch64")]
mod squares {
    use super::{Geometry, IRect, MASK};
    use std::arch::aarch64::*;

    /// Copies the region's whole squares; the columns and rows copied.
    pub fn copy(g: &Geometry, memory: &mut [u8], region: IRect, src: &[u8]) -> (usize, usize) {
        let (row, down) = (region.w as usize * 4, region.h as usize / 4 * 4);
        let mut y = 0;
        while y < down {
            let (src, at) = (&src[y * row..], IRect { y: region.y + y as i32, ..region });
            // A copy of its own for each count of squares keeps them all in registers.
            y += match (down - y) / 4 {
                1 => strip::<1>(g, memory, at, src),
                2 => strip::<2>(g, memory, at, src),
                3 => strip::<3>(g, memory, at, src),
                _ => strip::<4>(g, memory, at, src),
            };
        }
        (region.w as usize / 4 * 4, down)
    }

    /// Copies `N` squares' rows from the region's top, across its whole squares; the rows copied.
    #[inline(always)]
    fn strip<const N: usize>(g: &Geometry, memory: &mut [u8], region: IRect, src: &[u8]) -> usize {
        let row = region.w as usize * 4;
        let rows: [[&[u8]; 4]; N] = std::array::from_fn(|n| std::array::from_fn(|k| &src[(n * 4 + k) * row..][..row]));
        for x in (0..region.w as usize / 4 * 4).step_by(4) {
            let turned: [_; N] = std::array::from_fn(|n| turn(rows[n].map(|row| &row[x * 4..])));
            for column in 0..4 {
                let (fx, fy) = g.to_fb(region.x as usize + x + column, region.y as usize);
                let run = &mut memory[g.start + fy * g.stride + fx * 4..][..N * 16];
                for (to, square) in run.chunks_exact_mut(16).zip(&turned) {
                    let to: &mut [u8; 16] = to.try_into().expect("16 bytes");
                    // SAFETY: stores 16 bytes in an array of 16.
                    unsafe { vst1q_u8(to.as_mut_ptr(), square[column]) };
                }
            }
        }
        N * 4
    }

    /// The first four pixels of four rows, less each one's fourth byte, as their four columns.
    #[inline(always)]
    fn turn(rows: [&[u8]; 4]) -> [uint8x16_t; 4] {
        let rows: [&[u8; 16]; 4] = rows.map(|row| row.first_chunk().expect("16 bytes"));
        // SAFETY: every aarch64 target has NEON, and each load is of 16 bytes from an array of 16.
        unsafe {
            let mask = vreinterpretq_u32_p128(MASK);
            let [a, b, c, d] = rows.map(|row| vandq_u32(vreinterpretq_u32_u8(vld1q_u8(row.as_ptr())), mask));
            let (ab02, ab13) = (vreinterpretq_u64_u32(vtrn1q_u32(a, b)), vreinterpretq_u64_u32(vtrn2q_u32(a, b)));
            let (cd02, cd13) = (vreinterpretq_u64_u32(vtrn1q_u32(c, d)), vreinterpretq_u64_u32(vtrn2q_u32(c, d)));
            [vtrn1q_u64(ab02, cd02), vtrn1q_u64(ab13, cd13), vtrn2q_u64(ab02, cd02), vtrn2q_u64(ab13, cd13)]
                .map(|column| vreinterpretq_u8_u64(column))
        }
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
    fn the_screens_drawn_on_are_unscaled() {
        assert_eq!(parse(&var(800, 480), &fix(3200)).unwrap().supported(), Ok(Scale::of_800x480()));
        assert_eq!(parse(&var(480, 800), &fix(1920)).unwrap().supported(), Ok(Scale::of_800x480()));
    }

    #[test]
    fn a_480x272_screen_is_drawn_at_9_16() {
        let q2 = parse(&var(480, 272), &fix(1920)).unwrap();
        assert_eq!(q2.supported(), Ok(Scale::of_480x272()));
    }

    #[test]
    fn another_size_is_refused() {
        let other = parse(&var(1024, 600), &fix(4096)).unwrap();
        assert_eq!(other.supported(), Err("the screen is 1024x600, not 800x480 or 480x272".to_string()));
    }

    /// A region not inside the upright screen writes nothing, rather than past the mapping.
    #[test]
    #[cfg_attr(debug_assertions, should_panic)]
    fn regions_off_the_screen_are_refused() {
        for (w, h, stride) in [(800, 480, 3200), (480, 800, 1920)] {
            let g = parse(&var(w, h), &fix(stride)).unwrap();
            for region in [IRect::new(790, 470, 20, 20), IRect::new(-1, 0, 4, 4), IRect::new(0, 479, 800, 2)] {
                let bgra = vec![255u8; (region.w * region.h * 4) as usize];
                let mut memory = vec![0u8; stride as usize * h as usize];
                blit(&g, &mut memory, region, &bgra);
                assert!(memory.iter().all(|b| *b == 0), "{region:?}");
            }
        }
    }

    #[test]
    fn the_turned_copy_by_squares_matches_a_pixel_at_a_time() {
        let g = parse(&var(480, 800), &fix(1920)).unwrap();
        // Widths and heights that leave none to three columns and rows over from the copy's squares, in runs of one to
        // four squares.
        for (w, h) in (40..44).flat_map(|w| [1, 3, 4, 9, 12, 16, 17, 23, 38].map(|h| (w, h))) {
            let region = IRect::new(37, 11, w as i32, h as i32);
            let bgra: Vec<u8> = (0..w * h * 4).map(|i| (i * 7 % 251) as u8).collect();
            let mut tiled = vec![0u8; 1920 * 800];
            blit(&g, &mut tiled, region, &bgra);
            let mut reference = vec![0u8; 1920 * 800];
            for y in 0..h {
                for x in 0..w {
                    let s = &bgra[(y * w + x) * 4..][..4];
                    let (fx, fy) = g.to_fb(37 + x, 11 + y);
                    g.pack(s[2], s[1], s[0], &mut reference[fy * 1920 + fx * 4..][..4]);
                }
            }
            assert!(tiled == reference, "{w}x{h}");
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
