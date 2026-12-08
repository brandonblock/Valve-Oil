//! Shake&Tune's accelerometer axes map detection (`axes_map_computation.py`): which accelerometer axis, and which
//! way, each machine axis moves along. With WobbleScope's corrections (mjonuschat/wobblescope, GPL-3.0-or-later,
//! `crates/core/src/axes_map/`, ported here):
//! - X and Y moves that stay under a quarter of the velocity a move reaches are "no motion seen", and two moves on one
//!   accelerometer axis, several moves of noise, or a computed axis with no direction are "unable to determine". Neither
//!   suggests an `axes_map`, and neither is an error.
//! - A weak move that only repeats another move's accelerometer axis is noise, as a Z move is on a printer whose bed
//!   moves in Z.
//! - Z comes from gravity when the X and Y moves are perpendicular to it and the Z move is weak or agrees, and is shown
//!   as computed.
//! - With the capture's rest windows, the velocity's baseline is the rest before the move and the rest after it.
//! - A reading that is a mirror image is warned about, the confidence is averaged over the measured axes, and the noise
//!   verdict uses the warning's limit (30% of the acceleration, then 60%).

use serde_json::{json, Value};

use super::capture::{Capture, Samples, Window};
use super::dsp::{convolve, mean, median, Mode};
use super::{param_f64, Output};

const MACHINE_AXES: [&str; 3] = ["x", "y", "z"];
const NOISE_CONFIDENCE_THRESHOLD: f64 = 0.3;
const MIN_CONFIDENCE: f64 = 0.5;
const MAX_ANGLE_ERROR: f64 = 15.0;
const EXPECTED_GRAVITY: f64 = 9810.;
const GRAVITY_TOLERANCE: f64 = 0.20;
const FILTER_CUTOFF: f64 = 25.0;
/// The module's defaults, for a capture that doesn't record them
const DEFAULT_SPEED: f64 = 80.;
const DEFAULT_SEGMENT_LENGTH: f64 = 30.;
/// X and Y under this share of the velocity a move reaches is no motion
const NO_MOTION_SHARE: f64 = 0.25;
/// The share of gravity one accelerometer axis must carry to give Z
const GRAVITY_SHARE: f64 = 0.9;
/// The confidence a move needs to be believed against gravity
const CONFIDENT: f64 = 0.5;
const NOISE_WARNING_SHARE: f64 = 0.3;
const NOISE_TOO_HIGH_SHARE: f64 = 0.6;
const UNDETERMINED: &str = "unable to determine correctly!";
const NO_MOTION: &str = "no motion seen";

type V3 = [f64; 3];
type M3 = [[f64; 3]; 3];

fn norm(v: &V3) -> f64 {
    (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt()
}

fn dot3(a: &V3, b: &V3) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

fn cross(a: &V3, b: &V3) -> V3 {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

fn det(m: &M3) -> f64 {
    dot3(&m[0], &cross(&m[1], &m[2]))
}

fn argmax_abs(v: &V3) -> usize {
    let mut best = 0;
    for i in 1..3 {
        if v[i].abs() > v[best].abs() {
            best = i;
        }
    }
    best
}

/// The inverse of an `axes_map` such as "y, z, -x", or None for none, the identity, or one that doesn't parse.
fn inverse_axes_map(axes_map: Option<&str>) -> Option<M3> {
    let normalized: String = axes_map?.trim().to_lowercase().replace(' ', "");
    if normalized == "x,y,z" {
        return None;
    }
    let parts: Vec<&str> = normalized.split(',').collect();
    if parts.len() != 3 {
        return None;
    }
    let mut forward = [[0.; 3]; 3];
    for (i, part) in parts.iter().enumerate() {
        let sign = if part.starts_with('-') { -1. } else { 1. };
        let j = match part.trim_start_matches('-') {
            "x" => 0,
            "y" => 1,
            "z" => 2,
            _ => return None,
        };
        forward[i][j] = sign;
    }
    let mut inverse = [[0.; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            inverse[i][j] = forward[j][i];
        }
    }
    Some(inverse)
}

/// Eigen-decomposition of a symmetric 3×3 matrix by Jacobi rotations: (eigenvalues, eigenvectors as columns).
#[allow(clippy::needless_range_loop)]
fn symmetric_eigen(mut a: M3) -> (V3, M3) {
    let mut v = [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]];
    for _ in 0..100 {
        let off = a[0][1].abs() + a[0][2].abs() + a[1][2].abs();
        if off < 1e-300 {
            break;
        }
        for (p, q) in [(0, 1), (0, 2), (1, 2)] {
            if a[p][q].abs() < 1e-300 {
                continue;
            }
            let theta = (a[q][q] - a[p][p]) / (2. * a[p][q]);
            let t = theta.signum() / (theta.abs() + (theta * theta + 1.).sqrt());
            let t = if theta == 0. { 1. } else { t };
            let c = 1. / (t * t + 1.).sqrt();
            let s = t * c;
            for k in 0..3 {
                let (akp, akq) = (a[k][p], a[k][q]);
                a[k][p] = c * akp - s * akq;
                a[k][q] = s * akp + c * akq;
            }
            for k in 0..3 {
                let (apk, aqk) = (a[p][k], a[q][k]);
                a[p][k] = c * apk - s * aqk;
                a[q][k] = s * apk + c * aqk;
            }
            for row in v.iter_mut() {
                let (vkp, vkq) = (row[p], row[q]);
                row[p] = c * vkp - s * vkq;
                row[q] = s * vkp + c * vkq;
            }
        }
    }
    ([a[0][0], a[1][1], a[2][2]], v)
}

/// The proper rotation closest to `r`: numpy's `U @ Vt` from its SVD, with U's last column (the smallest singular
/// value's) negated when that has a negative determinant.
fn orthonormalize(r: &M3) -> M3 {
    let mut rtr = [[0.; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            rtr[i][j] = (0..3).map(|k| r[k][i] * r[k][j]).sum();
        }
    }
    let (values, vectors) = symmetric_eigen(rtr);
    let mut order = [0, 1, 2];
    order.sort_by(|&a, &b| values[b].total_cmp(&values[a]));
    let column = |m: &M3, j: usize| -> V3 { [m[0][j], m[1][j], m[2][j]] };
    let vs: Vec<V3> = order.iter().map(|&j| column(&vectors, j)).collect();
    let mut us: Vec<V3> = Vec::new();
    for (i, v) in vs.iter().enumerate() {
        let sigma = values[order[i]].max(0.).sqrt();
        let rv = [dot3(&r[0], v), dot3(&r[1], v), dot3(&r[2], v)];
        if sigma > 1e-12 {
            us.push([rv[0] / sigma, rv[1] / sigma, rv[2] / sigma]);
        } else if us.len() == 2 {
            us.push(cross(&us[0], &us[1]));
        } else {
            us.push([0.; 3]);
        }
    }
    let product = |us: &[V3]| -> M3 {
        let mut m = [[0.; 3]; 3];
        for i in 0..3 {
            for j in 0..3 {
                m[i][j] = (0..3).map(|k| us[k][i] * vs[k][j]).sum();
            }
        }
        m
    };
    let mut m = product(&us);
    if det(&m) < 0. {
        us[2] = [-us[2][0], -us[2][1], -us[2][2]];
        m = product(&us);
    }
    m
}

fn euler_xyz(r: &M3) -> V3 {
    let sy = (r[2][1] * r[2][1] + r[2][2] * r[2][2]).sqrt();
    let (roll, pitch, yaw) = if sy > 1e-6 {
        (r[2][1].atan2(r[2][2]), (-r[2][0]).atan2(sy), r[1][0].atan2(r[0][0]))
    } else {
        ((-r[1][2]).atan2(r[1][1]), (-r[2][0]).atan2(sy), 0.)
    };
    [roll.to_degrees(), pitch.to_degrees(), yaw.to_degrees()]
}

fn lowpass(data: &[f64], sample_rate: f64) -> Vec<f64> {
    let window = ((sample_rate / FILTER_CUTOFF / 2.) as usize | 1).max(3);
    let kernel = vec![1. / window as f64; window];
    let once = convolve(data, &kernel, Mode::Same);
    convolve(&once, &kernel, Mode::Same)
}

fn integrate(accel: &[f64], time: &[f64]) -> Vec<f64> {
    let mut velocity = vec![0.; accel.len()];
    let mut sum = 0.;
    for i in 1..accel.len() {
        sum += (accel[i - 1] + accel[i]) / 2. * (time[i] - time[i - 1]);
        velocity[i] = sum;
    }
    velocity
}

fn remove_drift(velocity: &[f64]) -> Vec<f64> {
    let n = velocity.len();
    if n < 2 {
        return velocity.to_vec();
    }
    let slope = (velocity[n - 1] - velocity[0]) / (n - 1) as f64;
    velocity
        .iter()
        .enumerate()
        .map(|(i, v)| v - (velocity[0] + slope * i as f64))
        .collect()
}

fn noise_level(accel: &[f64], sample_rate: f64) -> f64 {
    if accel.len() < 10 {
        return 0.;
    }
    let mut window = ((sample_rate * 0.01) as usize).max(5);
    if window.is_multiple_of(2) {
        window += 1;
    }
    let smoothed = convolve(accel, &vec![1. / window as f64; window], Mode::Same);
    let noise: Vec<f64> = accel.iter().zip(&smoothed).map(|(a, s)| a - s).collect();
    let m = median(&noise);
    let deviations: Vec<f64> = noise.iter().map(|v| (v - m).abs()).collect();
    1.4826 * median(&deviations)
}

struct Axis {
    direction_vector: V3,
    actual_direction: V3,
    confidence: f64,
    angle_error: f64,
    noise_level: f64,
    peak_velocities: V3,
    gravity: f64,
    /// The median of each component, gravity up to the motion
    gravity_vector: V3,
    /// Whether the velocity's baseline came from the rest before and after the move
    rest_readings: bool,
    time: Vec<f64>,
    accel: [Vec<f64>; 3],
    velocity: [Vec<f64>; 3],
}

/// Seconds either side of the move that are integrated when the capture has rest windows.
const MOVE_MARGIN_S: f64 = 0.15;
/// The shortest rest before the move that gives a rest reading.
const MIN_REST_S: f64 = 0.2;

/// The velocities with the baseline stepped across the move (WobbleScope's `stepped_velocity`, ported from
/// mjonuschat/wobblescope, GPL-3.0-or-later): each component less the mean of the rest before the move up to the
/// middle of the move, and less the mean of the rest after it from there on. The toolhead settles at a slightly
/// different tilt after a move, which shifts gravity's reading by tens of mm/s², and integrated as one baseline that
/// becomes a velocity as large as the move. Only the move and 0.15 s either side are integrated, and the velocity is 0
/// outside. None without a rest of at least 0.2 s before the move, which then reads as upstream does.
fn stepped_velocity(clean: &[Vec<f64>], time: &[f64], rate: f64, rest: [Window; 2]) -> Option<Vec<Vec<f64>>> {
    let n = time.len();
    let index = |t: f64| time.partition_point(|&x| x < t);
    let (b0, b1) = (index(rest[0].0), index(rest[0].1));
    let (a0, a1) = (index(rest[1].0), index(rest[1].1));
    if ((b1 - b0) as f64) < MIN_REST_S * rate || b1 > a0 {
        return None;
    }
    let has_after = (a1 - a0) as f64 >= MIN_REST_S * rate;
    let lo = index(rest[0].1 - MOVE_MARGIN_S);
    let hi = index(rest[1].0 + MOVE_MARGIN_S).min(n);
    if hi < lo + 2 {
        return None;
    }
    let middle = (b1 + a0) / 2;
    Some(
        clean
            .iter()
            .map(|a| {
                let pre = mean(&a[b0..b1]);
                let post = if has_after { mean(&a[a0..a1]) } else { pre };
                let centred: Vec<f64> = a
                    .iter()
                    .enumerate()
                    .map(|(i, v)| v - if i < middle { pre } else { post })
                    .collect();
                let filtered = lowpass(&centred, rate);
                let mut velocity = vec![0.; n];
                velocity[lo..hi].copy_from_slice(&remove_drift(&integrate(&filtered[lo..hi], &time[lo..hi])));
                velocity
            })
            .collect(),
    )
}

fn process_axis(data: &Samples, inverse: Option<&M3>, rest: Option<[Window; 2]>) -> Axis {
    let time = data.t.clone();
    let mut accel = [data.x.clone(), data.y.clone(), data.z.clone()];
    if let Some(m) = inverse {
        let mut transformed = [vec![0.; time.len()], vec![0.; time.len()], vec![0.; time.len()]];
        for i in 0..time.len() {
            let v = [accel[0][i], accel[1][i], accel[2][i]];
            for (k, row) in m.iter().enumerate() {
                transformed[k][i] = dot3(row, &v);
            }
        }
        accel = transformed;
    }
    let n = time.len();
    let sample_rate = if n > 1 && time[n - 1] > time[0] {
        n as f64 / (time[n - 1] - time[0])
    } else {
        3200.
    };
    let gravity_v: Vec<f64> = accel.iter().map(|a| median(a)).collect();
    let gravity = (gravity_v[0] * gravity_v[0] + gravity_v[1] * gravity_v[1] + gravity_v[2] * gravity_v[2]).sqrt();
    let clean: Vec<Vec<f64>> = accel
        .iter()
        .zip(&gravity_v)
        .map(|(a, g)| a.iter().map(|v| v - g).collect())
        .collect();
    let noise = mean(&clean.iter().map(|c| noise_level(c, sample_rate)).collect::<Vec<_>>());
    let filtered: Vec<Vec<f64>> = clean.iter().map(|c| lowpass(c, sample_rate)).collect();
    let stepped = rest.and_then(|r| stepped_velocity(&clean, &time, sample_rate, r));
    let rest_readings = stepped.is_some();
    let velocity: Vec<Vec<f64>> =
        stepped.unwrap_or_else(|| filtered.iter().map(|f| remove_drift(&integrate(f, &time))).collect());

    let mut peaks = [0.; 3];
    for (k, v) in velocity.iter().enumerate() {
        let (hi, lo) = (super::dsp::max(v), super::dsp::min(v));
        peaks[k] = if hi.abs() >= lo.abs() { hi } else { lo };
    }
    let length = norm(&peaks);
    let actual = if length > 0. {
        [peaks[0] / length, peaks[1] / length, peaks[2] / length]
    } else {
        peaks
    };
    let primary = argmax_abs(&peaks);
    let mut direction = [0.; 3];
    direction[primary] = if peaks[primary] > 0. { 1. } else { -1. };
    let angle_error = dot3(&actual, &direction).clamp(-1., 1.).acos().to_degrees();
    let mut sorted: Vec<f64> = peaks.iter().map(|p| p.abs()).collect();
    sorted.sort_by(|a, b| b.total_cmp(a));
    let dominance = if sorted[1] > 0. {
        sorted[0] / sorted[1]
    } else {
        f64::INFINITY
    };
    let confidence = ((dominance - 1.) / 4.).clamp(0., 1.);
    let mut it = filtered.into_iter();
    let mut vt = velocity.into_iter();
    Axis {
        direction_vector: direction,
        actual_direction: actual,
        confidence,
        angle_error,
        noise_level: noise,
        peak_velocities: peaks,
        gravity,
        gravity_vector: [gravity_v[0], gravity_v[1], gravity_v[2]],
        rest_readings,
        time,
        accel: [it.next().unwrap(), it.next().unwrap(), it.next().unwrap()],
        velocity: [vt.next().unwrap(), vt.next().unwrap(), vt.next().unwrap()],
    }
}

fn format_direction_vector(vectors: &[V3]) -> String {
    let mut parts = Vec::new();
    let mut counts = [0; 3];
    for v in vectors {
        let i = argmax_abs(v);
        parts.push(format!("{}{}", if v[i] > 0. { "" } else { "-" }, MACHINE_AXES[i]));
        counts[i] += 1;
    }
    if counts.iter().any(|&c| c != 1) {
        return UNDETERMINED.into();
    }
    parts.join(", ")
}

/// The segment that only repeats the chip axis another segment has, with under a quarter of its peak, when exactly
/// one pair of segments claims the same chip axis (WobbleScope's `weak_repeat`). A toolhead accelerometer on a printer
/// whose bed moves in Z feels almost nothing during the Z move, and a wiggle on a horizontal axis can reach the
/// confidence that upstream's noise rule asks for, so Z takes X's axis and upstream fails.
fn weak_repeat(axes: &[Axis], peaks: &[f64]) -> Option<usize> {
    let claimed: Vec<usize> = axes.iter().map(|a| argmax_abs(&a.direction_vector)).collect();
    let pairs: Vec<(usize, usize)> = [(0, 1), (0, 2), (1, 2)]
        .into_iter()
        .filter(|&(i, j)| claimed[i] == claimed[j])
        .collect();
    let [(i, j)] = pairs.as_slice() else {
        return None;
    };
    let (weaker, stronger) = if peaks[*i] < peaks[*j] { (*i, *j) } else { (*j, *i) };
    (peaks[weaker] < 0.25 * peaks[stronger]).then_some(weaker)
}

/// Z from gravity: the unit chip axis that reads gravity, signed so the mapped Z reads +g at rest. None unless one chip
/// axis carries at least 90% of gravity, and the X and Y moves are confident, on two different chip axes, and
/// perpendicular to it.
///
/// WobbleScope (`gravity_gives_z`) also asks that gravity reads positive on that axis and that X × Y points up, which
/// holds only for a right-handed printer frame. QIDI's printers have `axes_map: y, z, -x`, whose X × Y points down, and
/// there that rule would take Z from the cross product and suggest `y, z, x`, so Z would read -g.
fn gravity_z(axes: &[Axis]) -> Option<V3> {
    let mut gravity = [0.; 3];
    for a in axes {
        for (g, v) in gravity.iter_mut().zip(a.gravity_vector) {
            *g += v / 3.;
        }
    }
    let up = argmax_abs(&gravity);
    if norm(&gravity) < EXPECTED_GRAVITY / 2. || gravity[up].abs() < GRAVITY_SHARE * norm(&gravity) {
        return None;
    }
    let (x, y) = (&axes[0], &axes[1]);
    if x.confidence < CONFIDENT || y.confidence < CONFIDENT {
        return None;
    }
    if cross(&x.direction_vector, &y.direction_vector)[up].abs() < 0.5 {
        return None;
    }
    let mut z = [0.; 3];
    z[up] = gravity[up].signum();
    Some(z)
}

/// How the map was found.
#[derive(Debug, Clone, Copy, PartialEq)]
enum MapState {
    Complete,
    /// Two moves share a chip axis, several look like noise, or the computed axis has no direction
    Ambiguous,
    /// Neither X nor Y moved the accelerometer
    NoMotion,
}

pub fn analyze(capture: &mut Capture) -> Result<Output, String> {
    let names = capture.names();
    if names.len() != 3 {
        return Err(format!(
            "This tool needs 3 measurements (for X, Y and Z) to work. Currently, it has {} measurements",
            names.len()
        ));
    }
    let params = capture.params.clone();
    let accel = params.get("accel").and_then(Value::as_f64);
    let speed = param_f64(&params, "speed", DEFAULT_SPEED);
    let segment_length = param_f64(&params, "segment_length", DEFAULT_SEGMENT_LENGTH);
    let current = params
        .get("current_axes_map")
        .and_then(Value::as_str)
        .map(str::to_string);
    let inverse = inverse_axes_map(current.as_deref());
    let mut out = Output::default();

    let mut axes: Vec<Option<Axis>> = vec![None, None, None];
    for name in &names {
        let axis = name.split('_').nth(1).map(str::to_lowercase).unwrap_or_default();
        let Some(i) = MACHINE_AXES.iter().position(|a| *a == axis) else {
            continue;
        };
        let samples = capture.load(name)?;
        axes[i] = Some(process_axis(&samples, inverse.as_ref(), capture.rest(name)));
    }
    let mut axes: Vec<Axis> = axes
        .into_iter()
        .enumerate()
        .map(|(i, a)| a.ok_or_else(|| format!("Missing measurement for axis {}", MACHINE_AXES[i])))
        .collect::<Result<_, _>>()?;

    let gravity = mean(&axes.iter().map(|a| a.gravity).collect::<Vec<_>>());
    let noise = mean(&axes.iter().map(|a| a.noise_level).collect::<Vec<_>>());
    let peak_mags: Vec<f64> = axes
        .iter()
        .map(|a| a.peak_velocities.iter().fold(0f64, |m, v| m.max(v.abs())))
        .collect();

    // No motion: X and Y both under a quarter of the peak velocity a healthy move reaches, min(speed, √(accel × 30 mm)).
    // Upstream builds a map from the noise.
    let no_motion = accel.filter(|a| *a > 0.).is_some_and(|a| {
        let expected = speed.min((a * segment_length).sqrt());
        peak_mags[0] < NO_MOTION_SHARE * expected && peak_mags[1] < NO_MOTION_SHARE * expected
    });
    let mut state = MapState::Complete;
    let mut problem: Option<String> = None;
    // A machine axis that doesn't move the accelerometer, as a bed slinger's (upstream), or one that only repeats
    // another's chip axis
    let threshold = peak_mags.iter().copied().fold(f64::NEG_INFINITY, f64::max) / 4.;
    let noise_axes: Vec<usize> = (0..3)
        .filter(|&i| axes[i].confidence < NOISE_CONFIDENCE_THRESHOLD && peak_mags[i] < threshold)
        .collect();
    let mut missing = match noise_axes.len() {
        0 => weak_repeat(&axes, &peak_mags),
        1 => Some(noise_axes[0]),
        n => {
            state = MapState::Ambiguous;
            problem = Some(format!(
                "Multiple axes ({n}) have no signal. Ensure accelerometer is properly mounted and moves with toolhead."
            ));
            None
        }
    };
    // Z from gravity, when the Z move barely moves the accelerometer, isn't confident, or agrees with it
    let from_gravity = gravity_z(&axes).filter(|z| {
        let z_move = &axes[2];
        missing == Some(2) || (missing.is_none() && (z_move.confidence < CONFIDENT || z_move.direction_vector == *z))
    });
    if no_motion {
        state = MapState::NoMotion;
        missing = None;
    }
    let mut virtual_axis = None;
    if state == MapState::Complete {
        if let Some(z) = from_gravity {
            axes[2].direction_vector = z;
            axes[2].actual_direction = z;
            missing = Some(2);
        } else if let Some(m) = missing {
            let good: Vec<usize> = (0..3).filter(|&i| i != m).collect();
            let mut c = cross(&axes[good[0]].direction_vector, &axes[good[1]].direction_vector);
            if (good[0], good[1]) == (0, 2) {
                c = [-c[0], -c[1], -c[2]];
            }
            let l = norm(&c);
            if l < 1e-12 {
                state = MapState::Ambiguous;
                problem = Some("The two measured moves read the same accelerometer axis.".into());
            } else {
                let c = [c[0] / l, c[1] / l, c[2] / l];
                axes[m].direction_vector = c;
                axes[m].actual_direction = c;
            }
        }
        if let (Some(m), MapState::Complete) = (missing, state) {
            axes[m].confidence = 0.;
            axes[m].angle_error = 0.;
            virtual_axis = Some(m);
        }
    }
    let z_from_gravity = from_gravity.is_some() && virtual_axis == Some(2);

    let raw: M3 = [
        axes[0].actual_direction,
        axes[1].actual_direction,
        axes[2].actual_direction,
    ];
    let directions: Vec<V3> = axes.iter().map(|a| a.direction_vector).collect();
    let confidences: Vec<f64> = axes.iter().map(|a| a.confidence).collect();
    let angle_errors: Vec<f64> = axes.iter().map(|a| a.angle_error).collect();
    let mut detected: Vec<usize> = directions.iter().map(argmax_abs).collect();
    detected.sort();
    detected.dedup();
    if detected.len() != 3 && state == MapState::Complete {
        state = MapState::Ambiguous;
    }
    // A rotated accelerometer can point many ways but can't be a mirror image of itself
    let mirrored = state == MapState::Complete && virtual_axis.is_none() && det(&raw) < 0.;

    // _validate_results
    let mut messages: Vec<String> = Vec::new();
    let mut status = "ok";
    fn warn(status: &mut &str) {
        if *status == "ok" {
            *status = "warning";
        }
    }
    match state {
        MapState::NoMotion => {
            status = "error";
            messages.push("No motion seen by the accelerometer.".into());
        }
        MapState::Ambiguous | MapState::Complete => {
            if let Some(p) = &problem {
                status = "error";
                messages.push(p.clone());
            } else if detected.len() != 3 {
                status = "error";
                messages.push("Same accelerometer axis detected for multiple machine axes!".into());
            }
            if mirrored {
                warn(&mut status);
                messages.push("The accelerometer looks mirrored, so check its wiring and mounting.".into());
            }
            // Over the measured axes only: a computed one has no confidence of its own
            let measured: Vec<f64> = (0..3)
                .filter(|&i| Some(i) != virtual_axis)
                .map(|i| confidences[i])
                .collect();
            let average_confidence = mean(&measured);
            if average_confidence < MIN_CONFIDENCE {
                warn(&mut status);
                messages.push(format!("Low detection confidence ({:.0}%)", average_confidence * 100.));
            }
            let max_angle = angle_errors.iter().copied().fold(f64::NEG_INFINITY, f64::max);
            if max_angle > MAX_ANGLE_ERROR {
                warn(&mut status);
                messages.push(format!("High angle error detected ({max_angle:.1} degrees)"));
            }
        }
    }
    let (low, high) = (
        EXPECTED_GRAVITY * (1. - GRAVITY_TOLERANCE),
        EXPECTED_GRAVITY * (1. + GRAVITY_TOLERANCE),
    );
    if !(low <= gravity && gravity <= high) {
        warn(&mut status);
        messages.push(format!("Unusual gravity reading ({:.2} m/s^2)", gravity / 1000.));
    }
    if let Some(a) = accel.filter(|&a| a != 0.) {
        if noise > a * NOISE_WARNING_SHARE {
            warn(&mut status);
            messages.push(format!("High noise level ({noise:.0} mm/s^2)"));
        }
    }
    if status == "ok" {
        messages.push("Detection quality: GOOD".into());
    }
    let formatted = match state {
        MapState::NoMotion => NO_MOTION.to_string(),
        MapState::Ambiguous => UNDETERMINED.to_string(),
        MapState::Complete => format_direction_vector(&directions),
    };
    let rotation = (state == MapState::Complete).then(|| orthonormalize(&raw));
    let euler = rotation.as_ref().map(euler_xyz);

    // _print_results
    if inverse.is_some() {
        out.say(&format!(
            "Note: An existing axes_map ({}) was detected and temporarily deactivated for analysis",
            current.as_deref().unwrap_or("")
        ));
    }
    if state == MapState::NoMotion {
        out.warn("No motion seen. The X and Y moves didn't move the accelerometer, so no axes_map is suggested.");
    } else {
        for (i, machine) in MACHINE_AXES.iter().enumerate() {
            let dv = &directions[i];
            let k = argmax_abs(dv);
            let sign = if dv[k] > 0. { "+" } else { "-" };
            let how = if Some(i) != virtual_axis {
                format!("angle error: {:.1} degrees", angle_errors[i])
            } else if z_from_gravity {
                "computed from gravity".into()
            } else {
                "VIRTUAL: no accelerometer signal on this axis".into()
            };
            out.say(&format!(
                "Machine axis {} -> {sign}{} ({how})",
                machine.to_uppercase(),
                MACHINE_AXES[k]
            ));
        }
    }
    if let (Some(i), false) = (virtual_axis, z_from_gravity) {
        out.say(&format!(
            "    Note: It looks like your machine moves the bed on another axis (here: {}) like Voron Trident, \
             Switchwire, Ender3, etc.. Since there's no signal on this axis, the data is calculated from the other \
             two axes. That's why it's marked as \"virtual.\"",
            MACHINE_AXES[i].to_uppercase()
        ));
    }
    if let Some(euler) = &euler {
        out.say(&format!(
            "Accelerometer Euler orientation: X={:.1}°, Y={:.1}°, Z={:.1}°",
            euler[0], euler[1], euler[2]
        ));
    }
    let verdict = noise_verdict(noise, accel);
    let noise_status = match verdict {
        "fine" => "Everything is fine",
        "high" => "WARNING: noise is a bit high",
        _ => "ERROR: noise is too high!",
    };
    out.say(&format!("Dynamic noise level: {noise:.0} mm/s^2 -> {noise_status}"));
    out.say(&format!("Detected gravity: {:.2} m/s^2", gravity / 1000.));
    if status != "ok" {
        let problems: Vec<&str> = messages
            .iter()
            .map(String::as_str)
            .filter(|m| *m != "Detection quality: GOOD")
            .collect();
        out.warn(&format!(
            "==> Detected axes_map: {formatted}  ({})",
            problems.join("; ")
        ));
    } else {
        out.say(&format!("==> Detected axes_map: {formatted}"));
    }
    if let (Some(current), MapState::Complete) = (&current, state) {
        let current_normalized = current.trim().to_lowercase().replace(' ', "");
        let detected_normalized = formatted.trim().to_lowercase().replace(' ', "");
        if current_normalized != "x,y,z" {
            if current_normalized == detected_normalized {
                out.say("    Your current axes_map configuration is already correct!");
            } else {
                out.say(&format!(
                    "    Your current axes_map doesn't match! Please update your configuration to {detected_normalized}."
                ));
            }
        }
    }

    let series =
        |pick: fn(&Axis) -> &[Vec<f64>; 3]| -> Vec<Value> { axes.iter().map(|a| json!([a.time, pick(a)])).collect() };
    out.data = json!({
        "acceleration_data": series(|a| &a.accel),
        "velocity_data": series(|a| &a.velocity),
        "gravity": gravity,
        "noise_level": noise,
        "noise_verdict": verdict,
        "quality_status": {"status": status, "messages": messages},
        "peak_velocities_data": axes.iter().map(|a| json!({"x": a.peak_velocities[0], "y": a.peak_velocities[1],
            "z": a.peak_velocities[2]})).collect::<Vec<_>>(),
        "direction_vectors": directions,
        "actual_directions": axes.iter().map(|a| a.actual_direction).collect::<Vec<_>>(),
        "rotation_matrix": rotation,
        "euler_angles": euler,
        "angle_errors": angle_errors,
        "confidences": confidences,
        "formatted_direction_vector": formatted,
        "map_state": match state {
            MapState::Complete => "complete",
            MapState::Ambiguous => "ambiguous",
            MapState::NoMotion => "no_motion",
        },
        "accel": accel,
        "extrapolated_axis": virtual_axis,
        "z_from_gravity": z_from_gravity,
        "mirrored": mirrored,
        "rest_readings": axes.iter().map(|a| a.rest_readings).collect::<Vec<_>>(),
        "current_axes_map": current,
    });
    Ok(out)
}

/// "fine", "high" or "too_high". With the test's acceleration the limits are 30% and 60% of it, so the verdict and
/// the warning agree (upstream prints 350 and 700 mm/s² whatever the acceleration, and warns at 30%).
fn noise_verdict(noise: f64, accel: Option<f64>) -> &'static str {
    let (fine, high) = match accel.filter(|a| *a > 0.) {
        Some(a) => (a * NOISE_WARNING_SHARE, a * NOISE_TOO_HIGH_SHARE),
        None => (350., 700.),
    };
    if noise <= fine {
        "fine"
    } else if noise <= high {
        "high"
    } else {
        "too_high"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rotation_is_the_closest_proper_one() {
        let r = [[0.02, 0.99, 0.01], [0.0, 0.03, 1.01], [-1.0, 0.0, 0.05]];
        let m = orthonormalize(&r);
        assert!((det(&m) - 1.).abs() < 1e-9);
        for row in &m {
            assert!((norm(row) - 1.).abs() < 1e-9);
        }
        // numpy: U @ Vt from np.linalg.svd, with U's last column negated for a proper rotation
        let expected = [
            [0.69747829, 0.22005935, 0.68198088],
            [-0.59357699, 0.71060232, 0.37777068],
            [-0.40148523, -0.66829501, 0.62625186],
        ];
        for i in 0..3 {
            for j in 0..3 {
                assert!((m[i][j] - expected[i][j]).abs() < 1e-7, "{m:?}");
            }
        }
    }

    #[test]
    fn inverse_axes_map_undoes_klippers() {
        let m = inverse_axes_map(Some("y, z, -x")).unwrap();
        // Klipper's output x is raw y: the inverse takes machine (1, 0, 0) back to raw (0, 1, 0)
        let raw = [
            dot3(&m[0], &[1., 0., 0.]),
            dot3(&m[1], &[1., 0., 0.]),
            dot3(&m[2], &[1., 0., 0.]),
        ];
        assert_eq!(raw, [0., 1., 0.]);
        assert!(inverse_axes_map(Some("x, y, z")).is_none());
    }

    use super::super::capture::Capture;
    use super::super::reference::{measurement, synthetic};

    const PULSES: [[f64; 3]; 2] = [[0.5, 0.56, 1500.], [0.86, 0.92, -1500.]];

    /// A move along `dir` in the accelerometer's frame, `scale` times the reference's pulses, with gravity `gravity`.
    fn segment(name: &str, seed: u64, dir: [f64; 3], scale: f64, gravity: [f64; 3]) -> Value {
        let pulses: Vec<[f64; 3]> = PULSES.iter().map(|p| [p[0], p[1], p[2] * scale]).collect();
        measurement(
            name,
            1600.,
            1.5,
            seed,
            json!({"noise": 60.0, "dir": dir, "pulses": pulses, "gravity": gravity}),
        )
    }

    fn run(moves: [([f64; 3], f64); 3], gravity: [f64; 3], current: Option<&str>) -> Output {
        let names = ["axesmap_X", "axesmap_Y", "axesmap_Z"];
        let specs: Vec<Value> = (0..3)
            .map(|i| segment(names[i], 31 + i as u64, moves[i].0, moves[i].1, gravity))
            .collect();
        let params = json!({"accel": 1500.0, "speed": 80.0, "segment_length": 30.0, "current_axes_map": current});
        analyze(&mut synthetic("axes_map", params, &specs, &[])).unwrap()
    }

    /// QIDI's mount: `axes_map: y, z, -x`, with accelerometer X pointing down, so it reads -g
    const QIDI_GRAVITY: [f64; 3] = [-9810., 0., 0.];

    #[test]
    fn a_qidi_mount_on_a_bed_in_z_printer_takes_z_from_gravity() {
        // The toolhead doesn't move in Z: that move is noise
        let out = run(
            [([0., 1., 0.], 1.), ([0., 0., 1.], 1.), ([1., 0., 0.], 0.)],
            QIDI_GRAVITY,
            None,
        );
        assert_eq!(out.data["formatted_direction_vector"], "y, z, -x", "{:?}", out.summary);
        assert_eq!(out.data["map_state"], "complete");
        assert_eq!(out.data["z_from_gravity"], true);
        assert_eq!(out.data["extrapolated_axis"], 2);
        assert!(out
            .summary
            .contains(&"Machine axis Z -> -x (computed from gravity)".to_string()));
        // Upstream's cross product of X and Y gives +x here
        assert_eq!(
            out.data["quality_status"]["status"], "ok",
            "{:?}",
            out.data["quality_status"]
        );
    }

    #[test]
    fn a_weak_z_that_repeats_x_is_noise() {
        // As Klipper reports it with QIDI's map: the Z move only wiggles what X reads, at a tenth of X's velocity
        let out = run(
            [([1., 0., 0.], 1.), ([0., 1., 0.], 1.), ([1., 0., 0.], 0.1)],
            [0., 0., 9810.],
            Some("y, z, -x"),
        );
        assert_eq!(out.data["formatted_direction_vector"], "y, z, -x", "{:?}", out.summary);
        assert_eq!(out.data["z_from_gravity"], true);
        assert!(out
            .summary
            .contains(&"    Your current axes_map configuration is already correct!".to_string()));
    }

    #[test]
    fn no_motion_suggests_no_map() {
        let out = run(
            [([1., 0., 0.], 0.), ([0., 1., 0.], 0.), ([0., 0., 1.], 0.)],
            [0., 0., 9810.],
            None,
        );
        assert_eq!(out.data["formatted_direction_vector"], "no motion seen");
        assert_eq!(out.data["map_state"], "no_motion");
        assert_eq!(out.data["rotation_matrix"], Value::Null);
        assert_eq!(out.data["quality_status"]["status"], "error");
        assert!(
            out.warnings.iter().any(|w| w.starts_with("No motion seen.")),
            "{:?}",
            out.warnings
        );
    }

    #[test]
    fn equal_directions_or_noise_moves_cant_be_determined() {
        // X and Y read the same accelerometer axis
        let same = run(
            [([1., 0., 0.], 1.), ([1., 0., 0.], 1.), ([0., 0., 1.], 1.)],
            [0., 0., 9810.],
            None,
        );
        assert_eq!(
            same.data["formatted_direction_vector"],
            "unable to determine correctly!"
        );
        assert_eq!(same.data["map_state"], "ambiguous");
        assert_eq!(same.data["rotation_matrix"], Value::Null);
        // Only X moves: upstream stops with an error
        let one = run(
            [([1., 0., 0.], 1.), ([0., 1., 0.], 0.), ([0., 0., 1.], 0.)],
            [0., 0., 9810.],
            None,
        );
        assert_eq!(one.data["map_state"], "ambiguous");
        let messages = one.data["quality_status"]["messages"].to_string();
        assert!(messages.contains("Multiple axes (2) have no signal"), "{messages}");
    }

    #[test]
    fn a_mirrored_reading_is_warned_about() {
        // Gravity between two axes can't give Z, so Z's own move counts, and it reads -z
        let tilted = [6937., 0., 6937.];
        let out = run(
            [([1., 0., 0.], 1.), ([0., 1., 0.], 1.), ([0., 0., -1.], 1.)],
            tilted,
            None,
        );
        assert_eq!(out.data["mirrored"], true);
        assert_eq!(out.data["formatted_direction_vector"], "x, y, -z");
        let messages = out.data["quality_status"]["messages"].to_string();
        assert!(messages.contains("looks mirrored"), "{messages}");
        let right = run(
            [([1., 0., 0.], 1.), ([0., 1., 0.], 1.), ([0., 0., 1.], 1.)],
            tilted,
            None,
        );
        assert_eq!(right.data["mirrored"], false);
    }

    #[test]
    fn confidence_counts_the_measured_axes_only() {
        // X and Y each lean a third onto another axis, a confidence of about 0.5. Upstream averages in the computed
        // Z's 0 and warns of low confidence.
        let out = run(
            [([0., 1., 0.3], 1.), ([0.3, 0., 1.], 1.), ([1., 0., 0.], 0.)],
            QIDI_GRAVITY,
            None,
        );
        assert_eq!(out.data["extrapolated_axis"], 2);
        let confidences = out.data["confidences"].as_array().unwrap();
        assert!(confidences[0].as_f64().unwrap() >= 0.5, "{confidences:?}");
        let messages = out.data["quality_status"]["messages"].to_string();
        assert!(!messages.contains("Low detection confidence"), "{messages}");
    }

    #[test]
    fn the_noise_verdict_follows_the_warning_limit() {
        // Upstream calls 400 mm/s² high at 1500 mm/s² and doesn't warn
        assert_eq!(noise_verdict(400., Some(1500.)), "fine");
        assert_eq!(noise_verdict(500., Some(1500.)), "high");
        assert_eq!(noise_verdict(1000., Some(1500.)), "too_high");
        assert_eq!(noise_verdict(400., None), "high");
    }

    /// A move of 300 mm/s² for 0.06 s each way, during which the toolhead tilts so that the accelerometer's X reads
    /// 60 mm/s² more from then on.
    fn settling_capture(rest: bool) -> Capture {
        let fs = 1600.;
        let mut samples = Vec::new();
        for (name, dir) in [("axesmap_X", 0), ("axesmap_Y", 1), ("axesmap_Z", 2)] {
            let mut s = Samples::default();
            for i in 0..2400 {
                let tau = i as f64 / fs;
                let mut a = [0., 0., 9810.];
                let push = if (0.5..0.56).contains(&tau) {
                    300.
                } else if (0.86..0.92).contains(&tau) {
                    -300.
                } else {
                    0.
                };
                a[dir] += push;
                if tau >= 0.71 {
                    a[0] += 60.;
                }
                s.t.push(100. + tau);
                s.x.push(a[0]);
                s.y.push(a[1]);
                s.z.push(a[2]);
            }
            samples.push((name.to_string(), s));
        }
        let records: Vec<Value> = if rest {
            ["axesmap_X", "axesmap_Y", "axesmap_Z"]
                .iter()
                .map(|m| json!({"m": m, "rest": [[100.0, 100.45], [100.97, 101.5]]}))
                .collect()
        } else {
            Vec::new()
        };
        let params = json!({"accel": 1500.0, "speed": 80.0, "segment_length": 30.0});
        let bytes = super::super::capture::write_with("axes_map", &params, &samples, &records, true);
        Capture::open(Box::new(std::io::Cursor::new(bytes))).unwrap()
    }

    #[test]
    fn rest_readings_before_and_after_keep_a_settling_tilt_out_of_the_move() {
        let with = analyze(&mut settling_capture(true)).unwrap();
        let without = analyze(&mut settling_capture(false)).unwrap();
        assert_eq!(with.data["rest_readings"], json!([true, true, true]));
        assert_eq!(without.data["rest_readings"], json!([false, false, false]));
        // The Y move reads Y alone with rest readings, and the settled tilt pulls it towards X without
        let error = |out: &Output| out.data["angle_errors"][1].as_f64().unwrap();
        assert!(error(&with) < 2., "{}", error(&with));
        assert!(error(&without) > 10., "{}", error(&without));
    }
}
