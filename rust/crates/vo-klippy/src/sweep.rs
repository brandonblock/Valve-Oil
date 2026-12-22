//! The resonance test's moves, planned off Python's thread.
//!
//! `ResonanceTestExecutor.run_test` (Klipper 0.14) sends each entry of the test sequence through the toolhead as one
//! or two moves, about 48,000 of them for a sweep to 135 Hz. On a Max 4 the toolhead's lookahead for them took most of
//! Klippy's one core, and the boards ran out of steps. These functions plan the same moves and hand the trapq the
//! segments the toolhead's lookahead would, so Klippy runs Python only once per whole hertz.
//!
//! Each move is the ideal trapezoid the lookahead settles on for these moves. It starts at the speed the entry starts
//! at, ends at the speed the entry ends at, and accelerates at the entry's acceleration. Its times come from
//! `Move.set_junction`'s formulas and its positions from `Move.__init__`'s, so they round as Python's do.

use core::ffi::c_void;

/// "VOSWEEP1", which `vo_sweep_init` writes once the plan checks out and every other call checks.
const MAGIC: u64 = 0x564f_5357_4545_5031;
/// `run_test`'s threshold below which an acceleration or a speed counts as zero.
const SNAP: f64 = 0.000001;
/// `Move.__init__`'s threshold below which a move has no X, Y, or Z motion, which the toolhead then drops.
const MIN_MOVE_D: f64 = 0.000000001;

/// A null or misaligned pointer, or a null callback or trapq.
pub const VO_SWEEP_ERR_POINTER: i32 = -1;
/// `bytes` below `vo_sweep_bytes()`.
pub const VO_SWEEP_ERR_BYTES: i32 = -2;
/// A `count` of 0, or one too large to address.
pub const VO_SWEEP_ERR_COUNT: i32 = -3;
/// An entry with a value that isn't finite, or a `next_t` below 0 or below the entry before.
pub const VO_SWEEP_ERR_SEQ: i32 = -4;
/// A start position that isn't finite, or a direction that isn't finite or is zero.
pub const VO_SWEEP_ERR_GEOMETRY: i32 = -5;
/// An `end_accel`, or a stop's `accel`, that isn't finite and above 0.
pub const VO_SWEEP_ERR_ACCEL: i32 = -6;
/// A plan whose times, positions, or speeds overflow.
pub const VO_SWEEP_ERR_RANGE: i32 = -7;
/// State `vo_sweep_init` didn't set up, or set up from arguments it refused.
pub const VO_SWEEP_ERR_STATE: i32 = -8;
/// A `print_time` that isn't finite, or a `max_duration` that is NaN.
pub const VO_SWEEP_ERR_TIME: i32 = -9;

/// Klipper's `trapq_append` (trapq.c).
pub type TrapqAppendFn = unsafe extern "C" fn(
    tq: *mut c_void,
    print_time: f64,
    accel_t: f64,
    cruise_t: f64,
    decel_t: f64,
    start_pos_x: f64,
    start_pos_y: f64,
    start_pos_z: f64,
    axes_r_x: f64,
    axes_r_y: f64,
    axes_r_z: f64,
    start_v: f64,
    cruise_v: f64,
    accel: f64,
);

/// `struct vo_sweep_args`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct SweepArgs {
    /// `count` entries of (next_t, accel, freq), which the caller keeps until the sweep is done.
    pub seq: *const f64,
    pub count: u32,
    /// X, Y, Z at the start, at rest.
    pub start_pos: [f64; 3],
    /// The test's unit direction, `TestAxis.get_dir()`.
    pub dir: [f64; 3],
    /// The final stop's acceleration, stock's `old_max_accel`.
    pub end_accel: f64,
}

/// `struct vo_sweep_bounds`, over the whole test with its final stop.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct SweepBounds {
    pub min_pos: [f64; 3],
    pub max_pos: [f64; 3],
    /// The largest cruise speed of any segment.
    pub max_v: f64,
    /// The largest acceleration of any segment that accelerates or decelerates.
    pub max_accel: f64,
    /// The largest |accel| of any entry, stock `run_test`'s `max_accel`, which leaves out the final stop.
    pub test_accel: f64,
}

/// `struct vo_sweep_out`.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct SweepOut {
    /// Where the appended segments end, dwells included.
    pub end_time: f64,
    /// The toolhead's commanded position there.
    pub end_pos: [f64; 3],
    /// The velocity along the direction there, signed.
    pub end_v: f64,
    /// The freq of the last entry appended.
    pub freq: f64,
    /// 1 when the last entry appended crossed a whole hertz, where stock calls `on_frequency`.
    pub new_hz: i32,
    /// 1 once everything, the final stop included, is appended.
    pub done: i32,
}

/// One `trapq_append` call, and where its move ends.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub(crate) struct Segment {
    pub(crate) print_time: f64,
    pub(crate) accel_t: f64,
    pub(crate) cruise_t: f64,
    pub(crate) decel_t: f64,
    pub(crate) start_pos: [f64; 3],
    pub(crate) axes_r: [f64; 3],
    pub(crate) start_v: f64,
    pub(crate) cruise_v: f64,
    pub(crate) accel: f64,
    pub(crate) end_pos: [f64; 3],
}

impl Segment {
    fn is_finite(&self) -> bool {
        let scalars = [
            self.print_time,
            self.accel_t,
            self.cruise_t,
            self.decel_t,
            self.start_v,
            self.cruise_v,
            self.accel,
        ];
        scalars
            .iter()
            .chain(&self.start_pos)
            .chain(&self.axes_r)
            .chain(&self.end_pos)
            .fold(true, |finite, value| finite & value.is_finite())
    }
}

/// `abs`, which `core` doesn't offer on every toolchain this builds with.
pub(crate) fn abs(value: f64) -> f64 {
    f64::from_bits(value.to_bits() & !(1 << 63))
}

/// Python's `math.floor`, as a float.
pub(crate) fn floor(value: f64) -> f64 {
    // At 2^52 and above every double is a whole number.
    if value.is_nan() || abs(value) >= 4_503_599_627_370_496.0 {
        return value;
    }
    let whole = value as i64 as f64;
    if whole > value {
        whole - 1.0
    } else {
        whole
    }
}

/// IEEE square root, as Python's `math.sqrt` gives it. `core` has none, and the C library's is the one thing this
/// library must not call.
#[cfg(target_arch = "aarch64")]
pub(crate) fn sqrt(value: f64) -> f64 {
    let mut value = value;
    // SAFETY: fsqrt reads and writes only the register it is given.
    unsafe {
        core::arch::asm!("fsqrt {v:d}, {v:d}", v = inout(vreg) value, options(pure, nomem, nostack));
    }
    value
}

#[cfg(not(target_arch = "aarch64"))]
pub(crate) fn sqrt(value: f64) -> f64 {
    sqrt_soft(value)
}

/// IEEE square root from integers, correctly rounded to nearest even.
#[cfg(any(test, not(target_arch = "aarch64")))]
pub(crate) fn sqrt_soft(value: f64) -> f64 {
    if value.is_nan() || value < 0.0 {
        return f64::NAN;
    }
    if value == 0.0 || value == f64::INFINITY {
        return value;
    }
    let bits = value.to_bits();
    let biased = ((bits >> 52) & 0x7ff) as i32;
    let mut mant = bits & ((1 << 52) - 1);
    let mut exp = if biased == 0 {
        let shift = mant.leading_zeros() - 11;
        mant <<= shift;
        1 - shift as i32 - 1075
    } else {
        mant |= 1 << 52;
        biased - 1075
    };
    // value = mant * 2^exp, with exp made even so the root's exponent is whole.
    if exp & 1 != 0 {
        mant <<= 1;
        exp -= 1;
    }
    // mant is in [2^52, 2^54), so the root of mant * 2^56 is in [2^54, 2^55), two bits past a double's 53.
    let scaled = u128::from(mant) << 56;
    let root = scaled.isqrt();
    let inexact = root * root != scaled;
    let mut quotient = (root >> 2) as u64;
    let round = (root >> 1) & 1 != 0;
    let sticky = root & 1 != 0 || inexact;
    if round && (sticky || quotient & 1 != 0) {
        quotient += 1;
    }
    let mut unit_exp = (exp - 56) / 2 + 2;
    if quotient == 1 << 53 {
        quotient >>= 1;
        unit_exp += 1;
    }
    // The root of any positive double is a normal double.
    let biased = (unit_exp + 52 + 1023) as u64;
    f64::from_bits((biased << 52) | (quotient & ((1 << 52) - 1)))
}

fn add_scaled(pos: &[f64; 3], d: f64, dir: &[f64; 3]) -> [f64; 3] {
    // `axis.get_point(d)` is `d * dir_i`, then `X + dX`.
    [pos[0] + d * dir[0], pos[1] + d * dir[1], pos[2] + d * dir[2]]
}

/// `set_junction`'s time to cover `d` between speeds `v` and `cruise_v`. A move ends or starts at its cruise speed, so
/// at least one of its two ramps is zero and needs no division.
fn ramp_time(d: f64, v: f64, cruise_v: f64) -> f64 {
    if d == 0.0 {
        d
    } else {
        d / ((v + cruise_v) * 0.5)
    }
}

/// Where `run_test`'s loop is, and where the toolhead is.
#[derive(Clone, Copy, Debug)]
struct Run {
    /// The next entry to plan.
    next: u32,
    last_t: f64,
    last_v: f64,
    last_freq: f64,
    /// The toolhead's `max_accel`, which `run_test` sets for every entry that accelerates.
    accel: f64,
    /// `Move.set_junction`'s 0.5 / `accel`.
    half_inv_accel: f64,
    /// `run_test`'s X, Y, Z.
    pos: [f64; 3],
    /// The toolhead's `commanded_pos`, which a dropped move leaves where it was.
    commanded: [f64; 3],
    done: bool,
}

impl Run {
    fn new(start_pos: [f64; 3], accel: f64) -> Self {
        Self {
            next: 0,
            last_t: 0.0,
            last_v: 0.0,
            last_freq: 0.0,
            accel,
            half_inv_accel: 0.5 / accel,
            pos: start_pos,
            commanded: start_pos,
            done: false,
        }
    }

    /// `toolhead.move` to `target`, starting at `start_v` and ending at `end_v`, as `_process_lookahead` queues it.
    fn move_to(&mut self, target: [f64; 3], start_v: f64, end_v: f64, time: &mut f64, sink: &mut impl FnMut(&Segment)) {
        let start = self.commanded;
        let dx = target[0] - start[0];
        let dy = target[1] - start[1];
        let dz = target[2] - start[2];
        let move_d = sqrt(dx * dx + dy * dy + dz * dz);
        let start_v2 = start_v * start_v;
        let end_v2 = end_v * end_v;
        let cruise_v2 = if end_v2 > start_v2 { end_v2 } else { start_v2 };
        // The toolhead drops a move this short. A move with no speed is never planned with any length, and Python
        // would divide by its zero speed.
        if move_d < MIN_MOVE_D || cruise_v2 <= 0.0 {
            return;
        }
        let inv_move_d = 1.0 / move_d;
        let accel = self.accel;
        // `Move.set_junction`.
        let accel_d = (cruise_v2 - start_v2) * self.half_inv_accel;
        let decel_d = (cruise_v2 - end_v2) * self.half_inv_accel;
        let cruise_d = move_d - accel_d - decel_d;
        // Python takes the roots of the squares. The IEEE root of a double's square is the double itself, and no speed
        // is so small that its square underflows, since `run_test` takes one under SNAP as zero.
        let cruise_v = if end_v2 > start_v2 { end_v } else { start_v };
        let segment = Segment {
            print_time: *time,
            accel_t: ramp_time(accel_d, start_v, cruise_v),
            cruise_t: cruise_d / cruise_v,
            decel_t: ramp_time(decel_d, end_v, cruise_v),
            start_pos: start,
            axes_r: [dx * inv_move_d, dy * inv_move_d, dz * inv_move_d],
            start_v,
            cruise_v,
            accel,
            end_pos: target,
        };
        sink(&segment);
        *time = *time + segment.accel_t + segment.cruise_t + segment.decel_t;
        self.commanded = target;
    }

    /// One pass of `run_test`'s loop. Returns whether it crossed a whole hertz.
    fn entry(&mut self, dir: &[f64; 3], entry: [f64; 3], time: &mut f64, sink: &mut impl FnMut(&Segment)) -> bool {
        let [next_t, accel, freq] = entry;
        self.next += 1;
        let t_seg = next_t - self.last_t;
        let last_v = self.last_v;
        let abs_last_v = abs(last_v);
        let last_v2 = last_v * last_v;
        let (v, half_inv_accel, d);
        if abs(accel) < SNAP {
            v = last_v;
            if abs(v) < SNAP {
                // `toolhead.dwell(t_seg)`. Stock skips the whole-hertz check here, so a crossing on a dwell is lost.
                let delay = if t_seg > 0.0 { t_seg } else { 0.0 };
                *time += delay;
                self.last_t = next_t;
                self.last_freq = freq;
                return false;
            }
            half_inv_accel = 0.0;
            d = v * t_seg;
        } else {
            self.accel = abs(accel);
            let mut next_v = last_v + accel * t_seg;
            if abs(next_v) < SNAP {
                next_v = 0.0;
            }
            v = next_v;
            half_inv_accel = 0.5 / accel;
            self.half_inv_accel = abs(half_inv_accel);
            d = (v * v - last_v2) * half_inv_accel;
        }
        let abs_v = abs(v);
        let new_pos = add_scaled(&self.pos, d, dir);
        if v * last_v < 0.0 {
            // A stop, then the move back.
            let d_decel = -last_v2 * half_inv_accel;
            self.move_to(add_scaled(&self.pos, d_decel, dir), abs_last_v, 0.0, time, sink);
            self.move_to(new_pos, 0.0, abs_v, time, sink);
        } else {
            self.move_to(new_pos, abs_last_v, abs_v, time, sink);
        }
        // Half the entries keep the frequency of the one before, and cross no whole hertz.
        let new_hz = freq > self.last_freq && floor(freq) > floor(self.last_freq);
        self.pos = new_pos;
        self.last_t = next_t;
        self.last_v = v;
        self.last_freq = freq;
        new_hz
    }

    /// Decelerates to a stop at `accel`, on in the direction of motion, as `run_test` does after its last entry.
    fn stop(&mut self, dir: &[f64; 3], accel: f64, time: &mut f64, sink: &mut impl FnMut(&Segment)) {
        let last_v = self.last_v;
        if last_v != 0.0 {
            let d_decel = 0.5 * last_v * abs(last_v) / accel;
            let target = add_scaled(&self.pos, d_decel, dir);
            self.accel = accel;
            self.half_inv_accel = 0.5 / accel;
            self.move_to(target, abs(last_v), 0.0, time, sink);
            self.pos = target;
            self.last_v = 0.0;
        }
        self.done = true;
    }

    /// Plans entries from the next one, from `start`, until one crosses a whole hertz, the span reaches
    /// `max_duration`, or the final stop is planned. Returns whether the last entry crossed a whole hertz.
    fn advance(
        &mut self,
        plan: &Plan<'_>,
        start: f64,
        time: &mut f64,
        max_duration: f64,
        sink: &mut impl FnMut(&Segment),
    ) -> bool {
        while !self.done {
            let Some(&entry) = plan.entries.get(self.next as usize) else {
                self.stop(&plan.dir, plan.end_accel, time, sink);
                break;
            };
            if self.entry(&plan.dir, entry, time, sink) {
                return true;
            }
            if *time - start >= max_duration {
                break;
            }
        }
        false
    }

    fn out(&self, end_time: f64, new_hz: bool) -> SweepOut {
        SweepOut {
            end_time,
            end_pos: self.commanded,
            end_v: self.last_v,
            freq: self.last_freq,
            new_hz: i32::from(new_hz),
            done: i32::from(self.done),
        }
    }
}

/// The checked arguments.
struct Plan<'a> {
    entries: &'a [[f64; 3]],
    dir: [f64; 3],
    end_accel: f64,
}

/// The caller's state memory, `vo_sweep_bytes()` bytes aligned to 8.
#[repr(C)]
struct State {
    magic: u64,
    seq: *const f64,
    count: u32,
    dir: [f64; 3],
    end_accel: f64,
    run: Run,
}

impl State {
    /// The plan this state was set up with. Its entries are the caller's, not the state's.
    ///
    /// # Safety
    /// `seq` holds the `count` entries `vo_sweep_init` was given for as long as the result is used.
    unsafe fn plan<'a>(&self) -> Plan<'a> {
        // SAFETY: `vo_sweep_init` checked the pointer and the size, and the caller keeps the entries.
        let values = unsafe { core::slice::from_raw_parts(self.seq, self.count as usize * 3) };
        Plan {
            entries: values.as_chunks::<3>().0,
            dir: self.dir,
            end_accel: self.end_accel,
        }
    }
}

/// The state at `state`, or an error code when it is null, misaligned, or not set up.
///
/// # Safety
/// `state` is null or points to `vo_sweep_bytes()` readable and writable bytes nothing else uses during the call.
unsafe fn state_mut<'a>(state: *mut c_void) -> Result<&'a mut State, i32> {
    let state = state.cast::<State>();
    if state.is_null() || !state.is_aligned() {
        return Err(VO_SWEEP_ERR_POINTER);
    }
    // SAFETY: aligned and readable, and any bits are a valid u64.
    if unsafe { state.cast::<u64>().read() } != MAGIC {
        return Err(VO_SWEEP_ERR_STATE);
    }
    // SAFETY: `vo_sweep_init` wrote a whole State behind the magic.
    Ok(unsafe { &mut *state })
}

/// Checks `args` and plans the whole test. Returns the state to keep and the bounds, or an error code.
///
/// # Safety
/// `args.seq`, when non-null and aligned, holds `args.count * 3` readable doubles.
unsafe fn plan_all(args: &SweepArgs) -> Result<(State, SweepBounds), i32> {
    if args.seq.is_null() || !args.seq.is_aligned() {
        return Err(VO_SWEEP_ERR_POINTER);
    }
    let values = (args.count as usize).checked_mul(3).filter(|&values| {
        values
            .checked_mul(size_of::<f64>())
            .is_some_and(|bytes| bytes <= isize::MAX as usize)
    });
    let values = match values {
        Some(values) if args.count > 0 => values,
        _ => return Err(VO_SWEEP_ERR_COUNT),
    };
    // SAFETY: the caller gives `count * 3` doubles, a size checked to fit.
    let values = unsafe { core::slice::from_raw_parts(args.seq, values) };
    let entries = values.as_chunks::<3>().0;
    let mut last_t = 0.0;
    let mut test_accel: f64 = 0.0;
    for entry in entries {
        if !entry.iter().all(|value| value.is_finite()) || entry[0] < last_t {
            return Err(VO_SWEEP_ERR_SEQ);
        }
        last_t = entry[0];
        test_accel = test_accel.max(entry[1].abs());
    }
    let finite = args.start_pos.iter().chain(&args.dir).all(|value| value.is_finite());
    if !finite || args.dir.iter().all(|&value| value == 0.0) {
        return Err(VO_SWEEP_ERR_GEOMETRY);
    }
    if !(args.end_accel.is_finite() && args.end_accel > 0.0) {
        return Err(VO_SWEEP_ERR_ACCEL);
    }
    let plan = Plan {
        entries,
        dir: args.dir,
        end_accel: args.end_accel,
    };
    // No move can come before the first entry that accelerates sets the toolhead's acceleration, so the final stop's
    // stands in until then.
    let start = Run::new(args.start_pos, args.end_accel);
    let mut run = start;
    let mut bounds = SweepBounds {
        min_pos: args.start_pos,
        max_pos: args.start_pos,
        max_v: 0.0,
        max_accel: 0.0,
        test_accel,
    };
    let mut finite = true;
    let mut sink = |segment: &Segment| {
        finite &= segment.is_finite();
        for ((low, high), &value) in bounds.min_pos.iter_mut().zip(&mut bounds.max_pos).zip(&segment.end_pos) {
            if value < *low {
                *low = value;
            }
            if value > *high {
                *high = value;
            }
        }
        if segment.cruise_v > bounds.max_v {
            bounds.max_v = segment.cruise_v;
        }
        let accelerates = segment.accel_t != 0.0 || segment.decel_t != 0.0;
        if accelerates && segment.accel > bounds.max_accel {
            bounds.max_accel = segment.accel;
        }
    };
    let mut time = 0.0;
    let mut overflow = false;
    while !run.done {
        run.advance(&plan, 0.0, &mut time, f64::INFINITY, &mut sink);
        if !time.is_finite() {
            overflow = true;
            break;
        }
    }
    if overflow || !finite {
        return Err(VO_SWEEP_ERR_RANGE);
    }
    let state = State {
        magic: MAGIC,
        seq: args.seq,
        count: args.count,
        dir: args.dir,
        end_accel: args.end_accel,
        run: start,
    };
    Ok((state, bounds))
}

/// Bytes of caller memory, aligned to 8, a sweep's state needs.
#[unsafe(no_mangle)]
pub extern "C" fn vo_sweep_bytes() -> usize {
    size_of::<State>()
}

/// Checks the test, plans it whole without appending anything, writes its bounds, and sets up `state` to append it
/// from the first entry. Keeps no pointer but `args.seq`. Returns 0, or a negative `VO_SWEEP_ERR_*` code with
/// `bounds` unwritten. A null or misaligned `state` or a short `bytes` leaves the state as it was, and any other
/// refusal leaves it refusing every call until a later `vo_sweep_init` succeeds.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes nothing else uses during the call. `args` and `bounds` are
/// null or valid. `args.seq` is null or holds `args.count * 3` doubles, and stays valid until the sweep is done.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_sweep_init(
    state: *mut c_void,
    bytes: usize,
    args: *const SweepArgs,
    bounds: *mut SweepBounds,
) -> i32 {
    let state = state.cast::<State>();
    if state.is_null() || !state.is_aligned() {
        return VO_SWEEP_ERR_POINTER;
    }
    if bytes < vo_sweep_bytes() {
        return VO_SWEEP_ERR_BYTES;
    }
    // A failed set-up leaves no state a later call could take for a good one.
    // SAFETY: `bytes` writable bytes, aligned as checked.
    unsafe { state.cast::<u64>().write(0) };
    if args.is_null() || !args.is_aligned() || bounds.is_null() || !bounds.is_aligned() {
        return VO_SWEEP_ERR_POINTER;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct whose entries it keeps.
    match unsafe { plan_all(&args.read()) } {
        Ok((value, planned)) => {
            // SAFETY: as above, and `bounds` is valid.
            unsafe {
                state.write(value);
                bounds.write(planned);
            }
            0
        }
        Err(code) => code,
    }
}

/// Appends the next entries' segments to `tq` with `append`, the first starting at `print_time`. Stops after the
/// entry that crosses a whole hertz, once the appended span (dwells included) reaches `max_duration`, or once the
/// final stop is appended, and always after at least one entry unless the sweep is done. A call after the sweep is
/// done appends nothing. Writes `out` and returns 0, or a negative `VO_SWEEP_ERR_*` code with nothing appended.
///
/// # Safety
/// `state` is null or set up by `vo_sweep_init`, whose entries are still valid. `append` is `trapq_append` or acts
/// like it on `tq`. `out` is null or valid.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_sweep_append(
    state: *mut c_void,
    tq: *mut c_void,
    append: Option<TrapqAppendFn>,
    print_time: f64,
    max_duration: f64,
    out: *mut SweepOut,
) -> i32 {
    // SAFETY: the caller gives a state or null.
    let state = match unsafe { state_mut(state) } {
        Ok(state) => state,
        Err(code) => return code,
    };
    let Some(append) = append else {
        return VO_SWEEP_ERR_POINTER;
    };
    if tq.is_null() || out.is_null() || !out.is_aligned() {
        return VO_SWEEP_ERR_POINTER;
    }
    if !print_time.is_finite() || max_duration.is_nan() {
        return VO_SWEEP_ERR_TIME;
    }
    // SAFETY: the caller keeps the entries.
    let plan = unsafe { state.plan() };
    let mut sink = |segment: &Segment| append_segment(append, tq, segment);
    let mut time = print_time;
    let new_hz = state.run.advance(&plan, print_time, &mut time, max_duration, &mut sink);
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    unsafe { out.write(state.run.out(time, new_hz)) };
    0
}

/// Stops the sweep where the last append left it. Appends one deceleration from the velocity there to rest at
/// `accel`, on in the direction of motion and starting at `print_time`, or nothing when the toolhead is at rest.
/// Marks the sweep done, writes `out`, and returns 0, or a negative `VO_SWEEP_ERR_*` code with nothing appended.
///
/// # Safety
/// As for `vo_sweep_append`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_sweep_stop(
    state: *mut c_void,
    tq: *mut c_void,
    append: Option<TrapqAppendFn>,
    print_time: f64,
    accel: f64,
    out: *mut SweepOut,
) -> i32 {
    // SAFETY: the caller gives a state or null.
    let state = match unsafe { state_mut(state) } {
        Ok(state) => state,
        Err(code) => return code,
    };
    let Some(append) = append else {
        return VO_SWEEP_ERR_POINTER;
    };
    if tq.is_null() || out.is_null() || !out.is_aligned() {
        return VO_SWEEP_ERR_POINTER;
    }
    if !print_time.is_finite() {
        return VO_SWEEP_ERR_TIME;
    }
    if !(accel.is_finite() && accel > 0.0) {
        return VO_SWEEP_ERR_ACCEL;
    }
    // A small enough `accel` stops so far away the numbers overflow, so plan it aside first.
    let mut trial = state.run;
    let mut trial_time = print_time;
    let mut finite = true;
    trial.stop(&state.dir, accel, &mut trial_time, &mut |segment: &Segment| {
        finite &= segment.is_finite();
    });
    if !finite || !trial_time.is_finite() {
        return VO_SWEEP_ERR_RANGE;
    }
    let mut time = print_time;
    let mut sink = |segment: &Segment| append_segment(append, tq, segment);
    state.run.stop(&state.dir, accel, &mut time, &mut sink);
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    unsafe { out.write(state.run.out(time, false)) };
    0
}

/// `struct vo_sweep_gen`, a resonance test's parameters as the test generators take them.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct SweepGen {
    pub freq_start: f64,
    pub freq_end: f64,
    pub accel_per_hz: f64,
    pub hz_per_sec: f64,
    /// Ignored when `sweeping_period` is 0, as upstream's generator does.
    pub sweeping_accel: f64,
    /// 0 for the vibrations alone.
    pub sweeping_period: f64,
}

/// The most entries `vo_sweep_generate` makes, 400 MB of doubles. Stock's limits (1 to 300 Hz at 0.1 Hz/s and up) give
/// under 2 million, and the cap keeps a call with bad parameters from running for long.
const MAX_GEN_ENTRIES: u64 = 1 << 24;

/// Calls `f` with each entry of `SweepingVibrationsTestGenerator.gen_test` (Klipper 0.14) for these parameters, in
/// order, with the same doubles, until `f` returns false. Returns false when it stopped early.
fn generate(gen: &SweepGen, mut f: impl FnMut([f64; 3]) -> bool) -> bool {
    let mut accel_fraction = core::f64::consts::SQRT_2 * 0.125;
    let (mut t_rem, sweeping_accel) = if gen.sweeping_period != 0.0 {
        (gen.sweeping_period * accel_fraction, gen.sweeping_accel)
    } else {
        (f64::INFINITY, 0.0)
    };
    accel_fraction += 0.25;
    let mut last_t = 0.0;
    let mut sig = 1.0;
    // `VibrationPulseTestGenerator.gen_test`'s entries, each passed through the sweep as it is made.
    let mut sweep = |next_t: f64, accel: f64, freq: f64| -> bool {
        let mut t_seg = next_t - last_t;
        while t_rem <= t_seg {
            last_t += t_rem;
            if !f([last_t, accel + sweeping_accel * sig, freq]) {
                return false;
            }
            t_seg -= t_rem;
            t_rem = gen.sweeping_period * accel_fraction;
            accel_fraction = 0.5;
            sig = -sig;
        }
        t_rem -= t_seg;
        last_t = next_t;
        f([next_t, accel + sweeping_accel * sig, freq])
    };
    let mut freq = gen.freq_start;
    let mut sign = 1.0;
    let mut time = 0.0;
    while freq <= gen.freq_end + 0.000001 {
        let t_seg = 0.25 / freq;
        let accel = gen.accel_per_hz * freq;
        time += t_seg;
        if !sweep(time, sign * accel, freq) {
            return false;
        }
        time += t_seg;
        if !sweep(time, -sign * accel, freq) {
            return false;
        }
        freq += 2.0 * t_seg * gen.hz_per_sec;
        sign = -sign;
    }
    true
}

/// Writes a resonance test's (time, accel, freq) entries, as `SweepingVibrationsTestGenerator.gen_test` (Klipper
/// 0.14) makes them with the same doubles, into `out`, at most `capacity` of them. Returns how many entries the whole
/// test has, so a call with a null `out` and a `capacity` of 0 counts them. Returns -1 for a null or misaligned
/// `gen`, or an `out` that is null or misaligned with a `capacity` above 0, and -2 for parameters that aren't finite,
/// a `freq_start` or `hz_per_sec` not above 0, a `sweeping_period` below 0, or a test of more than 2^24 entries.
///
/// # Safety
/// `gen` is null or valid. `out` is null or holds `capacity * 3` writable doubles.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_sweep_generate(gen: *const SweepGen, out: *mut f64, capacity: u64) -> i64 {
    if gen.is_null() || !gen.is_aligned() {
        return -1;
    }
    let rows = out.cast::<[f64; 3]>();
    if capacity > 0 && (rows.is_null() || !rows.is_aligned()) {
        return -1;
    }
    // SAFETY: checked non-null and aligned, and the caller gives a valid struct.
    let gen = unsafe { gen.read() };
    let values = [
        gen.freq_start,
        gen.freq_end,
        gen.accel_per_hz,
        gen.hz_per_sec,
        gen.sweeping_accel,
        gen.sweeping_period,
    ];
    if !values.iter().all(|value| value.is_finite())
        || gen.freq_start <= 0.0
        || gen.hz_per_sec <= 0.0
        || gen.sweeping_period < 0.0
    {
        return -2;
    }
    let capacity = capacity.min(MAX_GEN_ENTRIES);
    let mut count: u64 = 0;
    let finished = generate(&gen, |entry| {
        if count >= MAX_GEN_ENTRIES {
            return false;
        }
        if count < capacity {
            // SAFETY: the caller gives `capacity` rows at `out`, aligned as checked.
            unsafe { rows.add(count as usize).write(entry) };
        }
        count += 1;
        true
    });
    if !finished {
        return -2;
    }
    count as i64
}

fn append_segment(append: TrapqAppendFn, tq: *mut c_void, segment: &Segment) {
    let [x, y, z] = segment.start_pos;
    let [rx, ry, rz] = segment.axes_r;
    // SAFETY: the caller of the exported function gives a trapq and its append function.
    unsafe {
        append(
            tq,
            segment.print_time,
            segment.accel_t,
            segment.cruise_t,
            segment.decel_t,
            x,
            y,
            z,
            rx,
            ry,
            rz,
            segment.start_v,
            segment.cruise_v,
            segment.accel,
        );
    }
}

#[cfg(test)]
mod tests;
