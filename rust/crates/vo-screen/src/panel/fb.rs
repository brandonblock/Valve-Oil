//! The framebuffer, mapped into memory. The Max 4's is 800x480 landscape; the Plus 5's and Smart 5's are 480x800
//! with the panel mounted turned, so the upright screen is turned as it's copied in: upright (x, y) shows at
//! framebuffer (y, height - 1 - x), as QIDI's app draws it (`installer/runtime/update_screen.py`).

use crate::gfx::geom::IRect;
use crate::ui::frame::Panel;
use std::fs::{File, OpenOptions};
use std::os::unix::io::AsRawFd;
use std::path::Path;
use vo_common::device;

const FBIOGET_VSCREENINFO: u64 = 0x4600;
const FBIOGET_FSCREENINFO: u64 = 0x4602;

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
    _file: File,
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
        Ok(Framebuffer { geometry, map: map as *mut u8, len, _file: file })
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
    fn write(&mut self, region: IRect, rgba: &[u8]) {
        let g = self.geometry;
        blit(&g, self.memory(), region, rgba);
    }
}

/// Copies an upright region (premultiplied opaque RGBA) into framebuffer memory, turning it when the panel is turned.
pub fn blit(g: &Geometry, memory: &mut [u8], region: IRect, rgba: &[u8]) {
    let (rw, rh) = (region.w as usize, region.h as usize);
    let pb = g.pixel_bytes;
    if !g.turned() {
        for y in 0..rh {
            let row = g.start + (region.y as usize + y) * g.stride + region.x as usize * pb;
            let src = &rgba[y * rw * 4..(y + 1) * rw * 4];
            let dst = &mut memory[row..row + rw * pb];
            if pb == 4 && g.channels == [(16, 8), (8, 8), (0, 8)] {
                // RGBA to BGRX a pixel at a time, as u32s when the row is aligned for them.
                match (bytemuck::try_cast_slice_mut::<u8, u32>(dst), bytemuck::try_cast_slice::<u8, u32>(src)) {
                    (Ok(d), Ok(s)) => {
                        for (d, s) in d.iter_mut().zip(s) {
                            let v = u32::from_le(*s);
                            *d = ((v & 0xff) << 16 | (v & 0xff00) | (v >> 16) & 0xff).to_le();
                        }
                    }
                    _ => {
                        for (d, s) in dst.chunks_exact_mut(4).zip(src.chunks_exact(4)) {
                            d.copy_from_slice(&[s[2], s[1], s[0], 0]);
                        }
                    }
                }
            } else {
                for (d, s) in dst.chunks_exact_mut(pb).zip(src.chunks_exact(4)) {
                    g.pack(s[0], s[1], s[2], d);
                }
            }
        }
        return;
    }
    // Turned: each upright column becomes a framebuffer row, read bottom to top.
    if pb == 4 && g.channels == [(16, 8), (8, 8), (0, 8)] {
        if let Ok(src) = bytemuck::try_cast_slice::<u8, u32>(rgba) {
            blit_turned_bgrx(g, memory, region, src);
            return;
        }
    }
    let mut line = vec![0u8; rh * pb];
    for x in 0..rw {
        let ux = region.x as usize + x;
        for y in 0..rh {
            let s = &rgba[(y * rw + x) * 4..][..4];
            g.pack(s[0], s[1], s[2], &mut line[y * pb..(y + 1) * pb]);
        }
        let (fx, fy) = g.to_fb(ux, region.y as usize);
        let at = g.start + fy * g.stride + fx * pb;
        memory[at..at + rh * pb].copy_from_slice(&line);
    }
}

/// The turned copy for 32-bit BGRX, the Plus 5's and Smart 5's: columns a tile at a time, so each upright row's
/// pixels are read together rather than one cache line per pixel, and each framebuffer row is written in one run.
fn blit_turned_bgrx(g: &Geometry, memory: &mut [u8], region: IRect, src: &[u32]) {
    const TILE: usize = 16;
    let (rw, rh) = (region.w as usize, region.h as usize);
    let mut lines = vec![0u32; TILE * rh];
    let mut x0 = 0;
    while x0 < rw {
        let n = TILE.min(rw - x0);
        for y in 0..rh {
            let row = &src[y * rw + x0..y * rw + x0 + n];
            for (k, v) in row.iter().enumerate() {
                let v = u32::from_le(*v);
                lines[k * rh + y] = ((v & 0xff) << 16 | (v & 0xff00) | (v >> 16) & 0xff).to_le();
            }
        }
        for k in 0..n {
            let (fx, fy) = g.to_fb(region.x as usize + x0 + k, region.y as usize);
            let at = g.start + fy * g.stride + fx * 4;
            memory[at..at + rh * 4].copy_from_slice(bytemuck::cast_slice(&lines[k * rh..(k + 1) * rh]));
        }
        x0 += n;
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
        let region = IRect::new(37, 11, 41, 23);
        let rgba: Vec<u8> = (0..41 * 23 * 4).map(|i| (i * 7 % 251) as u8).collect();
        let mut tiled = vec![0u8; 1920 * 800];
        blit(&g, &mut tiled, region, &rgba);
        let mut reference = vec![0u8; 1920 * 800];
        for y in 0..23 {
            for x in 0..41 {
                let s = &rgba[(y * 41 + x) * 4..][..4];
                let (fx, fy) = g.to_fb(37 + x, 11 + y);
                g.pack(s[0], s[1], s[2], &mut reference[fy * 1920 + fx * 4..][..4]);
            }
        }
        assert!(tiled == reference);
    }

    #[test]
    fn turned_panels_show_upright_pixels_where_qidis_app_does() {
        let g = parse(&var(480, 800), &fix(1920)).unwrap();
        // Upright top-left shows at the framebuffer's bottom-left; upright top-right at its top-left.
        assert_eq!(g.to_fb(0, 0), (0, 799));
        assert_eq!(g.to_fb(799, 0), (0, 0));
        assert_eq!(g.to_fb(799, 479), (479, 0));
        let mut memory = vec![0u8; 1920 * 800];
        // A 2x1 region at upright (10, 20): red then green.
        blit(&g, &mut memory, IRect::new(10, 20, 2, 1), &[255, 0, 0, 255, 0, 255, 0, 255]);
        let px = |x: usize, y: usize| &memory[y * 1920 + x * 4..][..4];
        assert_eq!(px(20, 789), &[0, 0, 255, 0], "red at bit 16: B G R X bytes");
        assert_eq!(px(20, 788), &[0, 255, 0, 0]);
    }

    #[test]
    fn landscape_blit_and_16_bit_packing() {
        let g = parse(&var(800, 480), &fix(3200)).unwrap();
        let mut memory = vec![0u8; 3200 * 480];
        blit(&g, &mut memory, IRect::new(1, 2, 1, 1), &[1, 2, 3, 255]);
        assert_eq!(&memory[2 * 3200 + 4..][..4], &[3, 2, 1, 0]);
        let rgb565 = Geometry { pixel_bytes: 2, channels: [(11, 5), (5, 6), (0, 5)], ..g };
        let mut out = [0u8; 2];
        rgb565.pack(255, 255, 255, &mut out);
        assert_eq!(out, [0xff, 0xff]);
    }
}
