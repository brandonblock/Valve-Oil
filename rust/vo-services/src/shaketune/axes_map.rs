//! Shake&Tune's accelerometer axes map detection (`axes_map_computation.py`): which accelerometer axis, and which
//! way, each machine axis moves along.

use serde_json::{json, Value};

use super::capture::{Capture, Samples};
use super::dsp::{convolve, mean, median, Mode};
use super::Output;

const MACHINE_AXES: [&str; 3] = ["x", "y", "z"];
const NOISE_CONFIDENCE_THRESHOLD: f64 = 0.3;
const MIN_CONFIDENCE: f64 = 0.5;
const MAX_ANGLE_ERROR: f64 = 15.0;
const EXPECTED_GRAVITY: f64 = 9810.;
const GRAVITY_TOLERANCE: f64 = 0.20;
const FILTER_CUTOFF: f64 = 25.0;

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
    time: Vec<f64>,
    accel: [Vec<f64>; 3],
    velocity: [Vec<f64>; 3],
}

fn process_axis(data: &Samples, inverse: Option<&M3>) -> Axis {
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
    let velocity: Vec<Vec<f64>> = filtered.iter().map(|f| remove_drift(&integrate(f, &time))).collect();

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
        return "unable to determine correctly!".into();
    }
    parts.join(", ")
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
        axes[i] = Some(process_axis(&samples, inverse.as_ref()));
    }
    let mut axes: Vec<Axis> = axes
        .into_iter()
        .enumerate()
        .map(|(i, a)| a.ok_or_else(|| format!("Missing measurement for axis {}", MACHINE_AXES[i])))
        .collect::<Result<_, _>>()?;

    let gravity = mean(&axes.iter().map(|a| a.gravity).collect::<Vec<_>>());
    let noise = mean(&axes.iter().map(|a| a.noise_level).collect::<Vec<_>>());

    // A machine axis that doesn't move the accelerometer, as a bed slinger's
    let peak_mags: Vec<f64> = axes
        .iter()
        .map(|a| a.peak_velocities.iter().fold(0f64, |m, v| m.max(v.abs())))
        .collect();
    let threshold = peak_mags.iter().copied().fold(f64::NEG_INFINITY, f64::max) / 4.;
    let noise_axes: Vec<usize> = (0..3)
        .filter(|&i| axes[i].confidence < NOISE_CONFIDENCE_THRESHOLD && peak_mags[i] < threshold)
        .collect();
    let extrapolated = match noise_axes.len() {
        0 => None,
        1 => Some(noise_axes[0]),
        n => {
            return Err(format!(
                "Multiple axes ({n}) have no signal. Ensure accelerometer is properly mounted and moves with toolhead."
            ))
        }
    };
    if let Some(missing) = extrapolated {
        let good: Vec<usize> = (0..3).filter(|&i| i != missing).collect();
        let mut c = cross(&axes[good[0]].direction_vector, &axes[good[1]].direction_vector);
        if (good[0], good[1]) == (0, 2) {
            c = [-c[0], -c[1], -c[2]];
        }
        let l = norm(&c);
        let c = [c[0] / l, c[1] / l, c[2] / l];
        axes[missing].direction_vector = c;
        axes[missing].actual_direction = c;
        axes[missing].confidence = 0.;
        axes[missing].angle_error = 0.;
    }

    let raw: M3 = [
        axes[0].actual_direction,
        axes[1].actual_direction,
        axes[2].actual_direction,
    ];
    let rotation = orthonormalize(&raw);
    let euler = euler_xyz(&rotation);
    let directions: Vec<V3> = axes.iter().map(|a| a.direction_vector).collect();
    let confidences: Vec<f64> = axes.iter().map(|a| a.confidence).collect();
    let angle_errors: Vec<f64> = axes.iter().map(|a| a.angle_error).collect();

    // _validate_results
    let mut messages: Vec<String> = Vec::new();
    let mut status = "ok";
    let mut detected: Vec<usize> = directions.iter().map(argmax_abs).collect();
    detected.sort();
    detected.dedup();
    if detected.len() != 3 {
        status = "error";
        messages.push("Same accelerometer axis detected for multiple machine axes!".into());
    }
    let average_confidence = mean(&confidences);
    if average_confidence < MIN_CONFIDENCE {
        if status == "ok" {
            status = "warning";
        }
        messages.push(format!("Low detection confidence ({:.0}%)", average_confidence * 100.));
    }
    let max_angle = angle_errors.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    if max_angle > MAX_ANGLE_ERROR {
        if status == "ok" {
            status = "warning";
        }
        messages.push(format!("High angle error detected ({max_angle:.1} degrees)"));
    }
    let (low, high) = (
        EXPECTED_GRAVITY * (1. - GRAVITY_TOLERANCE),
        EXPECTED_GRAVITY * (1. + GRAVITY_TOLERANCE),
    );
    if !(low <= gravity && gravity <= high) {
        if status == "ok" {
            status = "warning";
        }
        messages.push(format!("Unusual gravity reading ({:.2} m/s^2)", gravity / 1000.));
    }
    if let Some(a) = accel.filter(|&a| a != 0.) {
        if noise > a * 0.3 {
            if status == "ok" {
                status = "warning";
            }
            messages.push(format!("High noise level ({noise:.0} mm/s^2)"));
        }
    }
    if status == "ok" {
        messages.push("Detection quality: GOOD".into());
    }
    let formatted = format_direction_vector(&directions);

    // _print_results
    if inverse.is_some() {
        out.say(&format!(
            "Note: An existing axes_map ({}) was detected and temporarily deactivated for analysis",
            current.as_deref().unwrap_or("")
        ));
    }
    for (i, machine) in MACHINE_AXES.iter().enumerate() {
        let dv = &directions[i];
        let k = argmax_abs(dv);
        let sign = if dv[k] > 0. { "+" } else { "-" };
        if Some(i) == extrapolated {
            out.say(&format!(
                "Machine axis {} -> {sign}{} (VIRTUAL: no accelerometer signal on this axis)",
                machine.to_uppercase(),
                MACHINE_AXES[k]
            ));
        } else {
            out.say(&format!(
                "Machine axis {} -> {sign}{} (angle error: {:.1} degrees)",
                machine.to_uppercase(),
                MACHINE_AXES[k],
                angle_errors[i]
            ));
        }
    }
    if let Some(i) = extrapolated {
        out.say(&format!(
            "    Note: It looks like your machine moves the bed on another axis (here: {}) like Voron Trident, \
             Switchwire, Ender3, etc.. Since there's no signal on this axis, the data is calculated from the other \
             two axes. That's why it's marked as \"virtual.\"",
            MACHINE_AXES[i].to_uppercase()
        ));
    }
    out.say(&format!(
        "Accelerometer Euler orientation: X={:.1}°, Y={:.1}°, Z={:.1}°",
        euler[0], euler[1], euler[2]
    ));
    let noise_status = if noise <= 350. {
        "Everything is fine"
    } else if noise <= 700. {
        "WARNING: noise is a bit high"
    } else {
        "ERROR: noise is too high!"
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
    if let Some(current) = &current {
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
        "accel": accel,
        "extrapolated_axis": extrapolated,
        "current_axes_map": current,
    });
    Ok(out)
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
}
