//! The framebuffer QIDI's app draws the touchscreen into, read through a read-only shared mapping, and the JPEG the
//! Printer screen card shows of it.

use std::fs::File;
use std::path::{Path, PathBuf};

use turbojpeg::{Compressor, Image, PixelFormat, Subsamp};
use vo_common::device;

/// A screen mounted on its side has a portrait framebuffer that QIDI's app draws its landscape UI into, as on the
/// Plus 5 and Smart 5 (480x800). The card turns such frames this many degrees clockwise so the UI is upright.
const PORTRAIT_UI_ROTATION: u32 = 90;
const JPEG_QUALITY: i32 = 80;
/// The JPEG's blocks at 4:2:0: changed rectangles start and end on them, so a rectangle's blocks are the ones a whole
/// screen's JPEG would have there.
const BLOCK: usize = 16;
/// Changed rows this close together go in one rectangle.
const BAND_GAP: usize = 32;
/// Most rectangles one frame is sent as.
pub const MAX_RECTS: usize = 4;
/// The first byte of a frame of changed rectangles; a whole screen's frame is a JPEG, which starts with 0xFF.
pub const RECTS_FRAME: u8 = 1;
const FBIOGET_VSCREENINFO: u64 = 0x4600;
/// struct fb_var_screeninfo: 40 32-bit fields.
const VAR_INFO_SIZE: usize = 160;

/// Why the screen can't be shown, as the card reports it.
#[derive(Debug)]
pub struct Unavailable(pub String);

/// The screen's size and how the card's image is turned from it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Geometry {
    pub width: usize,
    pub height: usize,
    pub rotation: u32,
    pub display_width: usize,
    pub display_height: usize,
}

impl Geometry {
    pub fn new(width: usize, height: usize) -> Geometry {
        let rotation = if height > width { PORTRAIT_UI_ROTATION } else { 0 };
        let turned = rotation == 90 || rotation == 270;
        Geometry {
            width,
            height,
            rotation,
            display_width: if turned { height } else { width },
            display_height: if turned { width } else { height },
        }
    }

    /// The framebuffer pixel under a point on the upright image the card shows.
    pub fn framebuffer_point(self, x: i64, y: i64) -> (i64, i64) {
        let (width, height) = (self.width as i64, self.height as i64);
        match self.rotation {
            90 => (y, (height - 1).saturating_sub(x)),
            180 => ((width - 1).saturating_sub(x), (height - 1).saturating_sub(y)),
            270 => ((width - 1).saturating_sub(y), x),
            _ => (x, y),
        }
    }
}

/// How a captured frame's pixels lie: the screen, the bytes from row to row, and the pixel format.
#[derive(Clone, Copy)]
pub struct Layout {
    pub geometry: Geometry,
    pub stride: usize,
    pub format: PixelFormat,
}

pub struct Framebuffer {
    path: PathBuf,
    file: File,
    pub geometry: Geometry,
    format: PixelFormat,
    stride: usize,
    map: *const u8,
    map_len: usize,
}

// SAFETY: the mapping is read-only and lives as long as the value; reading it from several threads is as safe as
// reading it from one.
unsafe impl Send for Framebuffer {}
// SAFETY: as above; no method writes through the mapping.
unsafe impl Sync for Framebuffer {}

impl Framebuffer {
    pub fn open(path: &Path) -> Result<Framebuffer, Unavailable> {
        let file = File::open(path)
            .map_err(|error| Unavailable(format!("cannot open {}: {}", path.display(), device::strerror(&error))))?;
        let info = var_info(&file, path)?;
        let (width, height, virtual_height, bpp) = (info[0], info[1], info[3], info[6]);
        let offsets = (info[8], info[11], info[14]);
        let format = match (bpp, offsets) {
            (32, (16, 8, 0)) => PixelFormat::BGRX,
            (32, (0, 8, 16)) => PixelFormat::RGBX,
            _ => {
                return Err(Unavailable(format!(
                    "unsupported pixel format: {bpp} bpp, RGB offsets ({}, {}, {})",
                    offsets.0, offsets.1, offsets.2
                )));
            }
        };
        let row_bytes = width as usize * 4;
        let name = path
            .file_name()
            .map(|name| name.to_string_lossy().into_owned())
            .unwrap_or_default();
        let stride = std::fs::read_to_string(vo_common::paths::host(&format!("/sys/class/graphics/{name}/stride")))
            .ok()
            .and_then(|text| text.trim().parse::<usize>().ok())
            .unwrap_or(row_bytes);
        let map_len = stride * virtual_height as usize;
        let map = if map_len == 0 {
            std::ptr::null()
        } else {
            use std::os::fd::AsRawFd;
            // SAFETY: a new read-only shared mapping of the open framebuffer, unmapped in drop.
            let map = unsafe {
                libc::mmap(
                    std::ptr::null_mut(),
                    map_len,
                    libc::PROT_READ,
                    libc::MAP_SHARED,
                    file.as_raw_fd(),
                    0,
                )
            };
            if map == libc::MAP_FAILED {
                let error = std::io::Error::last_os_error();
                return Err(Unavailable(format!(
                    "cannot map {}: {}",
                    path.display(),
                    device::strerror(&error)
                )));
            }
            map as *const u8
        };
        Ok(Framebuffer {
            path: path.to_path_buf(),
            file,
            geometry: Geometry::new(width as usize, height as usize),
            format,
            stride,
            map,
            map_len,
        })
    }

    fn mapped(&self) -> &[u8] {
        if self.map.is_null() {
            return &[];
        }
        // SAFETY: map is a live mapping of map_len bytes. QIDI's app writes the pixels as they are read, which
        // changes only the bytes read, as for any shared memory.
        unsafe { std::slice::from_raw_parts(self.map, self.map_len) }
    }

    pub fn layout(&self) -> Layout {
        Layout {
            geometry: self.geometry,
            stride: self.stride,
            format: self.format,
        }
    }

    /// The size of a captured frame: every row with its padding.
    pub fn frame_len(&self) -> usize {
        self.stride * self.geometry.height
    }

    /// Bring `frame`, the last capture, up to the visible page. Returns where the page starts in the mapping, and where
    /// the two differed ([`damage`]), or None when `frame` was empty and is now the whole page.
    pub fn capture(
        &self,
        frame: &mut Vec<u8>,
        phase: usize,
        step: usize,
    ) -> Result<(usize, Option<Vec<Rect>>), Unavailable> {
        let info = var_info(&self.file, &self.path)?;
        let start = info[5] as usize * self.stride + info[4] as usize * 4;
        let page = self
            .mapped()
            .get(start..start + self.frame_len())
            .ok_or_else(|| Unavailable(format!("the visible page at {start} is outside the framebuffer")))?;
        if frame.is_empty() {
            frame.resize(page.len(), 0);
            read_screen(frame, page);
            return Ok((start, None));
        }
        Ok((
            start,
            Some(damage(self.geometry, self.stride, frame, page, phase, step)),
        ))
    }

    /// Whether any `step`-th row from `phase`, of the page at `start`, differs from `frame`. `row` is room for a row.
    pub fn differs(&self, start: usize, frame: &[u8], phase: usize, step: usize, row: &mut Vec<u8>) -> bool {
        let row_bytes = self.geometry.width * 4;
        row.resize(row_bytes, 0);
        let mapped = self.mapped();
        (phase..self.geometry.height).step_by(step).any(|y| {
            let offset = y * self.stride;
            match (
                mapped.get(start + offset..start + offset + row_bytes),
                frame.get(offset..offset + row_bytes),
            ) {
                (Some(screen), Some(captured)) => {
                    read_screen(row, screen);
                    !same(row, captured)
                }
                (screen, captured) => screen.is_some() != captured.is_some(),
            }
        })
    }
}

/// Copy framebuffer memory, which the CPU doesn't cache, into `into`, of the same length. Each load waits for the
/// memory, so the time goes by their number: on the Max 4 a screen takes 12 ms in pairs of 16-byte registers, 25 ms by
/// musl's memcpy, and 49 ms in fours.
fn read_screen(into: &mut [u8], from: &[u8]) {
    assert_eq!(into.len(), from.len());
    #[cfg(target_arch = "aarch64")]
    let done = {
        let done = from.len() / 64 * 64;
        if done > 0 {
            // SAFETY: reads `done` bytes of `from` and writes as many to `into`, both at least that long, 64 at a time.
            unsafe {
                std::arch::asm!(
                    "2:",
                    "ldp q0, q1, [{from}]",
                    "ldp q2, q3, [{from}, #32]",
                    "add {from}, {from}, #64",
                    "stp q0, q1, [{into}]",
                    "stp q2, q3, [{into}, #32]",
                    "add {into}, {into}, #64",
                    "subs {left}, {left}, #64",
                    "b.ne 2b",
                    from = inout(reg) from.as_ptr() => _,
                    into = inout(reg) into.as_mut_ptr() => _,
                    left = inout(reg) done => _,
                    out("v0") _, out("v1") _, out("v2") _, out("v3") _,
                    options(nostack),
                );
            }
        }
        done
    };
    #[cfg(not(target_arch = "aarch64"))]
    let done = 0;
    into[done..].copy_from_slice(&from[done..]);
}

/// A rectangle of the framebuffer, in pixels.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rect {
    pub x: usize,
    pub y: usize,
    pub width: usize,
    pub height: usize,
}

impl Rect {
    pub fn area(self) -> usize {
        self.width * self.height
    }

    fn bottom(self) -> usize {
        self.y + self.height
    }

    fn union(self, other: Rect) -> Rect {
        let (x, y) = (self.x.min(other.x), self.y.min(other.y));
        let right = (self.x + self.width).max(other.x + other.width);
        Rect {
            x,
            y,
            width: right - x,
            height: self.bottom().max(other.bottom()) - y,
        }
    }

    /// Where this rectangle of the framebuffer is on the upright image the card shows, and its size there.
    pub fn upright(self, geometry: Geometry) -> Rect {
        match geometry.rotation {
            90 => Rect {
                x: geometry.height - self.bottom(),
                y: self.x,
                width: self.height,
                height: self.width,
            },
            _ => self,
        }
    }
}

/// Where `frame` and `page`, the framebuffer, differ, as at most [`MAX_RECTS`] rectangles on [`BLOCK`] boundaries, top
/// to bottom; none when they are the same. Rows that changed close together share a rectangle, as wide as their changes.
/// The rows that differ are copied into `frame`.
///
/// Reading the framebuffer is nearly all this costs, so it reads every `step`-th row from `phase`, and around each that
/// changed the rows up and down to the first `step` in a row that didn't. A change that covers `step` rows is always
/// found. A thinner one apart from any other is found when `phase` comes to it, as when nothing else changes.
fn damage(geometry: Geometry, stride: usize, frame: &mut [u8], page: &[u8], phase: usize, step: usize) -> Vec<Rect> {
    let row_bytes = geometry.width * 4;
    let height = geometry
        .height
        .min((page.len().min(frame.len()) + stride - row_bytes) / stride);
    let mut row = vec![0u8; row_bytes];
    // The first and last byte that changed in each row.
    let mut changes: Vec<Option<(usize, usize)>> = vec![None; height];
    let mut take = |y: usize| {
        let range = y * stride..y * stride + row_bytes;
        read_screen(&mut row, &page[range.clone()]);
        let old = &mut frame[range];
        let Some(first) = first_difference(old, &row) else {
            return false;
        };
        let last = last_difference(old, &row).unwrap_or(first);
        old[first..=last].copy_from_slice(&row[first..=last]);
        changes[y] = Some((first, last));
        true
    };
    // The rows before this one have been read as far as they need to be.
    let mut next = 0;
    for y in (phase..height).step_by(step) {
        if y < next || !take(y) {
            continue;
        }
        let mut unchanged = 0;
        for above in (next..y).rev() {
            unchanged = if take(above) { 0 } else { unchanged + 1 };
            if unchanged == step {
                break;
            }
        }
        unchanged = 0;
        next = y + 1;
        while next < height && unchanged < step {
            unchanged = if take(next) { 0 } else { unchanged + 1 };
            next += 1;
        }
    }
    let mut bands: Vec<Rect> = Vec::new();
    for (y, change) in changes.iter().enumerate() {
        let Some((first, last)) = *change else {
            continue;
        };
        let row = Rect {
            x: first / 4,
            y,
            width: last / 4 - first / 4 + 1,
            height: 1,
        };
        match bands.last_mut() {
            Some(band) if y - (band.bottom() - 1) <= BAND_GAP => *band = band.union(row),
            _ => bands.push(row),
        }
    }
    let mut aligned: Vec<Rect> = Vec::new();
    for band in bands {
        let (x, y) = (band.x / BLOCK * BLOCK, band.y / BLOCK * BLOCK);
        let right = (band.x + band.width).div_ceil(BLOCK) * BLOCK;
        let bottom = band.bottom().div_ceil(BLOCK) * BLOCK;
        let band = Rect {
            x,
            y,
            width: right.min(geometry.width) - x,
            height: bottom.min(geometry.height) - y,
        };
        match aligned.last_mut() {
            // Bands that meet once on block boundaries are one.
            Some(last) if band.y <= last.bottom() => *last = last.union(band),
            _ => aligned.push(band),
        }
    }
    while aligned.len() > MAX_RECTS {
        // Join the two bands with the least between them.
        let closest = (1..aligned.len())
            .min_by_key(|&index| aligned[index].y - aligned[index - 1].bottom())
            .unwrap();
        let joined = aligned[closest - 1].union(aligned[closest]);
        aligned[closest - 1] = joined;
        aligned.remove(closest);
    }
    aligned
}

/// The first byte where two runs of the same length differ, compared 64 bytes at a time.
fn first_difference(a: &[u8], b: &[u8]) -> Option<usize> {
    let chunk = a
        .chunks(64)
        .zip(b.chunks(64))
        .position(|(left, right)| !same(left, right))?;
    let at = chunk * 64;
    a[at..]
        .iter()
        .zip(&b[at..])
        .position(|(x, y)| x != y)
        .map(|offset| at + offset)
}

/// The last byte where two runs of the same length differ.
fn last_difference(a: &[u8], b: &[u8]) -> Option<usize> {
    let chunks = a.len().div_ceil(64);
    let chunk = (0..chunks).rev().find(|&chunk| {
        let range = chunk * 64..((chunk + 1) * 64).min(a.len());
        !same(&a[range.clone()], &b[range])
    })?;
    let range = chunk * 64..((chunk + 1) * 64).min(a.len());
    a[range.clone()]
        .iter()
        .zip(&b[range.clone()])
        .rposition(|(x, y)| x != y)
        .map(|offset| range.start + offset)
}

/// Whether two byte runs are the same, compared 64 bytes at a time. `==` on slices calls the C library's memcmp,
/// which musl's compares a byte at a time.
fn same(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let (left, right) = (a.chunks_exact(64), b.chunks_exact(64));
    let (left_rest, right_rest) = (left.remainder(), right.remainder());
    for (x, y) in left.zip(right) {
        let mut differ = 0u128;
        for at in (0..64).step_by(16) {
            let word = |bytes: &[u8]| u128::from_ne_bytes(bytes[at..at + 16].try_into().unwrap());
            differ |= word(x) ^ word(y);
        }
        if differ != 0 {
            return false;
        }
    }
    left_rest.iter().zip(right_rest).all(|(x, y)| x == y)
}

impl Drop for Framebuffer {
    fn drop(&mut self) {
        if !self.map.is_null() {
            // SAFETY: the mapping made in open, unmapped once.
            unsafe { libc::munmap(self.map as *mut libc::c_void, self.map_len) };
        }
    }
}

fn var_info(file: &File, path: &Path) -> Result<[u32; 17], Unavailable> {
    let mut buffer = [0u8; VAR_INFO_SIZE];
    device::ioctl(file, path, FBIOGET_VSCREENINFO, &mut buffer).map_err(|error| {
        Unavailable(format!(
            "cannot read framebuffer geometry: {}",
            device::strerror(&error)
        ))
    })?;
    let mut info = [0u32; 17];
    for (index, field) in info.iter_mut().enumerate() {
        *field = u32::from_ne_bytes(buffer[index * 4..index * 4 + 4].try_into().unwrap());
    }
    Ok(info)
}

/// Encodes captured frames, upright, with one compressor and one buffer for turned frames.
pub struct Encoder {
    compressor: Compressor,
    turned: Vec<u32>,
    /// Room for the largest JPEG of the screen, so libjpeg-turbo never allocates one for each frame.
    out: Vec<u8>,
}

impl Encoder {
    pub fn new() -> Result<Encoder, Unavailable> {
        let mut compressor = Compressor::new().map_err(|error| Unavailable(format!("JPEG encoder: {error}")))?;
        // As Pillow saves a JPEG at this quality: baseline, 4:2:0.
        compressor
            .set_quality(JPEG_QUALITY)
            .and_then(|()| compressor.set_subsamp(Subsamp::Sub2x2))
            .map_err(|error| Unavailable(format!("JPEG encoder: {error}")))?;
        Ok(Encoder {
            compressor,
            turned: Vec::new(),
            out: Vec::new(),
        })
    }

    /// The frame as a JPEG in a binary WebSocket message, made once and sent as it is to every viewer.
    pub fn encode(&mut self, layout: Layout, frame: &[u8]) -> Result<Vec<u8>, Unavailable> {
        let geometry = layout.geometry;
        let whole = Rect {
            x: 0,
            y: 0,
            width: geometry.width,
            height: geometry.height,
        };
        let length = self.jpeg(layout, frame, whole)?;
        let mut message = Vec::with_capacity(length + 10);
        vo_http::websocket::frame_into(&mut message, vo_http::websocket::OP_BINARY, &self.out[..length]);
        Ok(message)
    }

    /// The changed rectangles of the frame in one binary WebSocket message, for a viewer that has the frame before:
    /// [`RECTS_FRAME`], their count, then for each its place on the upright image (x and y, 16 bits each) and the
    /// length of its JPEG (32 bits), all big-endian, and the JPEG.
    pub fn encode_rects(&mut self, layout: Layout, frame: &[u8], rects: &[Rect]) -> Result<Vec<u8>, Unavailable> {
        let payload = self.rects_payload(layout, frame, rects)?;
        let mut message = Vec::with_capacity(payload.len() + 10);
        vo_http::websocket::frame_into(&mut message, vo_http::websocket::OP_BINARY, &payload);
        Ok(message)
    }

    fn rects_payload(&mut self, layout: Layout, frame: &[u8], rects: &[Rect]) -> Result<Vec<u8>, Unavailable> {
        let mut payload = vec![RECTS_FRAME, rects.len() as u8];
        for rect in rects {
            let length = self.jpeg(layout, frame, *rect)?;
            let upright = rect.upright(layout.geometry);
            payload.extend_from_slice(&(upright.x as u16).to_be_bytes());
            payload.extend_from_slice(&(upright.y as u16).to_be_bytes());
            payload.extend_from_slice(&(length as u32).to_be_bytes());
            payload.extend_from_slice(&self.out[..length]);
        }
        Ok(payload)
    }

    /// `rect` of the frame as an upright JPEG in `self.out`; its length.
    fn jpeg(&mut self, layout: Layout, frame: &[u8], rect: Rect) -> Result<usize, Unavailable> {
        let Layout {
            geometry,
            stride,
            format,
        } = layout;
        let corner = &frame[rect.y * stride + rect.x * 4..];
        let image = if geometry.rotation == 90 {
            turn_clockwise(corner, stride, rect.width, rect.height, &mut self.turned);
            Image {
                pixels: bytes(&self.turned),
                width: rect.height,
                pitch: rect.height * 4,
                height: rect.width,
                format,
            }
        } else {
            Image {
                pixels: corner,
                width: rect.width,
                pitch: stride,
                height: rect.height,
                format,
            }
        };
        let error = |error: turbojpeg::Error| Unavailable(format!("JPEG encoder: {error}"));
        let room = self.compressor.buf_len(image.width, image.height).map_err(error)?;
        if self.out.len() < room {
            // Zeroed by the allocator, so only the pages a JPEG fills are ever touched.
            self.out = vec![0; room];
        }
        self.compressor.compress_to_slice(image, &mut self.out).map_err(error)
    }
}

/// Turn a frame of 4-byte pixels a quarter turn clockwise into `out`, whose rows are `height` pixels long. The
/// framebuffer's pixel (x, y) lands at (height - 1 - y, x). Tiles keep the scattered writes in the cache.
fn turn_clockwise(frame: &[u8], stride: usize, width: usize, height: usize, out: &mut Vec<u32>) {
    const TILE: usize = 16;
    // Every element is written below; resizing only sets the length.
    out.resize(width * height, 0);
    for tile_y in (0..height).step_by(TILE) {
        for tile_x in (0..width).step_by(TILE) {
            let x_end = (tile_x + TILE).min(width);
            for y in tile_y..(tile_y + TILE).min(height) {
                let column = height - 1 - y;
                let pixels = frame[y * stride + tile_x * 4..y * stride + x_end * 4].chunks_exact(4);
                for (x, pixel) in (tile_x..x_end).zip(pixels) {
                    out[x * height + column] = u32::from_ne_bytes(pixel.try_into().unwrap());
                }
            }
        }
    }
}

/// Pixels as the bytes they are in memory.
fn bytes(pixels: &[u32]) -> &[u8] {
    // SAFETY: any u32's bytes are valid u8s, u8 needs no alignment, and the length covers the same memory.
    unsafe { std::slice::from_raw_parts(pixels.as_ptr().cast::<u8>(), std::mem::size_of_val(pixels)) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_portrait_screen_is_shown_turned_and_taps_land_under_the_point() {
        let geometry = Geometry::new(480, 800);
        assert_eq!(
            (geometry.rotation, geometry.display_width, geometry.display_height),
            (90, 800, 480)
        );
        assert_eq!(geometry.framebuffer_point(700, 100), (100, 99));
        assert_eq!(geometry.framebuffer_point(0, 0), (0, 799));
        let landscape = Geometry::new(800, 480);
        assert_eq!((landscape.rotation, landscape.display_width), (0, 800));
        assert_eq!(landscape.framebuffer_point(12, 34), (12, 34));
    }

    #[test]
    fn runs_compare_equal_only_when_every_byte_is() {
        let a: Vec<u8> = (0..200u32).map(|value| value as u8).collect();
        assert!(same(&a, &a.clone()));
        for at in [0, 63, 64, 130, 199] {
            let mut b = a.clone();
            b[at] ^= 1;
            assert!(!same(&a, &b), "{at}");
        }
        assert!(!same(&a, &a[..199]));
    }

    #[test]
    fn turning_puts_each_pixel_a_quarter_turn_clockwise() {
        let (width, height, stride) = (3, 2, 3 * 4 + 4);
        let mut frame = vec![0u8; stride * height];
        for y in 0..height {
            for x in 0..width {
                frame[y * stride + x * 4] = (y * width + x) as u8;
            }
        }
        let mut out = Vec::new();
        turn_clockwise(&frame, stride, width, height, &mut out);
        // 0 1 2      3 0
        // 3 4 5  ->  4 1
        //            5 2
        let firsts: Vec<u8> = out.iter().map(|pixel| pixel.to_ne_bytes()[0]).collect();
        assert_eq!(firsts, vec![3, 0, 4, 1, 5, 2]);
    }

    #[test]
    fn the_jpeg_shows_the_turned_screen() {
        // A 32x48 BGRX portrait screen, red on its top half and blue below.
        let (width, height) = (32usize, 48usize);
        let mut frame = Vec::new();
        for y in 0..height {
            for _ in 0..width {
                frame.extend_from_slice(if y < height / 2 {
                    &[0, 0, 255, 0]
                } else {
                    &[255, 0, 0, 0]
                });
            }
        }
        let geometry = Geometry::new(width, height);
        let mut turned = Vec::new();
        turn_clockwise(&frame, width * 4, width, height, &mut turned);
        let mut compressor = Compressor::new().unwrap();
        compressor.set_quality(JPEG_QUALITY).unwrap();
        let jpeg = compressor
            .compress_to_vec(Image {
                pixels: bytes(&turned),
                width: geometry.display_width,
                pitch: geometry.display_width * 4,
                height: geometry.display_height,
                format: PixelFormat::BGRX,
            })
            .unwrap();
        let image: Image<Vec<u8>> = turbojpeg::decompress(&jpeg, PixelFormat::RGB).unwrap();
        assert_eq!((image.width, image.height), (48, 32));
        let pixel = |x: usize, y: usize| &image.pixels[(y * image.width + x) * 3..(y * image.width + x) * 3 + 3];
        // The top half is on the right once turned clockwise.
        assert!(pixel(40, 16)[0] > 200 && pixel(40, 16)[2] < 60, "{:?}", pixel(40, 16));
        assert!(pixel(8, 16)[2] > 200 && pixel(8, 16)[0] < 60, "{:?}", pixel(8, 16));
    }
    /// A BGRX frame of `width` by `height` (rows `stride` apart) with a pattern that varies in every block.
    fn pattern(width: usize, height: usize, stride: usize, seed: u32) -> Vec<u8> {
        let mut frame = vec![0u8; stride * height];
        for y in 0..height {
            for x in 0..width {
                let value = (x as u32 * 7 + y as u32 * 13 + seed * 31) ^ (x as u32 * y as u32);
                let at = y * stride + x * 4;
                frame[at..at + 4].copy_from_slice(&[
                    (value % 256) as u8,
                    (value / 3 % 256) as u8,
                    (value / 7 % 256) as u8,
                    0,
                ]);
            }
        }
        frame
    }

    fn paint(frame: &mut [u8], stride: usize, x: usize, y: usize, width: usize, height: usize, color: [u8; 4]) {
        for row in y..y + height {
            for column in x..x + width {
                frame[row * stride + column * 4..row * stride + column * 4 + 4].copy_from_slice(&color);
            }
        }
    }

    fn rect(x: usize, y: usize, width: usize, height: usize) -> Rect {
        Rect { x, y, width, height }
    }

    #[test]
    fn the_same_frame_has_no_damage() {
        let geometry = Geometry::new(64, 48);
        let frame = pattern(64, 48, 64 * 4 + 8, 1);
        assert_eq!(damage(geometry, 64 * 4 + 8, &mut frame.clone(), &frame, 0, 1), vec![]);
    }

    #[test]
    fn damage_is_on_block_boundaries_as_wide_as_the_change() {
        let (width, height, stride) = (96, 80, 96 * 4 + 12);
        let geometry = Geometry::new(width, height);
        let before = pattern(width, height, stride, 1);
        let mut after = before.clone();
        // Row padding isn't part of the screen.
        after[5 * stride + width * 4 + 1] ^= 0xff;
        let shown = |frame: &[u8]| -> Vec<u8> {
            let rows = frame.chunks(stride);
            rows.flat_map(|row| row[..width * 4].to_vec()).collect()
        };
        assert_eq!(damage(geometry, stride, &mut before.clone(), &after, 0, 1), vec![]);
        paint(&mut after, stride, 20, 3, 1, 1, [1, 2, 3, 0]);
        assert_eq!(
            damage(geometry, stride, &mut before.clone(), &after, 0, 1),
            vec![rect(16, 0, 16, 16)]
        );
        // A change further down, more than BAND_GAP rows below, is a rectangle of its own.
        paint(&mut after, stride, 70, 60, 10, 4, [9, 9, 9, 0]);
        assert_eq!(
            damage(geometry, stride, &mut before.clone(), &after, 0, 1),
            vec![rect(16, 0, 16, 16), rect(64, 48, 16, 16)]
        );
        // Changes close together share one, as wide as both.
        paint(&mut after, stride, 2, 20, 1, 1, [5, 5, 5, 0]);
        assert_eq!(
            damage(geometry, stride, &mut before.clone(), &after, 0, 1),
            vec![rect(0, 0, 32, 32), rect(64, 48, 16, 16)]
        );
        // The frame before becomes the one after, so nothing differs the next time.
        let mut frame = before.clone();
        damage(geometry, stride, &mut frame, &after, 0, 1);
        assert_eq!(shown(&frame), shown(&after));
        assert_eq!(damage(geometry, stride, &mut frame, &after, 0, 1), vec![]);
    }

    #[test]
    fn a_changed_row_leads_to_the_whole_change() {
        let (width, height, stride) = (96, 200, 96 * 4 + 12);
        let geometry = Geometry::new(width, height);
        let before = pattern(width, height, stride, 1);
        let mut after = before.clone();
        // As thin as a change can be and always be found, wider away from the rows looked at first.
        paint(&mut after, stride, 40, 41, 1, 8, [1, 2, 3, 0]);
        paint(&mut after, stride, 4, 41, 1, 1, [1, 2, 3, 0]);
        // Close to it, and as thin as a row.
        paint(&mut after, stride, 90, 55, 1, 1, [1, 2, 3, 0]);
        for phase in 0..8 {
            let mut frame = before.clone();
            assert_eq!(
                damage(geometry, stride, &mut frame, &after, phase, 8),
                vec![rect(0, 32, 96, 32)],
                "{phase}"
            );
            assert_eq!(damage(geometry, stride, &mut frame, &after, 0, 1), vec![], "{phase}");
        }
        // A row far from it is found when the phase comes to it.
        paint(&mut after, stride, 10, 150, 1, 1, [1, 2, 3, 0]);
        let mut frame = before.clone();
        for phase in 0..8 {
            damage(geometry, stride, &mut frame, &after, phase, 8);
        }
        assert_eq!(damage(geometry, stride, &mut frame, &after, 0, 1), vec![]);
    }

    #[test]
    fn the_screen_is_read_whole_whatever_its_length() {
        let screen: Vec<u8> = (0..400u32).map(|value| (value * 7) as u8).collect();
        for length in [0, 1, 63, 64, 65, 128, 400] {
            let mut read = vec![0; length];
            read_screen(&mut read, &screen[..length]);
            assert_eq!(read, screen[..length], "{length}");
        }
    }

    #[test]
    fn damage_is_at_most_max_rects_rectangles() {
        let (width, height) = (32, 800);
        let geometry = Geometry::new(width, height);
        let before = pattern(width, height, width * 4, 1);
        let mut after = before.clone();
        for band in 0..10 {
            paint(&mut after, width * 4, 0, band * 80, 1, 1, [1, 1, 1, 0]);
        }
        let rects = damage(geometry, width * 4, &mut before.clone(), &after, 0, 1);
        assert_eq!(rects.len(), MAX_RECTS);
        // Every change is inside one of them.
        for band in 0..10 {
            assert!(
                rects.iter().any(|rect| (rect.y..rect.bottom()).contains(&(band * 80))),
                "{band}"
            );
        }
    }

    #[test]
    fn a_turned_screens_rectangles_are_placed_upright() {
        let geometry = Geometry::new(480, 800);
        // Framebuffer x 16..48, y 0..16 is upright x 784..800, y 16..48.
        assert_eq!(rect(16, 0, 32, 16).upright(geometry), rect(784, 16, 16, 32));
        assert_eq!(rect(0, 784, 16, 16).upright(geometry), rect(0, 0, 16, 16));
        let landscape = Geometry::new(800, 480);
        assert_eq!(rect(16, 32, 48, 16).upright(landscape), rect(16, 32, 48, 16));
    }

    fn decode(jpeg: &[u8]) -> Image<Vec<u8>> {
        turbojpeg::decompress(jpeg, PixelFormat::RGB).unwrap()
    }

    /// The whole screen's JPEG out of a message from `encode`.
    fn whole_jpeg(message: &[u8]) -> &[u8] {
        let start = message.windows(2).position(|pair| pair == [0xff, 0xd8]).unwrap();
        &message[start..]
    }

    /// (x, y, JPEG) of each part in a payload of changed parts.
    fn parts(payload: &[u8]) -> Vec<(usize, usize, Vec<u8>)> {
        assert_eq!(payload[0], RECTS_FRAME);
        let mut at = 2;
        let mut found = Vec::new();
        for _ in 0..payload[1] {
            let x = u16::from_be_bytes([payload[at], payload[at + 1]]) as usize;
            let y = u16::from_be_bytes([payload[at + 2], payload[at + 3]]) as usize;
            let length = u32::from_be_bytes(payload[at + 4..at + 8].try_into().unwrap()) as usize;
            at += 8;
            found.push((x, y, payload[at..at + length].to_vec()));
            at += length;
        }
        assert_eq!(at, payload.len());
        found
    }

    /// The screen a viewer shows after drawing `before` whole and then the changed parts of `after` over it is the
    /// whole JPEG of `after`, pixel for pixel, but for a seam 2 pixels either side of each part's edge, where a JPEG
    /// decoder smooths colour across blocks from whatever is beside them.
    fn parts_match_the_whole_screen(width: usize, height: usize) {
        let stride = width * 4 + 16;
        let geometry = Geometry::new(width, height);
        let layout = Layout {
            geometry,
            stride,
            format: PixelFormat::BGRX,
        };
        let before = pattern(width, height, stride, 1);
        let mut after = before.clone();
        paint(&mut after, stride, 5, 7, 20, 9, [0, 0, 255, 0]);
        paint(&mut after, stride, width - 30, height - 21, 25, 18, [255, 128, 0, 0]);
        let rects = damage(geometry, stride, &mut before.clone(), &after, 0, 1);
        assert_eq!(rects.len(), 2);
        let mut encoder = Encoder::new().unwrap();
        let mut shown = decode(whole_jpeg(&encoder.encode(layout, &before).unwrap()));
        let payload = encoder.rects_payload(layout, &after, &rects).unwrap();
        let mut seam = vec![false; shown.width * shown.height];
        let placed = parts(&payload);
        assert_eq!(placed.len(), 2);
        for (x, y, jpeg) in placed {
            let part = decode(&jpeg);
            for row in 0..part.height {
                for column in 0..part.width {
                    let to = ((y + row) * shown.width + x + column) * 3;
                    let from = (row * part.width + column) * 3;
                    shown.pixels[to..to + 3].copy_from_slice(&part.pixels[from..from + 3]);
                }
            }
            for row in y.saturating_sub(2)..(y + part.height + 2).min(shown.height) {
                for column in x.saturating_sub(2)..(x + part.width + 2).min(shown.width) {
                    let edge =
                        row < y + 2 || column < x + 2 || row + 2 >= y + part.height || column + 2 >= x + part.width;
                    seam[row * shown.width + column] |= edge;
                }
            }
        }
        let whole = decode(whole_jpeg(&encoder.encode(layout, &after).unwrap()));
        assert_eq!((whole.width, whole.height), (shown.width, shown.height));
        let mut compared = 0;
        for (index, (a, b)) in shown.pixels.chunks(3).zip(whole.pixels.chunks(3)).enumerate() {
            if !seam[index] {
                assert_eq!(a, b, "pixel {index}");
                compared += 1;
            }
        }
        assert!(compared > shown.width * shown.height * 3 / 4, "{compared}");
    }

    #[test]
    fn changed_parts_drawn_over_the_screen_before_give_the_screen_after() {
        parts_match_the_whole_screen(160, 96);
    }

    #[test]
    fn changed_parts_of_a_turned_screen_give_the_screen_after() {
        parts_match_the_whole_screen(96, 160);
    }

    const RECTS_FIXTURE: &str = "src/remote_screen/testdata/rects-frame.json";

    /// A frame of changed parts as the service sends it, with where each part goes and its JPEG's length, for
    /// Valve Oil UI's reader (`ui/src/components/system/ScreenView.tsx` frameParts).
    fn rects_fixture() -> serde_json::Value {
        let (width, height, stride) = (48, 64, 48 * 4);
        let geometry = Geometry::new(width, height);
        let layout = Layout {
            geometry,
            stride,
            format: PixelFormat::BGRX,
        };
        let before = vec![0u8; stride * height];
        let mut after = before.clone();
        paint(&mut after, stride, 3, 2, 4, 4, [0, 0, 255, 0]);
        paint(&mut after, stride, 30, 50, 4, 4, [255, 0, 0, 0]);
        let rects = damage(geometry, stride, &mut before.clone(), &after, 0, 1);
        let payload = Encoder::new().unwrap().rects_payload(layout, &after, &rects).unwrap();
        let hex: String = payload.iter().map(|byte| format!("{byte:02x}")).collect();
        let decoded: Vec<serde_json::Value> = parts(&payload)
            .iter()
            .map(|(x, y, jpeg)| serde_json::json!({"x": x, "y": y, "length": jpeg.len()}))
            .collect();
        serde_json::json!({"hex": hex, "parts": decoded})
    }

    /// `VO_WRITE_RECTS_FIXTURE=1 cargo test` rewrites the fixture after a change.
    #[test]
    fn the_ui_rects_fixture_is_current() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(RECTS_FIXTURE);
        let expected = vo_common::pyjson::dumps_indented(&rects_fixture(), 2, false) + "\n";
        if std::env::var_os("VO_WRITE_RECTS_FIXTURE").is_some() {
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, &expected).unwrap();
        }
        assert_eq!(
            std::fs::read_to_string(&path).unwrap_or_default(),
            expected,
            "{RECTS_FIXTURE} is stale"
        );
    }
}
