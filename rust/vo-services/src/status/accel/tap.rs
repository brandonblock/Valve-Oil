//! The tap test: the toolhead's resonances and their damping from one knock on it, with no motion.
//!
//! Once armed, it takes the 50–400 Hz band's RMS of the first 0.25 s as the baseline (the median of 20 ms windows,
//! so a knock in that time doesn't raise it). A knock is a 20 ms RMS above 8 × the baseline. The record runs from 50
//! ms before it to 1.5 s after. Its spectrum per axis is taken without a window, so the ringing's decay alone sets
//! each peak's half-power width, but only to twice the time the ringing took to sink into the noise: the rest is noise
//! that would only blur the peaks, and the ringing is long gone by then. No knock within 15 s ends the test without
//! one.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use crate::shaketune::dsp::PowerFft;

use super::stream::{find_peaks, Peak, Sample, MAX_PEAKS};

const BAND: (f64, f64) = (50., 400.);
const RMS_SECONDS: f64 = 0.02;
pub const BASELINE_SECONDS: f64 = 0.25;
/// The quietest baseline taken, in mm/s², under the chip's own noise, so a synthetic or dead-still signal doesn't
/// make every small change a knock.
const MIN_BASELINE: f64 = 2.;
const KNOCK: f64 = 8.;
/// The ringing has died away once a 20 ms window's RMS is under twice the noise's before the knock.
const SETTLED: f64 = 2.;
const BEFORE: f64 = 0.05;
const AFTER: f64 = 1.5;
pub const TIMEOUT: Duration = Duration::from_secs(15);
/// The record's spectrum is zero-padded to at least this many times its length, for bins finer than its width.
const PADDING: usize = 4;
const PEAK_RANGE: (f64, f64) = (5., 400.);

/// What a sample changed.
#[derive(Clone, Debug, PartialEq)]
pub enum Event {
    /// A knock: the record has started.
    Recording,
    /// The record has ended, and these are its resonances.
    Done(Vec<Peak>),
}

/// A second-order section (RBJ's cookbook filters), in transposed direct form II.
#[derive(Clone, Copy, Debug)]
struct Biquad {
    b: [f64; 3],
    a: [f64; 2],
    state: [f64; 2],
}

impl Biquad {
    fn new(rate: f64, cutoff: f64, high_pass: bool) -> Biquad {
        let omega = 2. * std::f64::consts::PI * cutoff / rate;
        let alpha = omega.sin() / (2. * std::f64::consts::FRAC_1_SQRT_2);
        let cos = omega.cos();
        let a0 = 1. + alpha;
        let b = if high_pass {
            [(1. + cos) / 2., -(1. + cos), (1. + cos) / 2.]
        } else {
            [(1. - cos) / 2., 1. - cos, (1. - cos) / 2.]
        };
        Biquad {
            b: b.map(|value| value / a0),
            a: [-2. * cos / a0, (1. - alpha) / a0],
            state: [0.; 2],
        }
    }

    /// Start as if `value` had always come in.
    fn settle(&mut self, value: f64) {
        let gain = self.b.iter().sum::<f64>() / (1. + self.a[0] + self.a[1]);
        let out = gain * value;
        self.state[1] = self.b[2] * value - self.a[1] * out;
        self.state[0] = self.b[1] * value - self.a[0] * out + self.state[1];
    }

    fn step(&mut self, value: f64) -> f64 {
        let out = self.b[0] * value + self.state[0];
        self.state[0] = self.b[1] * value - self.a[0] * out + self.state[1];
        self.state[1] = self.b[2] * value - self.a[1] * out;
        out
    }
}

enum Phase {
    /// Taking the baseline: the RMS of each whole window so far, and the sum of squares of the one going.
    Baseline(Vec<f64>, f64, usize),
    Armed,
    Recording,
    Finished,
}

pub struct Tap {
    armed_at: Instant,
    rate: f64,
    window: usize,
    filters: Option<[[Biquad; 2]; 3]>,
    phase: Phase,
    baseline: f64,
    /// The band's squared magnitude over the last 20 ms, and its sum.
    recent: VecDeque<f64>,
    recent_sum: f64,
    /// The samples of the last 50 ms and more, before a knock; the record, after one.
    record: VecDeque<Sample>,
    onset: f64,
}

impl Tap {
    /// A test armed at `now` on a stream at `rate`.
    pub fn new(now: Instant, rate: f64) -> Tap {
        Tap {
            armed_at: now,
            rate,
            window: ((RMS_SECONDS * rate).round() as usize).max(1),
            filters: None,
            phase: Phase::Baseline(Vec::new(), 0., 0),
            baseline: 0.,
            recent: VecDeque::new(),
            recent_sum: 0.,
            record: VecDeque::new(),
            onset: 0.,
        }
    }

    /// Whether the test has waited too long for a knock, or for its record to fill (the stream stopped).
    pub fn expired(&self, now: Instant) -> bool {
        let limit = match self.phase {
            Phase::Recording => TIMEOUT + Duration::from_secs_f64(AFTER + 3.),
            _ => TIMEOUT,
        };
        now.saturating_duration_since(self.armed_at) >= limit
    }

    /// Take in the next sample.
    pub fn feed(&mut self, sample: &Sample) -> Option<Event> {
        match self.phase {
            Phase::Recording => {
                self.record.push_back(*sample);
                if sample.time < self.onset + AFTER {
                    return None;
                }
                self.phase = Phase::Finished;
                return Some(Event::Done(self.analyze()));
            }
            Phase::Finished => return None,
            _ => {}
        }
        let rate = self.rate;
        let filters = self.filters.get_or_insert_with(|| {
            let mut filters = [[Biquad::new(rate, BAND.0, true), Biquad::new(rate, BAND.1, false)]; 3];
            for (axis, [high, low]) in filters.iter_mut().enumerate() {
                high.settle(sample.accel[axis]);
                low.settle(0.);
            }
            filters
        });
        let mut squared = 0.;
        for (axis, [high, low]) in filters.iter_mut().enumerate() {
            let band = low.step(high.step(sample.accel[axis]));
            squared += band * band;
        }
        self.record.push_back(*sample);
        while self
            .record
            .front()
            .is_some_and(|first| first.time < sample.time - 2. * BEFORE)
        {
            self.record.pop_front();
        }
        self.recent.push_back(squared);
        self.recent_sum += squared;
        if self.recent.len() > self.window {
            self.recent_sum -= self.recent.pop_front().unwrap_or(0.);
        }
        match &mut self.phase {
            Phase::Baseline(windows, sum, count) => {
                *sum += squared;
                *count += 1;
                if *count == self.window {
                    windows.push((*sum / *count as f64).sqrt());
                    (*sum, *count) = (0., 0);
                }
                if windows.len() as f64 * RMS_SECONDS >= BASELINE_SECONDS {
                    windows.sort_by(f64::total_cmp);
                    self.baseline = windows[windows.len() / 2].max(MIN_BASELINE);
                    self.phase = Phase::Armed;
                }
                None
            }
            Phase::Armed => {
                let rms = (self.recent_sum.max(0.) / self.recent.len() as f64).sqrt();
                if rms <= KNOCK * self.baseline {
                    return None;
                }
                self.onset = sample.time;
                while self
                    .record
                    .front()
                    .is_some_and(|first| first.time < self.onset - BEFORE)
                {
                    self.record.pop_front();
                }
                self.phase = Phase::Recording;
                Some(Event::Recording)
            }
            _ => None,
        }
    }

    /// The record's resonances: each axis's spectrum, with the rest before the knock taken off and the record cut at
    /// twice the time the ringing took to sink into the noise, zero-padded.
    fn analyze(&self) -> Vec<Peak> {
        let samples: Vec<&Sample> = self.record.iter().collect();
        if samples.len() < 2 * self.window {
            return Vec::new();
        }
        let span = samples[samples.len() - 1].time - samples[0].time;
        let rate = if span > 0. {
            (samples.len() - 1) as f64 / span
        } else {
            self.rate
        };
        let before = samples
            .iter()
            .take_while(|sample| sample.time < self.onset - RMS_SECONDS)
            .count()
            .max(1);
        let rest: Vec<f64> = (0..3)
            .map(|axis| samples[..before].iter().map(|sample| sample.accel[axis]).sum::<f64>() / before as f64)
            .collect();
        let magnitude = |sample: &Sample| -> f64 { (0..3).map(|axis| (sample.accel[axis] - rest[axis]).powi(2)).sum() };
        let noise = (samples[..before].iter().map(|sample| magnitude(sample)).sum::<f64>() / before as f64).sqrt();
        let onset = samples
            .iter()
            .position(|sample| sample.time >= self.onset)
            .unwrap_or(before);
        let quiet = samples[onset..]
            .chunks(self.window)
            .position(|chunk| {
                let rms = (chunk.iter().map(|sample| magnitude(sample)).sum::<f64>() / chunk.len() as f64).sqrt();
                rms < SETTLED * noise.max(MIN_BASELINE)
            })
            .unwrap_or(samples.len());
        let length = (onset + 2 * (quiet + 1) * self.window).min(samples.len());
        let size = (length * PADDING).next_power_of_two();
        let mut fft = PowerFft::new(size);
        let mut padded = vec![0.; size];
        let spectra: Vec<Vec<f64>> = (0..3)
            .map(|axis| {
                for (slot, sample) in padded.iter_mut().zip(&samples[..length]) {
                    *slot = sample.accel[axis] - rest[axis];
                }
                let mut power = vec![0.; size / 2 + 1];
                fft.power(&padded, &mut power);
                let scale = 2. / (rate * length as f64);
                power.iter().map(|value| value * scale).collect()
            })
            .collect();
        find_peaks(
            [&spectra[0], &spectra[1], &spectra[2]],
            rate / size as f64,
            PEAK_RANGE,
            MAX_PEAKS,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::super::stream::tests::Noise;
    use super::*;

    /// A mode's ringing after a knock: x(t) = A·e^(−ζωt)·sin(ω√(1−ζ²)·t), with ω its natural frequency.
    fn ringing(amplitude: f64, natural: f64, zeta: f64, t: f64) -> f64 {
        if t < 0. {
            return 0.;
        }
        let omega = 2. * std::f64::consts::PI * natural;
        amplitude * (-zeta * omega * t).exp() * (omega * (1. - zeta * zeta).sqrt() * t).sin()
    }

    /// The events of a tap test armed on `seconds` of 1600 Hz samples of `signal(t)` with noise of 20 mm/s² RMS
    /// on each axis and gravity on z.
    fn run(seconds: f64, seed: u64, signal: impl Fn(f64) -> [f64; 3]) -> Vec<Event> {
        let mut noise = Noise::new(seed);
        let mut tap = Tap::new(Instant::now(), 1600.);
        let mut events = Vec::new();
        for n in 0..(seconds * 1600.) as usize {
            let t = n as f64 / 1600.;
            let knock = signal(t);
            let sample = Sample {
                time: 1000. + t,
                accel: [
                    knock[0] + 20. * noise.gaussian(),
                    knock[1] + 20. * noise.gaussian(),
                    9810. + knock[2] + 20. * noise.gaussian(),
                ],
            };
            events.extend(tap.feed(&sample));
        }
        events
    }

    #[test]
    fn a_knock_gives_each_ringing_modes_frequency_and_damping() {
        let mut seed = 1;
        for natural in [30., 60., 120.] {
            for zeta in [0.05, 0.1, 0.15] {
                seed += 1;
                let events = run(4., seed, |t| [ringing(3000., natural, zeta, t - 1.), 0., 0.]);
                assert_eq!(events.len(), 2, "{natural} Hz ζ {zeta}: {events:?}");
                assert_eq!(events[0], Event::Recording);
                let Event::Done(peaks) = &events[1] else {
                    panic!("{events:?}")
                };
                let peak = &peaks[0];
                assert_eq!(peak.axis, 0, "{natural} Hz ζ {zeta}: {peaks:?}");
                assert!((peak.freq - natural).abs() < 1., "{natural} Hz ζ {zeta}: {peaks:?}");
                let found = peak.zeta.unwrap_or_else(|| panic!("{natural} Hz ζ {zeta}: {peaks:?}"));
                assert!((found - zeta).abs() / zeta < 0.1, "{natural} Hz ζ {zeta}: {peaks:?}");
            }
        }
    }

    #[test]
    fn modes_on_different_axes_are_told_apart() {
        let events = run(4., 99, |t| {
            [
                ringing(3000., 42., 0.06, t - 1.2),
                ringing(2000., 95., 0.1, t - 1.2),
                0.,
            ]
        });
        let Some(Event::Done(peaks)) = events.last() else {
            panic!("{events:?}")
        };
        assert!(peaks.len() >= 2, "{peaks:?}");
        let x = peaks.iter().find(|peak| peak.axis == 0).unwrap();
        let y = peaks.iter().find(|peak| peak.axis == 1).unwrap();
        assert!(
            (x.freq - 42.).abs() < 1. && (x.zeta.unwrap() - 0.06).abs() < 0.006,
            "{peaks:?}"
        );
        assert!(
            (y.freq - 95.).abs() < 1. && (y.zeta.unwrap() - 0.1).abs() < 0.01,
            "{peaks:?}"
        );
    }

    #[test]
    fn noise_alone_is_no_knock_and_the_test_ends_after_15_s() {
        assert_eq!(run(16., 7, |_| [0.; 3]), Vec::new());
        let armed = Instant::now();
        let tap = Tap::new(armed, 1600.);
        assert!(!tap.expired(armed + Duration::from_millis(14_900)));
        assert!(tap.expired(armed + TIMEOUT));
    }

    #[test]
    fn a_knock_while_the_baseline_is_taken_doesnt_raise_it() {
        let events = run(3.5, 11, |t| {
            [
                ringing(3000., 70., 0.08, t - 0.1) + ringing(3000., 70., 0.08, t - 1.5),
                0.,
                0.,
            ]
        });
        // The first knock, 0.1 s in, rang during the baseline; the second is heard.
        assert_eq!(events.first(), Some(&Event::Recording));
        let Some(Event::Done(peaks)) = events.last() else {
            panic!("{events:?}")
        };
        assert!((peaks[0].freq - 70.).abs() < 1., "{peaks:?}");
    }
}
