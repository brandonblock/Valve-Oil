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

    /// The size of a captured frame: every row with its padding.
    pub fn frame_len(&self) -> usize {
        self.stride * self.geometry.height
    }

    /// Copy the visible page into `frame` and return where it starts in the mapping.
    pub fn capture(&self, frame: &mut Vec<u8>) -> Result<usize, Unavailable> {
        let info = var_info(&self.file, &self.path)?;
        let start = info[5] as usize * self.stride + info[4] as usize * 4;
        let page = self
            .mapped()
            .get(start..start + self.frame_len())
            .ok_or_else(|| Unavailable(format!("the visible page at {start} is outside the framebuffer")))?;
        frame.clear();
        frame.extend_from_slice(page);
        Ok(start)
    }

    /// Whether every SAMPLE_STEP-th row from `phase`, of the page at `start`, differs from `frame`.
    pub fn differs(&self, start: usize, frame: &[u8], phase: usize, step: usize) -> bool {
        let row_bytes = self.geometry.width * 4;
        let mapped = self.mapped();
        (phase..self.geometry.height).step_by(step).any(|y| {
            let offset = y * self.stride;
            match (
                mapped.get(start + offset..start + offset + row_bytes),
                frame.get(offset..offset + row_bytes),
            ) {
                (Some(screen), Some(captured)) => !same(screen, captured),
                (screen, captured) => screen.is_some() != captured.is_some(),
            }
        })
    }
}

/// Whether two byte runs are the same, compared 64 bytes at a time. `==` on slices calls the C library's memcmp,
/// which musl's compares a byte at a time, and the framebuffer's memory is slow to read in small pieces.
pub fn same(a: &[u8], b: &[u8]) -> bool {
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
    pub fn encode(&mut self, framebuffer: &Framebuffer, frame: &[u8]) -> Result<Vec<u8>, Unavailable> {
        let geometry = framebuffer.geometry;
        let image = if geometry.rotation == 90 {
            turn_clockwise(
                frame,
                framebuffer.stride,
                geometry.width,
                geometry.height,
                &mut self.turned,
            );
            Image {
                pixels: bytes(&self.turned),
                width: geometry.display_width,
                pitch: geometry.display_width * 4,
                height: geometry.display_height,
                format: framebuffer.format,
            }
        } else {
            Image {
                pixels: frame,
                width: geometry.width,
                pitch: framebuffer.stride,
                height: geometry.height,
                format: framebuffer.format,
            }
        };
        let error = |error: turbojpeg::Error| Unavailable(format!("JPEG encoder: {error}"));
        let room = self.compressor.buf_len(image.width, image.height).map_err(error)?;
        if self.out.len() < room {
            // Zeroed by the allocator, so only the pages a JPEG fills are ever touched.
            self.out = vec![0; room];
        }
        let length = self.compressor.compress_to_slice(image, &mut self.out).map_err(error)?;
        let mut message = Vec::with_capacity(length + 10);
        vo_http::websocket::frame_into(&mut message, vo_http::websocket::OP_BINARY, &self.out[..length]);
        Ok(message)
    }
}

/// Turn a frame of 4-byte pixels a quarter turn clockwise into `out`, whose rows are `height` pixels long. The
/// framebuffer's pixel (x, y) lands at (height - 1 - y, x). Tiles keep the scattered writes in the cache.
fn turn_clockwise(frame: &[u8], stride: usize, width: usize, height: usize, out: &mut Vec<u32>) {
    const TILE: usize = 16;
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
}
