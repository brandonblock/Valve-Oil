// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `measure.py`'s stroke planning (`Runner.plan`, `speeds_for`) and `speeds.py`'s default speeds.

use super::lockin::FMAX_FRACTION;
use super::num::{fmt_g, pyround};

/// s of cruise wanted
pub const CRUISE_S: f64 = 1.0;
/// electrical periods of cruise wanted
pub const MIN_PERIODS: f64 = 30.0;
/// below this the speed is skipped
pub const MIN_PERIODS_HARD: f64 = 15.0;
pub const MIN_CRUISE_TIME: f64 = 0.08;
/// motor mm
pub const CRUISE_MAX: f64 = 300.0;
pub const MAX_CRUISE_TIME: f64 = 10.0;
pub const SETTLE_TRAVEL: f64 = 0.1;
pub const SETTLE_PRE: f64 = 0.1;
pub const SETTLE_POST: f64 = 0.05;
pub const CAL_FE: [f64; 12] = [
    25.0, 37.5, 50.0, 65.0, 80.0, 100.0, 125.0, 150.0, 187.5, 225.0, 275.0, 350.0,
];
pub const MAX_SPEEDS: usize = 15;
pub const CAL_SEC_PER_SPEED: f64 = 30.0;
pub const VER_SEC_PER_RUN: f64 = 2.1;

/// `VER_FE`: 10 electrical frequencies from 12.5 to 350 Hz, evenly spaced on a log axis.
pub fn ver_fe() -> Vec<f64> {
    (0..10).map(|i| pyround(12.5 * 28f64.powf(i as f64 / 9.0), 2)).collect()
}

/// `default_speeds`: motor speeds (mm/s) of electrical frequencies.
pub fn default_speeds(period: f64, fe: &[f64]) -> Vec<f64> {
    fe.iter().map(|f| pyround(f * period, 1)).collect()
}

/// What the planning needs of the session and of a motor.
#[derive(Debug, Clone)]
pub struct Geometry {
    pub name: String,
    pub period: f64,
    pub u: [f64; 3],
    pub un: f64,
    /// stroke acceleration, motor mm/s²
    pub accel: f64,
    /// toolhead speed limit in the motor's direction
    pub vlim: f64,
    /// samples/s, for the measurable band
    pub fs: f64,
    pub max_speed: f64,
    pub max_velocity: f64,
    pub center: [f64; 2],
    pub lo: [f64; 2],
    pub hi: [f64; 2],
}

impl Geometry {
    pub fn fmax(&self) -> f64 {
        FMAX_FRACTION * self.fs
    }

    pub fn measurable(&self, h: u32, v: f64) -> bool {
        h as f64 * v / self.period <= self.fmax()
    }

    /// `Runner.plan`: the motor travel (mm) of one stroke at `v`, or why it can't be measured.
    pub fn plan(&self, v: f64, cruise_s: f64) -> Result<f64, String> {
        let kv = self.vlim;
        let vlim = self.max_speed.min(kv);
        if v * self.un > vlim + 1e-6 {
            let what = if vlim == self.max_speed {
                "MAX_SPEED"
            } else if kv >= self.max_velocity - 1e-6 {
                "max_velocity"
            } else {
                "the kinematics' limit in this direction"
            };
            return Err(format!("toolhead speed {:.0} > {what} {vlim:.0}", v * self.un));
        }
        let mut half = f64::INFINITY;
        for i in 0..2 {
            if self.u[i].abs() > 1e-9 {
                let room = (self.center[i] - self.lo[i]).min(self.hi[i] - self.center[i]);
                half = half.min(room / self.u[i].abs());
            }
        }
        let ramp = v * v / self.accel;
        if MIN_PERIODS_HARD * self.period / v > MAX_CRUISE_TIME {
            return Err(format!(
                "too slow: {} electrical periods take more than {:.0} s at {} mm/s (at least {:.1} mm/s)",
                MIN_PERIODS_HARD as i64,
                MAX_CRUISE_TIME,
                fmt_g(v),
                MIN_PERIODS_HARD * self.period / MAX_CRUISE_TIME
            ));
        }
        let cruise = (cruise_s * v)
            .max(MIN_PERIODS * self.period)
            .min(CRUISE_MAX)
            .min(2.0 * half - ramp)
            .min(MAX_CRUISE_TIME * v);
        if cruise < MIN_PERIODS_HARD * self.period || cruise / v < MIN_CRUISE_TIME {
            let need = ramp + (MIN_PERIODS_HARD * self.period).max(MIN_CRUISE_TIME * v);
            return Err(format!(
                "not enough travel in the calibration area: {:.0} mm of motor travel around the centre X{:.0} Y{:.0}, \
                 {need:.0} mm needed",
                (2.0 * half).max(0.0),
                self.center[0],
                self.center[1]
            ));
        }
        Ok(ramp + cruise)
    }

    /// A stroke of `length` motor mm in direction `dir` through the centre: toolhead start and end.
    pub fn stroke(&self, dir: i32, length: f64) -> ([f64; 2], [f64; 2]) {
        let s = dir as f64;
        let c = self.center;
        let start = [c[0] - self.u[0] * s * length / 2.0, c[1] - self.u[1] * s * length / 2.0];
        let end = [c[0] + self.u[0] * s * length / 2.0, c[1] + self.u[1] * s * length / 2.0];
        (start, end)
    }

    /// The cruise in seconds from the stroke move's start: after the ramp up, for the stroke's constant-speed part.
    pub fn cruise_window(&self, v: f64, length: f64) -> (f64, f64) {
        let ramp_time = v / self.accel;
        let cruise = length - v * v / self.accel;
        (ramp_time, ramp_time + cruise / v)
    }
}

/// `speeds_for`: (speed, stroke length) of each usable speed, the skipped speeds with their reasons, or why none is.
#[allow(clippy::type_complexity)]
pub fn speeds_for(
    m: &Geometry,
    given: Option<&[f64]>,
    default_fe: &[f64],
) -> Result<(Vec<(f64, f64)>, Vec<(f64, String)>), String> {
    let speeds = match given {
        Some(given) => {
            let mut s = given.to_vec();
            s.sort_by(f64::total_cmp);
            s
        }
        None => default_speeds(m.period, default_fe),
    };
    let (mut out, mut skipped) = (Vec::new(), Vec::new());
    for &v in &speeds {
        match m.plan(v, CRUISE_S) {
            Ok(delta) => out.push((v, delta)),
            Err(why) => skipped.push((v, why)),
        }
    }
    if out.is_empty() {
        let first = skipped
            .first()
            .map(|s| s.1.clone())
            .unwrap_or_else(|| "no speeds given".into());
        let hint = if first.starts_with("not enough travel") {
            "move the calibration centre away from the edge of the calibration area, or raise ACCEL="
        } else {
            "lower the speeds or raise MAX_SPEED= / max_velocity"
        };
        return Err(format!(
            "{}: no usable calibration speed - all {} speeds skipped, the lowest one ({:.0} mm/s) because: {first}. \
             Fix: {hint}",
            m.name,
            speeds.len(),
            speeds.first().copied().unwrap_or(0.0)
        ));
    }
    Ok((out, skipped))
}

#[cfg(test)]
mod tests {
    use super::*;

    pub fn geometry() -> Geometry {
        Geometry {
            name: "stepper_x".into(),
            period: 0.78,
            u: [0.5, 0.5, 0.0],
            un: (0.5f64 * 0.5 + 0.5 * 0.5).sqrt(),
            accel: 4000.0,
            vlim: 500.0,
            fs: 1600.0,
            max_speed: 250.0,
            max_velocity: 500.0,
            center: [162.0, 162.0],
            lo: [10.0, 10.0],
            hi: [316.0, 310.0],
        }
    }

    #[test]
    fn default_speeds_follow_upstream() {
        assert_eq!(
            default_speeds(0.78, &CAL_FE),
            [19.5, 29.2, 39.0, 50.7, 62.4, 78.0, 97.5, 117.0, 146.2, 175.5, 214.5, 273.0]
        );
        assert_eq!(
            default_speeds(0.78, &ver_fe()),
            [9.8, 14.1, 20.4, 29.6, 42.9, 62.1, 89.9, 130.2, 188.5, 273.0]
        );
    }

    #[test]
    fn a_stroke_stays_inside_the_area() {
        let mut m = geometry();
        m.center = [20.0, 162.0];
        let (plan, skipped) = speeds_for(&m, None, &CAL_FE).unwrap();
        for (v, length) in &plan {
            for dir in [1, -1] {
                let (a, b) = m.stroke(dir, *length);
                for p in [a, b] {
                    assert!(p[0] >= m.lo[0] - 1e-9 && p[0] <= m.hi[0] + 1e-9, "{v} {p:?}");
                    assert!(p[1] >= m.lo[1] - 1e-9 && p[1] <= m.hi[1] + 1e-9, "{v} {p:?}");
                }
            }
        }
        assert!(
            skipped.iter().all(|(_, why)| why.starts_with("not enough travel")),
            "{skipped:?}"
        );
        assert!(!skipped.is_empty());
        m.center = [12.0, 162.0];
        let error = speeds_for(&m, None, &CAL_FE).unwrap_err();
        assert!(error.contains("no usable calibration speed"), "{error}");
    }

    #[test]
    fn the_cruise_follows_the_ramp() {
        let m = geometry();
        let length = m.plan(39.0, CRUISE_S).unwrap();
        let (t0, t1) = m.cruise_window(39.0, length);
        assert!((t0 - 39.0 / 4000.0).abs() < 1e-12);
        assert!((t1 - t0 - 1.0).abs() < 1e-9);
    }
}
