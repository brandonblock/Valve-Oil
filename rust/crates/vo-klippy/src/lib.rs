//! Klippy's accelerometer decoding and resonance test moves, moved off Python's thread.
//!
//! Klipper's serial thread hands each `sensor_bulk_data` block to `vo_bulk_ring_sink`, which keeps its sequence and
//! data in a ring in memory Klippy owns. Klippy's main thread then calls `vo_bulk_decode` once per batch, which does
//! what `FixedFreqReader.pull_samples` and `LIS2DW._convert_samples` did (Klipper 0.14) and gives the same doubles.
//!
//! The `vo_sweep_` functions (`sweep.rs`) plan the resonance test's moves and append them to the toolhead's trapq.
//!
//! The library uses `core` alone, so it calls nothing from the C library of the process that loads it. Its release
//! build is `no_std`. Builds that unwind (the workspace's checks) link `std` but use none of it, since a `no_std`
//! library that unwinds needs a language item stable Rust can't give.

#![cfg_attr(all(not(test), panic = "abort"), no_std)]

mod round;
pub mod sweep;

use core::ffi::c_void;
use core::sync::atomic::{AtomicU32, AtomicU64, Ordering};

use round::round6;

/// "VOK1", which `vo_bulk_ring_init` writes and every other call checks.
const MAGIC: u32 = 0x564f_4b31;
const HEADER_BYTES: usize = 64;
const SLOT_BYTES: usize = 64;
/// A slot's data bytes, more than a block of at most 64 bytes can carry.
const SLOT_DATA: usize = SLOT_BYTES - 3;
/// The most slots a ring takes, so twice the count fits a u32 and the ring 1 GiB.
const MAX_SLOTS: u32 = 1 << 24;
const MAX_PREFIX: u32 = 8;
/// A block's length and sequence bytes, before its message.
const MESSAGE_HEADER_SIZE: usize = 2;
/// A block's CRC and sync bytes, after its message.
const MESSAGE_TRAILER_SIZE: usize = 3;
/// Three little-endian int16, Python's struct `"<hhh"`.
const BYTES_PER_SAMPLE: usize = 6;

/// The ring's first 64 bytes, in caller memory aligned to 8.
///
/// One producer (the MCU's serial thread, in `vo_bulk_ring_sink`) and one consumer (Klippy's main thread, in
/// `vo_bulk_decode`, `vo_bulk_ring_clear`, and `vo_bulk_ring_pending`) share it. Each position has one writer, which
/// loads it relaxed. The producer fills a slot and then stores `write` with release, and the consumer loads `write`
/// with acquire before it reads the slot, so it sees the slot whole. The consumer stores `read` with release once it
/// is done with slots, and the producer loads `read` with acquire before it fills one again, so it never overwrites a
/// slot being read. `dropped` is a count nothing else depends on, so it is relaxed, and the producer alone adds to it,
/// so a load and a store do.
///
/// Positions run from 0 to twice the slot count, so a full ring and an empty one differ, and stay right whatever
/// the slot count when they wrap.
#[repr(C)]
struct Header {
    magic: u32,
    slots: u32,
    prefix_len: u32,
    _pad: u32,
    dropped: AtomicU64,
    write: AtomicU32,
    read: AtomicU32,
    _reserved: [u64; 4],
}

/// One frame's sequence and data.
#[repr(C)]
#[derive(Clone, Copy)]
struct Slot {
    sequence: u16,
    len: u8,
    data: [u8; SLOT_DATA],
}

const _: () = assert!(size_of::<Header>() == HEADER_BYTES);
const _: () = assert!(size_of::<Slot>() == SLOT_BYTES);

/// What `vo_bulk_decode` needs from Klippy, `struct vo_bulk_decode_args`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct DecodeArgs {
    /// `FixedFreqReader.last_sequence` after its clock update.
    pub last_sequence: i64,
    /// `MAX_BULK_MSG_SIZE // bytes_per_sample`, 8 for the LIS2DW.
    pub samples_per_block: i32,
    /// Must be 6.
    pub bytes_per_sample: i32,
    pub time_base: f64,
    pub chip_base: f64,
    pub inv_freq: f64,
    /// Output component k is raw component `axis_index[k]` (0 to 2) times `axis_scale[k]`.
    pub axis_index: [i32; 3],
    pub axis_scale: [f64; 3],
    /// Nonzero rounds the time and each value as Python's `round(v, 6)`.
    pub round6: i32,
}

/// What `vo_bulk_decode` did, `struct vo_bulk_decode_result`.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct DecodeResult {
    /// Samples written.
    pub samples: u32,
    /// Frames taken from the ring.
    pub frames: u32,
    /// For `clock_sync.set_last_chip_clock`, when `frames` is above 0.
    pub last_chip_clock: i64,
}

/// A ring `vo_bulk_ring_init` set up.
struct Ring<'a> {
    header: &'a Header,
    slots: *mut Slot,
}

impl Ring<'_> {
    /// The ring at `ring`, or None when it is null, misaligned, or holds no ring.
    ///
    /// # Safety
    /// `ring` is null or points to at least 64 readable bytes, and when those hold a ring `vo_bulk_ring_init` set up,
    /// to the slots it counted after them, all of it valid for as long as the result is used.
    unsafe fn from_ptr(ring: *mut c_void) -> Option<Self> {
        let header = ring.cast::<Header>();
        if header.is_null() || !header.is_aligned() {
            return None;
        }
        // SAFETY: the caller gives 64 bytes, and Header's fields are valid for any bits.
        let header = unsafe { &*header };
        if header.magic != MAGIC
            || !(1..=MAX_SLOTS).contains(&header.slots)
            || !(1..=MAX_PREFIX).contains(&header.prefix_len)
        {
            return None;
        }
        // SAFETY: `vo_bulk_ring_init` checked the slots follow the header.
        let slots = unsafe { ring.cast::<u8>().add(HEADER_BYTES) }.cast::<Slot>();
        Some(Self { header, slots })
    }

    fn span(&self) -> u32 {
        self.header.slots * 2
    }

    fn next(&self, position: u32) -> u32 {
        let next = position + 1;
        if next >= self.span() {
            0
        } else {
            next
        }
    }

    /// Frames waiting, for positions below the span.
    fn pending(&self, write: u32, read: u32) -> u32 {
        if write >= read {
            write - read
        } else {
            write + self.span() - read
        }
    }

    /// The slot at a position below the span.
    fn slot(&self, position: u32) -> *mut Slot {
        let index = if position >= self.header.slots {
            position - self.header.slots
        } else {
            position
        };
        self.slots.wrapping_add(index as usize)
    }

    fn drop_frame(&self) {
        let dropped = self.header.dropped.load(Ordering::Relaxed);
        self.header.dropped.store(dropped.wrapping_add(1), Ordering::Relaxed);
    }

    /// Producer side. Keeps the frame, or counts it dropped when the ring is full.
    fn push(&self, sequence: u16, data: &[u8]) {
        let span = self.span();
        let write = self.header.write.load(Ordering::Relaxed);
        let read = self.header.read.load(Ordering::Acquire);
        let Ok(len) = u8::try_from(data.len()) else {
            return self.drop_frame();
        };
        if write >= span || read >= span || self.pending(write, read) >= self.header.slots {
            return self.drop_frame();
        }
        // SAFETY: the consumer is done with this slot, as `read` says.
        let slot = unsafe { &mut *self.slot(write) };
        let Some(into) = slot.data.get_mut(..data.len()) else {
            return self.drop_frame();
        };
        into.copy_from_slice(data);
        slot.sequence = sequence;
        slot.len = len;
        self.header.write.store(self.next(write), Ordering::Release);
    }

    /// Consumer side. Positions as (write, read), or None when they are out of range.
    fn consumer_positions(&self) -> Option<(u32, u32)> {
        let write = self.header.write.load(Ordering::Acquire);
        let read = self.header.read.load(Ordering::Relaxed);
        let span = self.span();
        (write < span && read < span).then_some((write, read))
    }

    /// Consumer side. Decodes whole frames, oldest first, while they fit in `out`.
    fn decode(&self, plan: &Plan, out: &mut [[f64; 4]]) -> Option<DecodeResult> {
        let (write, mut read) = self.consumer_positions()?;
        let mut rows = out;
        let mut result = DecodeResult::default();
        // Python's `i` carries over from the last frame that had samples.
        let mut last_index = 0i64;
        while read != write {
            // SAFETY: the producer published this slot before storing `write`, and writes it again only once `read`
            // is past it.
            let slot = unsafe { &*self.slot(read) };
            let data = slot.data.get(..usize::from(slot.len)).unwrap_or(&[]);
            let (samples, _) = data.as_chunks::<BYTES_PER_SAMPLE>();
            let Some((frame, rest)) = rows.split_at_mut_checked(samples.len()) else {
                break;
            };
            rows = rest;
            let block_clock = plan.sequence(slot.sequence).wrapping_mul(plan.samples_per_block);
            // Python's `seq * samples_per_block - chip_base`, an int less a float.
            let msg_cdiff = block_clock as f64 - plan.chip_base;
            for ((index, raw), row) in samples.iter().enumerate().zip(frame) {
                let time = plan.time_base + (msg_cdiff + index as f64) * plan.inv_freq;
                let (raw, _) = raw.as_chunks::<2>();
                let value = |(axis, scale): (usize, f64)| {
                    let raw = raw.get(axis).map_or(0, |&bytes| i16::from_le_bytes(bytes));
                    plan.round(f64::from(raw) * scale)
                };
                *row = [
                    plan.round(time),
                    value(plan.axes[0]),
                    value(plan.axes[1]),
                    value(plan.axes[2]),
                ];
            }
            if let Some(last) = samples.len().checked_sub(1) {
                last_index = last as i64;
            }
            result.samples += samples.len() as u32;
            result.frames += 1;
            result.last_chip_clock = block_clock.wrapping_add(last_index);
            read = self.next(read);
        }
        self.header.read.store(read, Ordering::Release);
        Some(result)
    }
}

/// `DecodeArgs`, checked.
struct Plan {
    last_sequence: i64,
    samples_per_block: i64,
    time_base: f64,
    chip_base: f64,
    inv_freq: f64,
    axes: [(usize, f64); 3],
    round6: bool,
}

impl Plan {
    fn new(args: &DecodeArgs) -> Option<Self> {
        if usize::try_from(args.bytes_per_sample).ok()? != BYTES_PER_SAMPLE || args.samples_per_block <= 0 {
            return None;
        }
        let samples_per_block = i64::from(args.samples_per_block);
        let mut axes = [(0, 0.0); 3];
        for ((axis, &index), &scale) in axes.iter_mut().zip(&args.axis_index).zip(&args.axis_scale) {
            let index = usize::try_from(index).ok().filter(|&index| index < 3)?;
            *axis = (index, scale);
        }
        // A frame's sequence comes out within 0x8000 of `last_sequence`, and its samples number below SLOT_DATA, so
        // these bounds keep every `seq * samples_per_block + i` from overflowing.
        let last = args.last_sequence;
        let low = last
            .checked_sub(0x8000)
            .and_then(|seq| seq.checked_mul(samples_per_block));
        let high = last
            .checked_add(0x7fff)
            .and_then(|seq| seq.checked_mul(samples_per_block))
            .and_then(|clock| clock.checked_add(SLOT_DATA as i64));
        if low.is_none() || high.is_none() {
            return None;
        }
        Some(Self {
            last_sequence: last,
            samples_per_block,
            time_base: args.time_base,
            chip_base: args.chip_base,
            inv_freq: args.inv_freq,
            axes,
            round6: args.round6 != 0,
        })
    }

    /// The frame's sequence against `last_sequence`, as `pull_samples` reads it.
    fn sequence(&self, sequence: u16) -> i64 {
        let mut diff = i64::from(sequence).wrapping_sub(self.last_sequence) & 0xffff;
        diff -= (diff & 0x8000) << 1;
        self.last_sequence.wrapping_add(diff)
    }

    fn round(&self, value: f64) -> f64 {
        if self.round6 {
            round6(value)
        } else {
            value
        }
    }
}

/// A block's sequence and data, or None when it is malformed.
///
/// A block is `[len][seq][msgid oid: prefix_len bytes][sequence VLQ][data_len][data][crc16][sync]`.
fn parse_block(block: &[u8], prefix_len: usize) -> Option<(u16, &[u8])> {
    let end = block.len().checked_sub(MESSAGE_TRAILER_SIZE)?;
    let message = block.get(MESSAGE_HEADER_SIZE + prefix_len..end)?;
    let (sequence, rest) = parse_vlq(message)?;
    let (&len, data) = rest.split_first()?;
    if data.len() != usize::from(len) || data.len() > SLOT_DATA {
        return None;
    }
    // `%hu` is kept as a u32 by Python, which only ever uses its low 16 bits.
    Some((sequence as u16, data))
}

/// Klipper's `parse_int` (msgblock.c), or None when the bytes end inside the number.
fn parse_vlq(bytes: &[u8]) -> Option<(u32, &[u8])> {
    let (&first, mut rest) = bytes.split_first()?;
    let mut byte = first;
    let mut value = u32::from(byte & 0x7f);
    if byte & 0x60 == 0x60 {
        value |= 0xffff_ffe0;
    }
    while byte & 0x80 != 0 {
        let (&next, tail) = rest.split_first()?;
        byte = next;
        rest = tail;
        value = (value << 7) | u32::from(byte & 0x7f);
    }
    Some((value, rest))
}

/// Bytes of caller memory, aligned to 8, a ring of `slots` frames needs, or 0 when `slots` is 0 or above 2^24.
#[unsafe(no_mangle)]
pub extern "C" fn vo_bulk_ring_bytes(slots: u32) -> usize {
    if !(1..=MAX_SLOTS).contains(&slots) {
        return 0;
    }
    (slots as usize)
        .checked_mul(SLOT_BYTES)
        .and_then(|bytes| bytes.checked_add(HEADER_BYTES))
        .unwrap_or(0)
}

/// Sets up a ring in caller memory. `prefix_len` is the bytes of the message's msgid and oid after the block's 2-byte
/// header. Returns 0, or -1 for a null or misaligned `ring`, `bytes` below `vo_bulk_ring_bytes(slots)`, or a
/// `prefix_len` of 0 or above 8.
///
/// # Safety
/// `ring` is null or points to `bytes` initialized, writable bytes, which no other call uses while this one runs.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_bulk_ring_init(ring: *mut c_void, bytes: usize, slots: u32, prefix_len: u32) -> i32 {
    let header = ring.cast::<Header>();
    let needed = vo_bulk_ring_bytes(slots);
    if header.is_null() || !header.is_aligned() || needed == 0 || bytes < needed {
        return -1;
    }
    if !(1..=MAX_PREFIX).contains(&prefix_len) {
        return -1;
    }
    let value = Header {
        magic: MAGIC,
        slots,
        prefix_len,
        _pad: 0,
        dropped: AtomicU64::new(0),
        write: AtomicU32::new(0),
        read: AtomicU32::new(0),
        _reserved: [0; 4],
    };
    // SAFETY: the caller gives `bytes` bytes, at least a header's, aligned as checked.
    unsafe { header.write(value) };
    0
}

/// Klipper's serial-thread callback (`fastsink_cb`). Keeps the block's sequence and data in the next slot, or counts
/// the block dropped when the ring is full or the block malformed.
///
/// # Safety
/// `ring` is a ring `vo_bulk_ring_init` set up, or null, and only one thread calls this for it. `data` is null or
/// points to `len` readable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_bulk_ring_sink(ring: *mut c_void, _eventtime: f64, data: *const u8, len: i32) {
    // SAFETY: the caller gives a ring or null.
    let Some(ring) = (unsafe { Ring::from_ptr(ring) }) else {
        return;
    };
    let block = match usize::try_from(len) {
        // SAFETY: the caller gives `len` bytes at `data`.
        Ok(len) if !data.is_null() => unsafe { core::slice::from_raw_parts(data, len) },
        _ => return ring.drop_frame(),
    };
    match parse_block(block, ring.header.prefix_len as usize) {
        Some((sequence, payload)) => ring.push(sequence, payload),
        None => ring.drop_frame(),
    }
}

/// Drops every frame waiting. Klippy's thread, as for `vo_bulk_decode`.
///
/// # Safety
/// `ring` is a ring `vo_bulk_ring_init` set up, or null, and only one thread reads it.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_bulk_ring_clear(ring: *mut c_void) {
    // SAFETY: the caller gives a ring or null.
    let Some(ring) = (unsafe { Ring::from_ptr(ring) }) else {
        return;
    };
    if let Some((write, _)) = ring.consumer_positions() {
        ring.header.read.store(write, Ordering::Release);
    }
}

/// Frames waiting, or 0 for a null ring or one not set up.
///
/// # Safety
/// `ring` is a ring `vo_bulk_ring_init` set up, or null, and only one thread reads it.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_bulk_ring_pending(ring: *mut c_void) -> u32 {
    // SAFETY: the caller gives a ring or null.
    let Some(ring) = (unsafe { Ring::from_ptr(ring) }) else {
        return 0;
    };
    ring.consumer_positions()
        .map_or(0, |(write, read)| ring.pending(write, read))
}

/// Frames dropped since `vo_bulk_ring_init`, for a full ring or a malformed block.
///
/// # Safety
/// `ring` is a ring `vo_bulk_ring_init` set up, or null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_bulk_ring_dropped(ring: *mut c_void) -> u64 {
    // SAFETY: the caller gives a ring or null.
    let Some(ring) = (unsafe { Ring::from_ptr(ring) }) else {
        return 0;
    };
    ring.header.dropped.load(Ordering::Relaxed)
}

/// Decodes waiting frames, oldest first, into `out` as (time, x, y, z) doubles, whole frames only, and stops before a
/// frame whose samples don't fit in `out_samples`. Returns 0, or -1 for a null or unset ring, null or misaligned
/// pointers, `bytes_per_sample` other than 6, `samples_per_block` below 1, an axis index outside 0 to 2, or a
/// `last_sequence` so large the clocks would overflow. `result` is written only on success.
///
/// # Safety
/// `ring` is a ring `vo_bulk_ring_init` set up, or null, and only one thread reads it. `args` and `result` are null or
/// valid. `out` is null or holds `out_samples * 4` doubles.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_bulk_decode(
    ring: *mut c_void,
    args: *const DecodeArgs,
    out: *mut f64,
    out_samples: u32,
    result: *mut DecodeResult,
) -> i32 {
    // SAFETY: the caller gives a ring or null.
    let Some(ring) = (unsafe { Ring::from_ptr(ring) }) else {
        return -1;
    };
    let rows = out.cast::<[f64; 4]>();
    if args.is_null() || !args.is_aligned() || rows.is_null() || !rows.is_aligned() {
        return -1;
    }
    if result.is_null() || !result.is_aligned() {
        return -1;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    let Some(plan) = Plan::new(&unsafe { args.read() }) else {
        return -1;
    };
    let fits = (out_samples as usize)
        .checked_mul(size_of::<[f64; 4]>())
        .is_some_and(|bytes| bytes <= isize::MAX as usize);
    if !fits {
        return -1;
    }
    // SAFETY: the caller gives `out_samples * 4` doubles at `out`, aligned as checked.
    let rows = unsafe { core::slice::from_raw_parts_mut(rows, out_samples as usize) };
    let Some(decoded) = ring.decode(&plan, rows) else {
        return -1;
    };
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    unsafe { result.write(decoded) };
    0
}

/// Bytes of one sample in the live view's datagram: its time as a double, then x, y and z as floats.
pub const LIVE_SAMPLE_BYTES: usize = 20;

/// Packs `count` samples of time, x, y and z, as `vo_bulk_decode` writes them, into the live view's datagram format
/// (`shaketune.LIVE_SAMPLE`, `<dfff`), `LIVE_SAMPLE_BYTES` each at `out`. Each axis is rounded to the nearest float,
/// as Python's `struct` rounds it. Returns 0, or -1 for a null or misaligned `samples`, a null `out`, or a `count`
/// whose bytes don't fit in memory.
///
/// # Safety
/// `samples` is null or holds `count * 4` doubles. `out` is null or holds `count * LIVE_SAMPLE_BYTES` bytes, apart from
/// `samples`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_bulk_pack_live(samples: *const f64, count: u64, out: *mut u8) -> i32 {
    let rows = samples.cast::<[f64; 4]>();
    if rows.is_null() || !rows.is_aligned() || out.is_null() {
        return -1;
    }
    let Ok(count) = usize::try_from(count) else {
        return -1;
    };
    let fits = count
        .checked_mul(size_of::<[f64; 4]>())
        .is_some_and(|bytes| bytes <= isize::MAX as usize);
    if !fits {
        return -1;
    }
    // SAFETY: the caller gives `count * 4` doubles at `samples`, aligned as checked, and `count * LIVE_SAMPLE_BYTES`
    // bytes at `out`, which is smaller.
    let (rows, out) = unsafe {
        (
            core::slice::from_raw_parts(rows, count),
            core::slice::from_raw_parts_mut(out, count * LIVE_SAMPLE_BYTES),
        )
    };
    pack_live(rows, out);
    0
}

fn pack_live(rows: &[[f64; 4]], out: &mut [u8]) {
    for (row, record) in rows.iter().zip(out.chunks_exact_mut(LIVE_SAMPLE_BYTES)) {
        let (time, axes) = record.split_at_mut(8);
        time.copy_from_slice(&row[0].to_le_bytes());
        for (value, bytes) in row[1..].iter().zip(axes.chunks_exact_mut(4)) {
            bytes.copy_from_slice(&(*value as f32).to_le_bytes());
        }
    }
}

#[cfg(all(not(test), panic = "abort"))]
#[panic_handler]
fn panic(_info: &core::panic::PanicInfo<'_>) -> ! {
    // Nothing here can panic, and with no C library there is no abort to call.
    loop {
        core::hint::spin_loop();
    }
}

#[cfg(test)]
mod tests;
