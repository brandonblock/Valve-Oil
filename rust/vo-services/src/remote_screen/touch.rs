//! The touchscreen's evdev node, which the service writes input events to. qidiclient reads them as real presses.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::Instant;

use vo_common::{device, paths};

use super::framebuffer::Unavailable;

const EV_SYN: u16 = 0x00;
const EV_KEY: u16 = 0x01;
const EV_ABS: u16 = 0x03;
const SYN_REPORT: u16 = 0;
const BTN_TOUCH: u16 = 0x14A;
const ABS_X: u16 = 0x00;
const ABS_Y: u16 = 0x01;
const ABS_MT_SLOT: u16 = 0x2F;
const ABS_MT_POSITION_X: u16 = 0x35;
const ABS_MT_POSITION_Y: u16 = 0x36;
const ABS_MT_TRACKING_ID: u16 = 0x39;
const INPUT_PROP_DIRECT: usize = 0x01;
/// EVIOCGABS(code), which reads struct input_absinfo (six 32-bit fields).
const EVIOCGABS: u64 = 0x8018_4540;

/// The first input device, by name, that is a direct-touch screen with multitouch positions.
pub fn find() -> Result<PathBuf, Unavailable> {
    let mut nodes: Vec<PathBuf> = std::fs::read_dir(paths::host("/sys/class/input"))
        .map(|entries| {
            entries
                .filter_map(|entry| entry.ok())
                .filter(|entry| entry.file_name().to_string_lossy().starts_with("event"))
                .map(|entry| entry.path())
                .collect()
        })
        .unwrap_or_default();
    nodes.sort();
    for node in nodes {
        let read = |name: &str| std::fs::read_to_string(node.join("device").join(name)).ok();
        let (Some(props), Some(axes)) = (read("properties"), read("capabilities/abs")) else {
            continue;
        };
        let (Some(props), Some(axes)) = (Bitmask::parse(&props), Bitmask::parse(&axes)) else {
            continue;
        };
        if props.has(INPUT_PROP_DIRECT) && axes.has(ABS_MT_POSITION_X.into()) && axes.has(ABS_MT_POSITION_Y.into()) {
            return Ok(paths::host("/dev/input").join(node.file_name().unwrap_or_default()));
        }
    }
    Err(Unavailable("no touchscreen input device found".to_string()))
}

/// A sysfs bitmask: hexadecimal words of a C long each, the most significant first.
struct Bitmask(Vec<u64>);

impl Bitmask {
    fn parse(text: &str) -> Option<Bitmask> {
        let words: Option<Vec<u64>> = text
            .split_whitespace()
            .map(|word| u64::from_str_radix(word, 16).ok())
            .collect();
        let mut words = words?;
        words.reverse();
        Some(Bitmask(words))
    }

    fn has(&self, bit: usize) -> bool {
        let word_bits = std::mem::size_of::<libc::c_long>() * 8;
        self.0
            .get(bit / word_bits)
            .is_some_and(|word| word >> (bit % word_bits) & 1 == 1)
    }
}

/// One axis: the screen's pixels spread over the device's range.
#[derive(Clone, Copy, Debug)]
struct Axis {
    low: i64,
    high: i64,
    size: i64,
}

impl Axis {
    fn scale(&self, value: i64) -> i32 {
        let value = value.clamp(0, (self.size - 1).max(0));
        let scaled = (value * (self.high - self.low)) as f64 / (self.size - 1).max(1) as f64;
        // Python's round, which rounds halves to even.
        (self.low + scaled.round_ties_even() as i64) as i32
    }
}

struct State {
    tracking_id: i32,
    owner: Option<u64>,
    pressed_at: Option<Instant>,
    released_at: Option<Instant>,
}

pub struct Touchscreen {
    file: File,
    x: Axis,
    y: Axis,
    state: Mutex<State>,
}

impl Touchscreen {
    /// The touchscreen, scaled to a framebuffer of `width` by `height` pixels.
    pub fn open(width: usize, height: usize) -> Result<Touchscreen, Unavailable> {
        let path = find()?;
        let file = OpenOptions::new()
            .write(true)
            .open(&path)
            .map_err(|error| Unavailable(format!("cannot open {}: {}", path.display(), device::strerror(&error))))?;
        let x = axis(&file, &path, ABS_MT_POSITION_X, width)?;
        let y = axis(&file, &path, ABS_MT_POSITION_Y, height)?;
        Ok(Touchscreen {
            file,
            x,
            y,
            state: Mutex::new(State {
                tracking_id: 0,
                owner: None,
                pressed_at: None,
                released_at: None,
            }),
        })
    }

    fn emit(&self, events: &[(u16, u16, i32)]) -> std::io::Result<()> {
        let mut data = Vec::with_capacity((events.len() + 1) * 24);
        for &(kind, code, value) in events.iter().chain([(EV_SYN, SYN_REPORT, 0)].iter()) {
            // struct input_event: a zero timeval, which the kernel fills in, then type, code, and value.
            data.extend(std::iter::repeat_n(0u8, 2 * std::mem::size_of::<libc::c_long>()));
            data.extend_from_slice(&kind.to_ne_bytes());
            data.extend_from_slice(&code.to_ne_bytes());
            data.extend_from_slice(&value.to_ne_bytes());
        }
        (&self.file).write_all(&data)
    }

    /// Who is pressing, and when their press began and the last one ended.
    pub fn timing(&self) -> (Option<u64>, Option<Instant>, Option<Instant>) {
        let state = self.state.lock().unwrap();
        (state.owner, state.pressed_at, state.released_at)
    }

    /// Press at a framebuffer point, unless someone is already pressing.
    pub fn press(&self, owner: u64, x: i64, y: i64) -> std::io::Result<()> {
        let mut state = self.state.lock().unwrap();
        if state.owner.is_some() {
            return Ok(());
        }
        state.owner = Some(owner);
        state.pressed_at = Some(Instant::now());
        state.tracking_id = (state.tracking_id + 1) % 0xFFFF;
        let (x, y) = (self.x.scale(x), self.y.scale(y));
        self.emit(&[
            (EV_ABS, ABS_MT_SLOT, 0),
            (EV_ABS, ABS_MT_TRACKING_ID, state.tracking_id),
            (EV_ABS, ABS_MT_POSITION_X, x),
            (EV_ABS, ABS_MT_POSITION_Y, y),
            (EV_KEY, BTN_TOUCH, 1),
            (EV_ABS, ABS_X, x),
            (EV_ABS, ABS_Y, y),
        ])
    }

    /// Move the owner's press.
    pub fn move_to(&self, owner: u64, x: i64, y: i64) -> std::io::Result<()> {
        let state = self.state.lock().unwrap();
        if state.owner != Some(owner) {
            return Ok(());
        }
        let (x, y) = (self.x.scale(x), self.y.scale(y));
        self.emit(&[
            (EV_ABS, ABS_MT_SLOT, 0),
            (EV_ABS, ABS_MT_POSITION_X, x),
            (EV_ABS, ABS_MT_POSITION_Y, y),
            (EV_ABS, ABS_X, x),
            (EV_ABS, ABS_Y, y),
        ])
    }

    /// End the owner's press, or anyone's with None.
    pub fn release(&self, owner: Option<u64>) -> std::io::Result<()> {
        let mut state = self.state.lock().unwrap();
        if state.owner.is_none() || owner.is_some_and(|owner| state.owner != Some(owner)) {
            return Ok(());
        }
        state.owner = None;
        state.released_at = Some(Instant::now());
        self.emit(&[
            (EV_ABS, ABS_MT_SLOT, 0),
            (EV_ABS, ABS_MT_TRACKING_ID, -1),
            (EV_KEY, BTN_TOUCH, 0),
        ])
    }
}

fn axis(file: &File, path: &Path, code: u16, size: usize) -> Result<Axis, Unavailable> {
    let mut buffer = [0u8; 24];
    device::ioctl(file, path, EVIOCGABS + u64::from(code), &mut buffer)
        .map_err(|error| Unavailable(format!("cannot read touchscreen axes: {}", device::strerror(&error))))?;
    let field = |index: usize| i64::from(i32::from_ne_bytes(buffer[index * 4..index * 4 + 4].try_into().unwrap()));
    Ok(Axis {
        low: field(1),
        high: field(2),
        size: size as i64,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn points_scale_to_the_device_range_and_round_halves_to_even() {
        let axis = Axis {
            low: 0,
            high: 4095,
            size: 800,
        };
        assert_eq!(axis.scale(400), 2050);
        assert_eq!(axis.scale(-5), 0);
        assert_eq!(axis.scale(10_000), 4095);
        // 1 * 5 / 2 = 2.5, which Python rounds to 2.
        assert_eq!(
            Axis {
                low: 10,
                high: 15,
                size: 3
            }
            .scale(1),
            12
        );
        assert_eq!(
            Axis {
                low: 0,
                high: 100,
                size: 1
            }
            .scale(7),
            0
        );
    }

    #[test]
    fn bitmasks_read_most_significant_word_first() {
        let mask = Bitmask::parse("1 60000000000003\n").unwrap();
        assert!(mask.has(0) && mask.has(1) && mask.has(0x35) && mask.has(0x36) && mask.has(64));
        assert!(!mask.has(2) && !mask.has(65) && !mask.has(500));
        assert!(Bitmask::parse("zz").is_none());
    }
}
