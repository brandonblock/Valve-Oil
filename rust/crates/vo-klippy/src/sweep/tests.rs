//! The sweep planner against `run_test`'s loop and the toolhead's arithmetic.

use super::*;
use crate::tests::Rng;

/// One `trapq_append` call as the trapq got it.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Seg {
    print_time: f64,
    accel_t: f64,
    cruise_t: f64,
    decel_t: f64,
    start_pos: [f64; 3],
    axes_r: [f64; 3],
    start_v: f64,
    cruise_v: f64,
    accel: f64,
}

impl Seg {
    /// As `_process_lookahead` adds it up.
    fn end_time(&self) -> f64 {
        self.print_time + self.accel_t + self.cruise_t + self.decel_t
    }

    /// The distance the trapq moves, as trapq.c's `move_get_distance` sums its three parts.
    fn length(&self) -> f64 {
        (self.start_v + 0.5 * self.accel * self.accel_t) * self.accel_t
            + self.cruise_v * self.cruise_t
            + (self.cruise_v - 0.5 * self.accel * self.decel_t) * self.decel_t
    }

    fn end_pos(&self) -> [f64; 3] {
        let length = self.length();
        [0, 1, 2].map(|i| self.start_pos[i] + self.axes_r[i] * length)
    }

    fn end_speed(&self) -> f64 {
        self.cruise_v - self.accel * self.decel_t
    }
}

#[allow(clippy::too_many_arguments)]
unsafe extern "C" fn record(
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
) {
    let segs = unsafe { &mut *tq.cast::<Vec<Seg>>() };
    segs.push(Seg {
        print_time,
        accel_t,
        cruise_t,
        decel_t,
        start_pos: [start_pos_x, start_pos_y, start_pos_z],
        axes_r: [axes_r_x, axes_r_y, axes_r_z],
        start_v,
        cruise_v,
        accel,
    });
}

const X_DIR: [f64; 3] = [1.0, 0.0, 0.0];
const START: [f64; 3] = [150.0, 150.0, 20.0];

/// A sweep's state and entries, as Klippy would hold them.
struct Sweep {
    mem: Vec<u64>,
    _seq: Vec<f64>,
    bounds: SweepBounds,
}

impl Sweep {
    fn try_new(seq: &[[f64; 3]], start: [f64; 3], dir: [f64; 3], end_accel: f64) -> Result<Self, i32> {
        let seq: Vec<f64> = seq.iter().flatten().copied().collect();
        let mut mem = vec![0u64; vo_sweep_bytes().div_ceil(8)];
        let args = SweepArgs {
            seq: seq.as_ptr(),
            count: (seq.len() / 3) as u32,
            start_pos: start,
            dir,
            end_accel,
        };
        let mut bounds = SweepBounds::default();
        let status = unsafe { vo_sweep_init(mem.as_mut_ptr().cast(), mem.len() * 8, &args, &mut bounds) };
        if status != 0 {
            return Err(status);
        }
        Ok(Self { mem, _seq: seq, bounds })
    }

    fn new(seq: &[[f64; 3]], start: [f64; 3], dir: [f64; 3], end_accel: f64) -> Self {
        Self::try_new(seq, start, dir, end_accel).expect("vo_sweep_init")
    }

    fn state(&mut self) -> *mut c_void {
        self.mem.as_mut_ptr().cast()
    }

    fn append(&mut self, print_time: f64, max_duration: f64) -> (SweepOut, Vec<Seg>) {
        let mut segs: Vec<Seg> = Vec::new();
        let mut out = SweepOut::default();
        let tq = (&mut segs as *mut Vec<Seg>).cast();
        let status = unsafe { vo_sweep_append(self.state(), tq, Some(record), print_time, max_duration, &mut out) };
        assert_eq!(status, 0);
        (out, segs)
    }

    fn stop(&mut self, print_time: f64, accel: f64) -> (SweepOut, Vec<Seg>) {
        let mut segs: Vec<Seg> = Vec::new();
        let mut out = SweepOut::default();
        let tq = (&mut segs as *mut Vec<Seg>).cast();
        let status = unsafe { vo_sweep_stop(self.state(), tq, Some(record), print_time, accel, &mut out) };
        assert_eq!(status, 0);
        (out, segs)
    }

    /// Appends everything in calls of `max_duration`, each starting where the last ended.
    fn run(&mut self, print_time: f64, max_duration: f64) -> (Vec<SweepOut>, Vec<Seg>) {
        let mut outs = Vec::new();
        let mut segs = Vec::new();
        let mut time = print_time;
        loop {
            let (out, mut chunk) = self.append(time, max_duration);
            segs.append(&mut chunk);
            time = out.end_time;
            outs.push(out);
            if out.done != 0 {
                return (outs, segs);
            }
            assert!(outs.len() < 1_000_000, "the sweep never finished");
        }
    }
}

fn assert_close(got: f64, want: f64, tolerance: f64, what: &str) {
    assert!((got - want).abs() <= tolerance, "{what}: {got} against {want}");
}

fn assert_close3(got: [f64; 3], want: [f64; 3], tolerance: f64, what: &str) {
    for i in 0..3 {
        assert_close(got[i], want[i], tolerance, what);
    }
}

fn scale(dir: [f64; 3], by: f64) -> [f64; 3] {
    dir.map(|value| value * by)
}

/// Checks that each segment runs along `dir` and starts where, when, and as fast as the one before ended, or at rest
/// after a dwell.
///
/// Velocity is compared along `dir`. A move of a few nanometres takes its direction from positions that round at
/// 1e-14 mm, as the toolhead's does, so its `axes_r` is off the test's direction by far more than its speed is off.
fn check_continuity(start: [f64; 3], dir: [f64; 3], segs: &[Seg], done: bool) {
    let mut pos = start;
    let mut vel = 0.0;
    let mut end_time = None;
    for (index, seg) in segs.iter().enumerate() {
        let what = format!("segment {index}");
        assert_close3(seg.start_pos, pos, 1e-9, &what);
        let along: f64 = (0..3).map(|i| seg.axes_r[i] * dir[i]).sum();
        assert!(
            (along.abs() - 1.0).abs() < 1e-3,
            "{what} runs off the test's direction: {seg:?}"
        );
        let sign = along.signum();
        let tolerance = 1e-9 * seg.cruise_v.max(1.0);
        match end_time {
            Some(time) if seg.print_time == time => assert_close(sign * seg.start_v, vel, tolerance, &what),
            Some(time) => {
                assert!(seg.print_time > time, "{what} starts before the last ended");
                assert_close(vel, 0.0, 1e-9, &what);
                assert_eq!(seg.start_v, 0.0, "{what} starts moving after a dwell");
            }
            None => assert_eq!(seg.start_v, 0.0, "{what} starts moving"),
        }
        assert!(seg.accel_t >= 0.0 && seg.decel_t >= 0.0, "{what}: {seg:?}");
        assert!(seg.cruise_t > -1e-12, "{what}: {seg:?}");
        pos = seg.end_pos();
        vel = sign * seg.end_speed();
        end_time = Some(seg.end_time());
    }
    if done {
        assert_close(vel, 0.0, 1e-9, "the end");
    }
}

/// `VibrationPulseTestGenerator.gen_test`.
fn pulse_seq(freq_start: f64, freq_end: f64, accel_per_hz: f64, hz_per_sec: f64) -> Vec<[f64; 3]> {
    let mut freq = freq_start;
    let mut res = Vec::new();
    let mut sign = 1.0;
    let mut time = 0.0;
    while freq <= freq_end + 0.000001 {
        let t_seg = 0.25 / freq;
        let accel = accel_per_hz * freq;
        time += t_seg;
        res.push([time, sign * accel, freq]);
        time += t_seg;
        res.push([time, -sign * accel, freq]);
        freq += 2.0 * t_seg * hz_per_sec;
        sign = -sign;
    }
    res
}

/// `SweepingVibrationsTestGenerator.gen_test`.
fn sweeping_seq(
    freq_start: f64,
    freq_end: f64,
    accel_per_hz: f64,
    sweeping_accel: f64,
    sweeping_period: f64,
) -> Vec<[f64; 3]> {
    let test_seq = pulse_seq(freq_start, freq_end, accel_per_hz, 1.0);
    let mut accel_fraction = 2.0f64.sqrt() * 0.125;
    let (mut t_rem, sweeping_accel) = if sweeping_period != 0.0 {
        (sweeping_period * accel_fraction, sweeping_accel)
    } else {
        (f64::INFINITY, 0.0)
    };
    let mut res = Vec::new();
    let mut last_t = 0.0;
    let mut sig = 1.0;
    accel_fraction += 0.25;
    for [next_t, accel, freq] in test_seq {
        let mut t_seg = next_t - last_t;
        while t_rem <= t_seg {
            last_t += t_rem;
            res.push([last_t, accel + sweeping_accel * sig, freq]);
            t_seg -= t_rem;
            t_rem = sweeping_period * accel_fraction;
            accel_fraction = 0.5;
            sig = -sig;
        }
        t_rem -= t_seg;
        res.push([next_t, accel + sweeping_accel * sig, freq]);
        last_t = next_t;
    }
    res
}

/// What `run_test` leaves after one entry.
#[derive(Debug)]
struct RefEntry {
    pos: [f64; 3],
    v: f64,
    /// Ideal time since the start, from the entry's speeds and acceleration.
    time: f64,
    new_hz: bool,
    freq: f64,
}

/// `run_test`'s loop written out plainly, with the time each entry's motion takes at its acceleration. Returns the
/// entries and the final stop's position and time.
fn reference(seq: &[[f64; 3]], start: [f64; 3], dir: [f64; 3], end_accel: f64) -> (Vec<RefEntry>, [f64; 3], f64) {
    let [mut x, mut y, mut z] = start;
    let (mut last_v, mut last_t, mut last_freq, mut time) = (0.0f64, 0.0f64, 0.0f64, 0.0f64);
    let mut entries = Vec::new();
    for &[next_t, accel, freq] in seq {
        let t_seg = next_t - last_t;
        let (v, d, dt);
        if accel.abs() < 0.000001 {
            v = last_v;
            if v.abs() < 0.000001 {
                time += t_seg;
                entries.push(RefEntry {
                    pos: [x, y, z],
                    v,
                    time,
                    new_hz: false,
                    freq,
                });
                last_t = next_t;
                last_freq = freq;
                continue;
            }
            d = v * t_seg;
            dt = d.abs() / v.abs();
        } else {
            let mut nv = last_v + accel * t_seg;
            if nv.abs() < 0.000001 {
                nv = 0.0;
            }
            v = nv;
            d = (v * v - last_v * last_v) * (0.5 / accel);
            dt = if v * last_v < 0.0 {
                (last_v.abs() + v.abs()) / accel.abs()
            } else {
                (v.abs() - last_v.abs()).abs() / accel.abs()
            };
        }
        time += dt;
        x += d * dir[0];
        y += d * dir[1];
        z += d * dir[2];
        entries.push(RefEntry {
            pos: [x, y, z],
            v,
            time,
            new_hz: freq.floor() > last_freq.floor(),
            freq,
        });
        last_t = next_t;
        last_v = v;
        last_freq = freq;
    }
    if last_v != 0.0 {
        let d = 0.5 * last_v * last_v.abs() / end_accel;
        x += d * dir[0];
        y += d * dir[1];
        z += d * dir[2];
        time += last_v.abs() / end_accel;
    }
    (entries, [x, y, z], time)
}

/// Bounds from the segments a run appended and the positions it ended its calls at, and the entries' largest |accel|.
fn bounds_of(seq: &[[f64; 3]], start: [f64; 3], outs: &[SweepOut], segs: &[Seg]) -> SweepBounds {
    let mut bounds = SweepBounds {
        min_pos: start,
        max_pos: start,
        max_v: 0.0,
        max_accel: 0.0,
        test_accel: seq.iter().map(|entry| entry[1].abs()).fold(0.0, f64::max),
    };
    let positions = segs
        .iter()
        .map(|seg| seg.start_pos)
        .chain(outs.iter().map(|out| out.end_pos));
    for pos in positions {
        bounds.min_pos = [0, 1, 2].map(|i| bounds.min_pos[i].min(pos[i]));
        bounds.max_pos = [0, 1, 2].map(|i| bounds.max_pos[i].max(pos[i]));
    }
    for seg in segs {
        bounds.max_v = bounds.max_v.max(seg.cruise_v);
        if seg.accel_t != 0.0 || seg.decel_t != 0.0 {
            bounds.max_accel = bounds.max_accel.max(seg.accel);
        }
    }
    bounds
}

#[test]
fn sqrt_is_ieee() {
    let mut rng = Rng(0x5eed_1234_abcd_ef01);
    let mut values = vec![
        f64::MIN_POSITIVE,
        f64::MIN_POSITIVE / 3.0,
        f64::from_bits(1),
        f64::from_bits(0x000f_ffff_ffff_ffff),
        f64::MAX,
        1.0,
        2.0,
        4.0,
        0.25,
        1e-12,
        10_000.0,
        0.0,
        f64::INFINITY,
    ];
    for _ in 0..200_000 {
        values.push(f64::from_bits(rng.next_u64() >> 1));
        let n = (rng.next_u64() >> 11) as f64;
        values.push(n * n);
        values.push(rng.within(1000.0) * rng.within(1000.0));
    }
    for value in values {
        let value = value.abs();
        if value.is_nan() {
            continue;
        }
        assert_eq!(
            sqrt_soft(value).to_bits(),
            value.sqrt().to_bits(),
            "sqrt_soft({value:e})"
        );
        assert_eq!(sqrt(value).to_bits(), value.sqrt().to_bits(), "sqrt({value:e})");
    }
    assert!(sqrt_soft(-1.0).is_nan());
    assert!(sqrt_soft(f64::NAN).is_nan());
}

#[test]
fn the_root_of_a_speeds_square_is_the_speed() {
    let mut rng = Rng(0x0ddb_a115_eed5_1234);
    for _ in 0..200_000 {
        for scale in [1e-3, 1.0, 1e3, 1e100] {
            let speed = rng.within(scale).abs().max(SNAP);
            assert_eq!(sqrt(speed * speed).to_bits(), speed.to_bits(), "{speed:e}");
        }
    }
}

#[test]
fn floor_and_abs_are_pythons() {
    let mut rng = Rng(7);
    let mut values = vec![
        -0.5,
        0.5,
        -0.0,
        0.0,
        5.0,
        -5.0,
        4.999_999_999_999_999,
        1e300,
        -1e300,
        4_503_599_627_370_495.5,
    ];
    for _ in 0..10_000 {
        values.push(rng.within(300.0));
    }
    for value in values {
        assert_eq!(floor(value), value.floor(), "floor({value})");
        assert_eq!(abs(value).to_bits(), value.abs().to_bits(), "abs({value})");
    }
}

#[test]
fn structs_match_the_c_layout() {
    use core::mem::offset_of;
    assert_eq!(offset_of!(SweepArgs, seq), 0);
    assert_eq!(offset_of!(SweepArgs, count), 8);
    assert_eq!(offset_of!(SweepArgs, start_pos), 16);
    assert_eq!(offset_of!(SweepArgs, dir), 40);
    assert_eq!(offset_of!(SweepArgs, end_accel), 64);
    assert_eq!(size_of::<SweepArgs>(), 72);
    assert_eq!(offset_of!(SweepBounds, min_pos), 0);
    assert_eq!(offset_of!(SweepBounds, max_pos), 24);
    assert_eq!(offset_of!(SweepBounds, max_v), 48);
    assert_eq!(offset_of!(SweepBounds, max_accel), 56);
    assert_eq!(offset_of!(SweepBounds, test_accel), 64);
    assert_eq!(size_of::<SweepBounds>(), 72);
    assert_eq!(offset_of!(SweepOut, end_time), 0);
    assert_eq!(offset_of!(SweepOut, end_pos), 8);
    assert_eq!(offset_of!(SweepOut, end_v), 32);
    assert_eq!(offset_of!(SweepOut, freq), 40);
    assert_eq!(offset_of!(SweepOut, new_hz), 48);
    assert_eq!(offset_of!(SweepOut, done), 52);
    assert_eq!(size_of::<SweepOut>(), 56);
}

#[test]
fn state_size_is_whole_words() {
    assert!(vo_sweep_bytes() > 0);
    assert_eq!(vo_sweep_bytes() % 8, 0);
}

#[test]
fn accelerates_then_stops_at_the_end_accel() {
    let seq = [[0.1, 1000.0, 5.0]];
    let mut sweep = Sweep::new(&seq, START, X_DIR, 5000.0);
    let (out, segs) = sweep.append(10.0, f64::INFINITY);
    assert_eq!((out.new_hz, out.done, out.freq), (1, 0, 5.0));
    assert_eq!(out.end_v, 100.0);
    assert_eq!(out.end_pos, [155.0, 150.0, 20.0]);
    assert_eq!(segs.len(), 1);
    let seg = segs[0];
    assert_eq!((seg.print_time, seg.start_pos, seg.axes_r), (10.0, START, X_DIR));
    assert_eq!((seg.start_v, seg.cruise_v, seg.accel), (0.0, 100.0, 1000.0));
    assert_close(seg.accel_t, 0.1, 1e-15, "accel_t");
    assert_eq!(seg.decel_t, 0.0);
    assert_close(seg.cruise_t, 0.0, 1e-15, "cruise_t");
    assert_eq!(out.end_time, seg.end_time());

    let (end, segs) = sweep.append(out.end_time, f64::INFINITY);
    assert_eq!((end.new_hz, end.done, end.end_v, end.freq), (0, 1, 0.0, 5.0));
    // `.5 * last_v * abs(last_v) / old_max_accel` past the last entry.
    assert_eq!(end.end_pos, [156.0, 150.0, 20.0]);
    assert_eq!(segs.len(), 1);
    let seg = segs[0];
    assert_eq!((seg.print_time, seg.start_pos), (out.end_time, out.end_pos));
    assert_eq!(
        (seg.start_v, seg.cruise_v, seg.accel, seg.accel_t),
        (100.0, 100.0, 5000.0, 0.0)
    );
    assert_close(seg.decel_t, 0.02, 1e-15, "decel_t");
    assert_eq!(end.end_time, seg.end_time());

    let (after, segs) = sweep.append(42.0, f64::INFINITY);
    assert!(segs.is_empty());
    assert_eq!(
        (after.done, after.new_hz, after.end_time, after.end_pos),
        (1, 0, 42.0, end.end_pos)
    );

    assert_eq!(sweep.bounds.min_pos, START);
    assert_eq!(sweep.bounds.max_pos, [156.0, 150.0, 20.0]);
    assert_eq!((sweep.bounds.max_v, sweep.bounds.max_accel), (100.0, 5000.0));
    // The entries' own, without the final stop's.
    assert_eq!(sweep.bounds.test_accel, 1000.0);
}

#[test]
fn dwells_pass_time_without_moving_or_marking_a_hertz() {
    let seq = [
        [0.5, 0.0, 5.5],
        // An acceleration below the threshold, at rest, is a dwell too.
        [1.0, 0.000_000_5, 6.5],
        [1.2, 500.0, 7.0],
    ];
    let mut sweep = Sweep::new(&seq, START, X_DIR, 5000.0);
    let (out, segs) = sweep.append(2.0, 0.0);
    assert!(segs.is_empty());
    assert_eq!((out.end_time, out.freq, out.new_hz, out.end_v), (2.5, 5.5, 0, 0.0));
    assert_eq!(out.end_pos, START);
    let (out, segs) = sweep.append(out.end_time, 0.0);
    assert!(segs.is_empty());
    assert_eq!((out.end_time, out.freq, out.new_hz), (3.0, 6.5, 0));
    let (out, segs) = sweep.append(out.end_time, 0.0);
    assert_eq!(segs.len(), 1);
    assert_eq!((segs[0].print_time, segs[0].start_v, segs[0].accel), (3.0, 0.0, 500.0));
    assert_close(segs[0].accel_t, 0.2, 1e-15, "accel_t");
    assert_eq!((out.freq, out.new_hz), (7.0, 1));

    // Without a time limit, the dwells don't end the call and the hertz does.
    let mut sweep = Sweep::new(&seq, START, X_DIR, 5000.0);
    let (out, segs) = sweep.append(2.0, f64::INFINITY);
    assert_eq!(segs.len(), 1);
    assert_eq!(segs[0].print_time, 3.0);
    assert_eq!((out.freq, out.new_hz), (7.0, 1));
}

#[test]
fn small_accelerations_cruise_and_small_speeds_stop() {
    let seq = [
        [0.1, 1000.0, 1.0],
        [0.3, 0.000_000_5, 1.0],
        [0.4, -1000.0, 1.0],
        [0.5, 0.0, 1.0],
    ];
    let mut sweep = Sweep::new(&seq, START, X_DIR, 5000.0);
    let (outs, segs) = sweep.run(0.0, 0.0);
    assert_eq!(segs.len(), 3);
    // The second entry cruises at the speed it starts with, at the acceleration the toolhead was left with.
    let cruise = segs[1];
    assert_eq!((cruise.accel_t, cruise.decel_t), (0.0, 0.0));
    assert_eq!((cruise.start_v, cruise.cruise_v, cruise.accel), (100.0, 100.0, 1000.0));
    assert_close(cruise.cruise_t, 0.2, 1e-14, "cruise_t");
    // 100 - 1000 * (0.4 - 0.3) is -2.8e-14, which snaps to rest.
    assert_eq!(outs[2].end_v, 0.0);
    assert_eq!(segs[2].start_v, 100.0);
    assert_close(segs[2].end_speed(), 0.0, 1e-12, "end speed");
    // The last entry is then a dwell, and a sweep at rest gets no final stop.
    assert_eq!(outs[3].end_time, segs[2].end_time() + (0.5 - 0.4));
    assert_eq!(outs.len(), 5);
    assert_eq!((outs[4].done, outs[4].end_time), (1, outs[3].end_time));
    check_continuity(START, X_DIR, &segs, true);

    // A speed under 1e-6 after accelerating is rest, so the entry moves nowhere.
    let mut sweep = Sweep::new(&[[0.000_000_5, 1.0, 1.0]], START, X_DIR, 5000.0);
    let (outs, segs) = sweep.run(0.0, 0.0);
    assert!(segs.is_empty());
    assert_eq!(outs[0].end_v, 0.0);
    assert_eq!(outs[0].end_pos, START);
}

#[test]
fn a_direction_change_is_a_stop_and_a_move_back() {
    let dir = [0.6, 0.8, 0.0];
    // Times and accelerations a double holds exactly: 128 mm/s, then back to -128 mm/s.
    let seq = [[0.125, 1024.0, 1.0], [0.375, -1024.0, 1.0]];
    let mut sweep = Sweep::new(&seq, START, dir, 2048.0);
    let (first, segs) = sweep.append(0.0, 0.0);
    assert_eq!(segs.len(), 1);
    let (second, segs) = sweep.append(first.end_time, 0.0);
    assert_eq!(segs.len(), 2, "one entry, two segments");
    let (stop, back) = (segs[0], segs[1]);
    // To a stop 8 mm further on, then back from rest.
    assert_eq!(first.end_pos, add_scaled(&START, 8.0, &dir));
    assert_eq!(stop.start_pos, first.end_pos);
    assert_eq!(
        (stop.start_v, stop.cruise_v, stop.accel_t, stop.accel),
        (128.0, 128.0, 0.0, 1024.0)
    );
    assert_close3(stop.axes_r, dir, 1e-15, "axes_r");
    assert_close(stop.decel_t, 0.125, 1e-14, "decel_t");
    let turn = add_scaled(&first.end_pos, 8.0, &dir);
    assert_close3(stop.end_pos(), turn, 1e-12, "turn");
    assert_close(stop.end_speed(), 0.0, 1e-12, "turn speed");
    assert_eq!(back.start_pos, turn);
    assert_eq!(back.print_time, stop.end_time());
    assert_eq!((back.start_v, back.cruise_v, back.decel_t), (0.0, 128.0, 0.0));
    assert_close3(back.axes_r, scale(dir, -1.0), 1e-15, "axes_r");
    assert_close(back.accel_t, 0.125, 1e-14, "accel_t");
    assert_close3(back.end_pos(), first.end_pos, 1e-12, "back");
    assert_eq!((second.end_v, second.new_hz), (-128.0, 0));
    assert_eq!(second.end_pos, add_scaled(&first.end_pos, 0.0, &dir));
    check_continuity(START, dir, &[segs_first(&seq, dir), vec![stop, back]].concat(), false);

    // The final stop goes on backwards, .5 * -128 * 128 / 2048.
    let (end, segs) = sweep.append(second.end_time, 0.0);
    assert_eq!(segs.len(), 1);
    assert_close3(segs[0].axes_r, scale(dir, -1.0), 1e-12, "axes_r");
    assert_eq!((segs[0].accel, segs[0].start_v), (2048.0, 128.0));
    assert_eq!(end.end_pos, add_scaled(&second.end_pos, -4.0, &dir));
    assert_eq!((end.done, end.end_v), (1, 0.0));
}

/// The first entry's segment, from a sweep of its own.
fn segs_first(seq: &[[f64; 3]], dir: [f64; 3]) -> Vec<Seg> {
    Sweep::new(seq, START, dir, 2048.0).append(0.0, 0.0).1
}

#[test]
fn a_move_too_short_for_the_toolhead_is_dropped() {
    let seq = [[0.1, 1000.0, 1.0], [0.1 + 5e-12, 0.0, 1.0], [0.2, -1000.0, 1.0]];
    let mut sweep = Sweep::new(&seq, START, X_DIR, 5000.0);
    let (first, segs) = sweep.append(0.0, 0.0);
    assert_eq!(segs.len(), 1);
    // 5e-10 mm at 100 mm/s is too short for the toolhead, which keeps its position, and no time passes.
    let (second, segs) = sweep.append(first.end_time, 0.0);
    assert!(segs.is_empty());
    assert_eq!(
        (second.end_pos, second.end_time, second.end_v),
        (first.end_pos, first.end_time, 100.0)
    );
    // The next move starts where the toolhead is and goes to where run_test's position is.
    let (third, segs) = sweep.append(second.end_time, 0.0);
    assert_eq!(segs.len(), 1);
    assert_eq!(segs[0].start_pos, first.end_pos);
    let target = 155.0 + 100.0 * (0.1 + 5e-12 - 0.1);
    assert_close(third.end_pos[0], target + 5.0, 1e-12, "end");
    assert_close(segs[0].end_pos()[0], third.end_pos[0], 1e-12, "trapq end");
}

#[test]
fn a_realistic_sweep_matches_run_test() {
    let seq = sweeping_seq(5.0, 40.0, 150.0, 400.0, 1.2);
    for dir in [X_DIR, [1.0 / 2.0f64.sqrt(), 1.0 / 2.0f64.sqrt(), 0.0], [0.0, 0.0, 1.0]] {
        let end_accel = 10_000.0;
        let (want, want_end, want_time) = reference(&seq, START, dir, end_accel);
        let mut sweep = Sweep::new(&seq, START, dir, end_accel);
        let (outs, segs) = sweep.run(0.0, 0.0);
        assert_eq!(outs.len(), seq.len() + 1, "an entry per call, then the final stop");
        let mut splits = 0;
        for (index, ((out, want), entry)) in outs.iter().zip(&want).zip(&seq).enumerate() {
            let what = format!("entry {index}");
            assert_close3(out.end_pos, want.pos, 1e-9, &what);
            assert_eq!(out.end_v.to_bits(), want.v.to_bits(), "{what}");
            assert_eq!((out.new_hz != 0, out.freq), (want.new_hz, want.freq), "{what}");
            assert!(
                (out.end_time - want.time).abs() <= 1e-9 * want.time,
                "{what}: {} against {}",
                out.end_time,
                want.time
            );
            // Stock's schedule, give or take the snaps to rest.
            assert_close(out.end_time, entry[0], 1e-6, &what);
            if index > 0 && outs[index - 1].end_v * out.end_v < 0.0 {
                splits += 1;
            }
        }
        assert!(splits > 100, "the sweep reverses with the acceleration: {splits}");
        let end = outs.last().unwrap();
        assert_eq!(end.done, 1);
        assert_close3(end.end_pos, want_end, 1e-9, "final stop");
        assert!((end.end_time - want_time).abs() <= 1e-9 * want_time);
        check_continuity(START, dir, &segs, true);
        assert_eq!(bounds_of(&seq, START, &outs, &segs), sweep.bounds);
    }
}

#[test]
fn calls_stop_at_each_whole_hertz() {
    let seq = sweeping_seq(5.0, 40.0, 150.0, 400.0, 1.2);
    let (want, _, _) = reference(&seq, START, X_DIR, 10_000.0);
    let want_hz: Vec<f64> = want
        .iter()
        .filter(|entry| entry.new_hz)
        .map(|entry| entry.freq)
        .collect();
    assert!(want_hz.len() >= 35, "{want_hz:?}");
    let mut sweep = Sweep::new(&seq, START, X_DIR, 10_000.0);
    let (outs, _) = sweep.run(0.0, f64::INFINITY);
    let (last, marks) = outs.split_last().unwrap();
    assert!(marks.iter().all(|out| out.new_hz == 1 && out.done == 0));
    assert_eq!(marks.iter().map(|out| out.freq).collect::<Vec<_>>(), want_hz);
    assert_eq!((last.new_hz, last.done), (0, 1));
}

#[test]
fn chunks_append_the_same_segments() {
    let seq = sweeping_seq(5.0, 135.0, 75.0, 400.0, 1.2);
    let base = 1234.5;
    let mut one = Sweep::new(&seq, START, X_DIR, 7000.0);
    let (entries, want) = one.run(base, 0.0);
    let entry_ends: Vec<f64> = entries.iter().map(|out| out.end_time).collect();
    for max_duration in [f64::INFINITY, 0.05, 0.3, -1.0] {
        let mut sweep = Sweep::new(&seq, START, X_DIR, 7000.0);
        let (outs, segs) = sweep.run(base, max_duration);
        assert_eq!(segs, want, "max_duration {max_duration}");
        let mut start = base;
        for out in &outs {
            // A call ends only where an entry ends, and only for a hertz, the end, or once the span is reached.
            let at = entry_ends.partition_point(|&end| end < out.end_time);
            assert_eq!(entry_ends[at], out.end_time);
            if out.new_hz == 0 && out.done == 0 {
                assert!(out.end_time - start >= max_duration);
            }
            if at > 0 && entry_ends[at - 1] > start {
                assert!(entry_ends[at - 1] - start < max_duration, "a call ran past its span");
            }
            start = out.end_time;
        }
    }
}

#[test]
fn bounds_cover_the_whole_plan() {
    let seq = sweeping_seq(5.0, 135.0, 75.0, 400.0, 1.2);
    let dir = [0.6, 0.0, 0.8];
    let mut sweep = Sweep::new(&seq, START, dir, 7000.0);
    let (outs, segs) = sweep.run(0.0, 0.1);
    assert_eq!(bounds_of(&seq, START, &outs, &segs), sweep.bounds);
    let max_accel = seq.iter().map(|entry| entry[1].abs()).fold(7000.0f64, f64::max);
    assert_eq!(sweep.bounds.max_accel, max_accel);
    // Every speed the reference reaches.
    let (want, _, _) = reference(&seq, START, dir, 7000.0);
    let max_v = want.iter().map(|entry| entry.v.abs()).fold(0.0, f64::max);
    assert_eq!(sweep.bounds.max_v, max_v);
    check_continuity(START, dir, &segs, true);
}

#[test]
fn stop_decelerates_from_where_the_last_call_left_off() {
    let seq = sweeping_seq(5.0, 40.0, 150.0, 400.0, 1.2);
    let dir = [0.0, 1.0, 0.0];
    let mut sweep = Sweep::new(&seq, START, dir, 10_000.0);
    let (outs, mut segs) = sweep.run_until(|out| out.end_v.abs() > 10.0);
    let last = *outs.last().unwrap();
    let (out, mut stop) = sweep.stop(last.end_time + 0.5, 3000.0);
    assert_eq!(stop.len(), 1);
    let seg = stop[0];
    assert_eq!((seg.print_time, seg.start_pos), (last.end_time + 0.5, last.end_pos));
    assert_eq!(
        (seg.start_v, seg.cruise_v, seg.accel, seg.accel_t),
        (last.end_v.abs(), last.end_v.abs(), 3000.0, 0.0)
    );
    assert_close3(seg.axes_r, scale(dir, last.end_v.signum()), 1e-15, "axes_r");
    assert_close(seg.decel_t, last.end_v.abs() / 3000.0, 1e-12, "decel_t");
    assert_close(seg.end_speed(), 0.0, 1e-9, "end speed");
    let d = 0.5 * last.end_v * last.end_v.abs() / 3000.0;
    assert_close3(out.end_pos, add_scaled(&last.end_pos, d, &dir), 1e-12, "end");
    assert_eq!(
        (out.done, out.end_v, out.new_hz, out.end_time),
        (1, 0.0, 0, seg.end_time())
    );
    let (after, more) = sweep.append(out.end_time, f64::INFINITY);
    assert!(more.is_empty());
    assert_eq!((after.done, after.end_pos), (1, out.end_pos));
    let (again, more) = sweep.stop(out.end_time, 3000.0);
    assert!(more.is_empty());
    assert_eq!((again.done, again.end_pos), (1, out.end_pos));
    segs.append(&mut stop);
    // The stop starts half a second later, which reads as a dwell only at rest.
    segs.last_mut().unwrap().print_time = last.end_time;
    check_continuity(START, dir, &segs, true);

    // At rest a stop appends nothing.
    let mut sweep = Sweep::new(&seq, START, dir, 10_000.0);
    let (out, segs) = sweep.stop(3.0, 3000.0);
    assert!(segs.is_empty());
    assert_eq!((out.done, out.end_time, out.end_pos, out.end_v), (1, 3.0, START, 0.0));
}

impl Sweep {
    /// Appends an entry at a time from 0 until `until` holds for a call's result.
    fn run_until(&mut self, until: impl Fn(&SweepOut) -> bool) -> (Vec<SweepOut>, Vec<Seg>) {
        let mut outs = Vec::new();
        let mut segs = Vec::new();
        let mut time = 0.0;
        loop {
            let (out, mut chunk) = self.append(time, 0.0);
            segs.append(&mut chunk);
            time = out.end_time;
            outs.push(out);
            if until(&out) || out.done != 0 {
                return (outs, segs);
            }
        }
    }
}

#[test]
fn init_refuses_bad_arguments() {
    let good = [[0.1, 1000.0, 5.0], [0.2, -1000.0, 5.0]];
    let try_seq = |seq: &[[f64; 3]]| Sweep::try_new(seq, START, X_DIR, 5000.0).err();
    assert_eq!(try_seq(&good), None);
    assert_eq!(try_seq(&[]), Some(VO_SWEEP_ERR_COUNT));
    assert_eq!(try_seq(&[[f64::NAN, 1.0, 1.0]]), Some(VO_SWEEP_ERR_SEQ));
    assert_eq!(try_seq(&[[0.1, f64::INFINITY, 1.0]]), Some(VO_SWEEP_ERR_SEQ));
    assert_eq!(try_seq(&[[0.1, 1.0, f64::NAN]]), Some(VO_SWEEP_ERR_SEQ));
    assert_eq!(try_seq(&[[0.2, 1.0, 1.0], [0.1, 1.0, 1.0]]), Some(VO_SWEEP_ERR_SEQ));
    assert_eq!(try_seq(&[[-0.1, 1.0, 1.0]]), Some(VO_SWEEP_ERR_SEQ));
    // Finite entries whose speed overflows.
    assert_eq!(try_seq(&[[1e10, 1e300, 1.0]]), Some(VO_SWEEP_ERR_RANGE));
    let try_geometry = |start: [f64; 3], dir: [f64; 3]| Sweep::try_new(&good, start, dir, 5000.0).err();
    assert_eq!(try_geometry(START, [0.0; 3]), Some(VO_SWEEP_ERR_GEOMETRY));
    assert_eq!(try_geometry(START, [f64::NAN, 0.0, 0.0]), Some(VO_SWEEP_ERR_GEOMETRY));
    assert_eq!(
        try_geometry([f64::INFINITY, 0.0, 0.0], X_DIR),
        Some(VO_SWEEP_ERR_GEOMETRY)
    );
    for end_accel in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        assert_eq!(
            Sweep::try_new(&good, START, X_DIR, end_accel).err(),
            Some(VO_SWEEP_ERR_ACCEL)
        );
    }

    let seq: Vec<f64> = good.iter().flatten().copied().collect();
    let args = SweepArgs {
        seq: seq.as_ptr(),
        count: 2,
        start_pos: START,
        dir: X_DIR,
        end_accel: 5000.0,
    };
    let mut mem = vec![0u64; vo_sweep_bytes().div_ceil(8) + 1];
    let state: *mut c_void = mem.as_mut_ptr().cast();
    let bytes = vo_sweep_bytes();
    let mut bounds = SweepBounds::default();
    let init = |state: *mut c_void, bytes: usize, args: *const SweepArgs, bounds: *mut SweepBounds| unsafe {
        vo_sweep_init(state, bytes, args, bounds)
    };
    assert_eq!(
        init(core::ptr::null_mut(), bytes, &args, &mut bounds),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(
        init(state.wrapping_byte_add(4), bytes, &args, &mut bounds),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(init(state, bytes, core::ptr::null(), &mut bounds), VO_SWEEP_ERR_POINTER);
    assert_eq!(init(state, bytes, &args, core::ptr::null_mut()), VO_SWEEP_ERR_POINTER);
    assert_eq!(init(state, bytes - 1, &args, &mut bounds), VO_SWEEP_ERR_BYTES);
    let null_seq = SweepArgs {
        seq: core::ptr::null(),
        ..args
    };
    assert_eq!(init(state, bytes, &null_seq, &mut bounds), VO_SWEEP_ERR_POINTER);
    let huge = SweepArgs {
        count: u32::MAX,
        ..args
    };
    if usize::BITS < 64 {
        assert_eq!(init(state, bytes, &huge, &mut bounds), VO_SWEEP_ERR_COUNT);
    }
    assert_eq!(bounds, SweepBounds::default(), "a refused init writes no bounds");

    // A good init, then a refused one, leaves a state the other calls refuse.
    assert_eq!(init(state, bytes, &args, &mut bounds), 0);
    let mut out = SweepOut::default();
    let mut segs: Vec<Seg> = Vec::new();
    let tq: *mut c_void = (&mut segs as *mut Vec<Seg>).cast();
    assert_eq!(
        unsafe { vo_sweep_append(state, tq, Some(record), 0.0, 0.0, &mut out) },
        0
    );
    let bad = SweepArgs { end_accel: 0.0, ..args };
    assert_eq!(init(state, bytes, &bad, &mut bounds), VO_SWEEP_ERR_ACCEL);
    assert_eq!(
        unsafe { vo_sweep_append(state, tq, Some(record), 0.0, 0.0, &mut out) },
        VO_SWEEP_ERR_STATE
    );
    assert_eq!(
        unsafe { vo_sweep_stop(state, tq, Some(record), 0.0, 1000.0, &mut out) },
        VO_SWEEP_ERR_STATE
    );
    // So does one refused for a null `args`.
    assert_eq!(init(state, bytes, &args, &mut bounds), 0);
    assert_eq!(init(state, bytes, core::ptr::null(), &mut bounds), VO_SWEEP_ERR_POINTER);
    assert_eq!(
        unsafe { vo_sweep_append(state, tq, Some(record), 0.0, 0.0, &mut out) },
        VO_SWEEP_ERR_STATE
    );
    assert_eq!(segs.len(), 1);
}

#[test]
fn append_and_stop_refuse_bad_arguments() {
    let seq = [[0.1, 1000.0, 5.0], [0.2, 0.0, 5.0]];
    let mut sweep = Sweep::new(&seq, START, X_DIR, 5000.0);
    let state = sweep.state();
    let mut segs: Vec<Seg> = Vec::new();
    let tq: *mut c_void = (&mut segs as *mut Vec<Seg>).cast();
    let mut out = SweepOut::default();
    let null_out: *mut SweepOut = core::ptr::null_mut();
    let append = |state, tq, append, print_time, max_duration, out| unsafe {
        vo_sweep_append(state, tq, append, print_time, max_duration, out)
    };
    let stop =
        |state, tq, append, print_time, accel, out| unsafe { vo_sweep_stop(state, tq, append, print_time, accel, out) };
    let mut zeroed = vec![0u64; vo_sweep_bytes().div_ceil(8)];
    let zeroed: *mut c_void = zeroed.as_mut_ptr().cast();
    assert_eq!(
        append(core::ptr::null_mut(), tq, Some(record), 0.0, 1.0, &mut out),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(
        append(state.wrapping_byte_add(4), tq, Some(record), 0.0, 1.0, &mut out),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(append(zeroed, tq, Some(record), 0.0, 1.0, &mut out), VO_SWEEP_ERR_STATE);
    assert_eq!(append(state, tq, None, 0.0, 1.0, &mut out), VO_SWEEP_ERR_POINTER);
    assert_eq!(
        append(state, core::ptr::null_mut(), Some(record), 0.0, 1.0, &mut out),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(
        append(state, tq, Some(record), 0.0, 1.0, null_out),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(
        append(state, tq, Some(record), f64::NAN, 1.0, &mut out),
        VO_SWEEP_ERR_TIME
    );
    assert_eq!(
        append(state, tq, Some(record), f64::INFINITY, 1.0, &mut out),
        VO_SWEEP_ERR_TIME
    );
    assert_eq!(
        append(state, tq, Some(record), 0.0, f64::NAN, &mut out),
        VO_SWEEP_ERR_TIME
    );
    assert!(segs.is_empty(), "a refused call appends nothing");

    assert_eq!(append(state, tq, Some(record), 0.0, 0.0, &mut out), 0);
    assert_eq!((segs.len(), out.end_v), (1, 100.0));
    assert_eq!(
        stop(zeroed, tq, Some(record), 0.0, 1000.0, &mut out),
        VO_SWEEP_ERR_STATE
    );
    assert_eq!(stop(state, tq, None, 0.0, 1000.0, &mut out), VO_SWEEP_ERR_POINTER);
    assert_eq!(
        stop(state, core::ptr::null_mut(), Some(record), 0.0, 1000.0, &mut out),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(
        stop(state, tq, Some(record), 0.0, 1000.0, null_out),
        VO_SWEEP_ERR_POINTER
    );
    assert_eq!(
        stop(state, tq, Some(record), f64::NAN, 1000.0, &mut out),
        VO_SWEEP_ERR_TIME
    );
    for accel in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        assert_eq!(stop(state, tq, Some(record), 0.0, accel, &mut out), VO_SWEEP_ERR_ACCEL);
    }
    // So small an acceleration stops further away than a double reaches.
    assert_eq!(stop(state, tq, Some(record), 0.0, 1e-320, &mut out), VO_SWEEP_ERR_RANGE);
    assert_eq!(segs.len(), 1, "a refused call appends nothing");
    // The sweep carries on as before.
    assert_eq!(append(state, tq, Some(record), 0.1, 0.0, &mut out), 0);
    assert_eq!((segs.len(), out.end_v, out.done), (2, 100.0, 0));
}

fn generated(gen: &SweepGen) -> Vec<[f64; 3]> {
    // SAFETY: a valid struct, and a null `out` with no capacity.
    let count = unsafe { vo_sweep_generate(gen, core::ptr::null_mut(), 0) };
    assert!(count >= 0, "{gen:?}: {count}");
    let mut out = vec![[f64::NAN; 3]; count as usize + 1];
    // SAFETY: `out` holds `count` rows and one more, which must stay untouched.
    let again = unsafe { vo_sweep_generate(gen, out.as_mut_ptr().cast(), count as u64) };
    assert_eq!(again, count);
    assert!(out[count as usize][0].is_nan(), "wrote past capacity");
    out.truncate(count as usize);
    out
}

fn bits(seq: &[[f64; 3]]) -> Vec<[u64; 3]> {
    seq.iter().map(|entry| entry.map(f64::to_bits)).collect()
}

/// `SweepingVibrationsTestGenerator.gen_test` with any `hz_per_sec`.
fn reference_gen(gen: &SweepGen) -> Vec<[f64; 3]> {
    let pulses = pulse_seq(gen.freq_start, gen.freq_end, gen.accel_per_hz, gen.hz_per_sec);
    let mut accel_fraction = 2.0f64.sqrt() * 0.125;
    let (mut t_rem, sweeping_accel) = if gen.sweeping_period != 0.0 {
        (gen.sweeping_period * accel_fraction, gen.sweeping_accel)
    } else {
        (f64::INFINITY, 0.0)
    };
    let mut res = Vec::new();
    let mut last_t = 0.0;
    let mut sig = 1.0;
    accel_fraction += 0.25;
    for [next_t, accel, freq] in pulses {
        let mut t_seg = next_t - last_t;
        while t_rem <= t_seg {
            last_t += t_rem;
            res.push([last_t, accel + sweeping_accel * sig, freq]);
            t_seg -= t_rem;
            t_rem = gen.sweeping_period * accel_fraction;
            accel_fraction = 0.5;
            sig = -sig;
        }
        t_rem -= t_seg;
        res.push([next_t, accel + sweeping_accel * sig, freq]);
        last_t = next_t;
    }
    res
}

#[test]
fn generate_matches_the_stock_generator_bit_for_bit() {
    let cases = [
        SweepGen {
            freq_start: 5.0,
            freq_end: 135.0,
            accel_per_hz: 60.0,
            hz_per_sec: 1.0,
            sweeping_accel: 400.0,
            sweeping_period: 1.2,
        },
        SweepGen {
            freq_start: 5.0,
            freq_end: 133.33,
            accel_per_hz: 75.0,
            hz_per_sec: 1.0,
            sweeping_accel: 400.0,
            sweeping_period: 0.0,
        },
        SweepGen {
            freq_start: 1.0,
            freq_end: 300.0,
            accel_per_hz: 15.0,
            hz_per_sec: 2.0,
            sweeping_accel: 50.0,
            sweeping_period: 0.3,
        },
        SweepGen {
            freq_start: 12.5,
            freq_end: 12.5,
            accel_per_hz: 60.0,
            hz_per_sec: 0.7,
            sweeping_accel: 400.0,
            sweeping_period: 1.2,
        },
        SweepGen {
            freq_start: 20.0,
            freq_end: 10.0,
            accel_per_hz: 60.0,
            hz_per_sec: 1.0,
            sweeping_accel: 400.0,
            sweeping_period: 1.2,
        },
    ];
    for gen in &cases {
        assert_eq!(bits(&generated(gen)), bits(&reference_gen(gen)), "{gen:?}");
    }
    assert!(generated(&cases[4]).is_empty());
}

#[test]
fn generate_writes_no_more_than_capacity() {
    let gen = SweepGen {
        freq_start: 5.0,
        freq_end: 20.0,
        accel_per_hz: 60.0,
        hz_per_sec: 1.0,
        sweeping_accel: 400.0,
        sweeping_period: 1.2,
    };
    let whole = generated(&gen);
    let mut out = vec![[f64::NAN; 3]; 11];
    // SAFETY: `out` holds 11 rows.
    let count = unsafe { vo_sweep_generate(&gen, out.as_mut_ptr().cast(), 10) };
    assert_eq!(count as usize, whole.len());
    assert_eq!(bits(&out[..10]), bits(&whole[..10]));
    assert!(out[10][0].is_nan());
}

#[test]
fn generate_refuses_bad_arguments() {
    let good = SweepGen {
        freq_start: 5.0,
        freq_end: 20.0,
        accel_per_hz: 60.0,
        hz_per_sec: 1.0,
        sweeping_accel: 400.0,
        sweeping_period: 1.2,
    };
    // SAFETY: null pointers, which the call refuses.
    unsafe {
        assert_eq!(vo_sweep_generate(core::ptr::null(), core::ptr::null_mut(), 0), -1);
        assert_eq!(vo_sweep_generate(&good, core::ptr::null_mut(), 1), -1);
    }
    let bad = [
        SweepGen {
            freq_start: 0.0,
            ..good
        },
        SweepGen {
            hz_per_sec: 0.0,
            ..good
        },
        SweepGen {
            hz_per_sec: -1.0,
            ..good
        },
        SweepGen {
            freq_end: f64::INFINITY,
            ..good
        },
        SweepGen {
            accel_per_hz: f64::NAN,
            ..good
        },
        SweepGen {
            sweeping_period: -1.0,
            ..good
        },
        // Far more entries than the cap.
        SweepGen {
            freq_start: 1.0,
            freq_end: 1e6,
            hz_per_sec: 1e-3,
            ..good
        },
    ];
    for gen in &bad {
        // SAFETY: a valid struct and a null `out` with no capacity.
        assert_eq!(
            unsafe { vo_sweep_generate(gen, core::ptr::null_mut(), 0) },
            -2,
            "{gen:?}"
        );
    }
}
