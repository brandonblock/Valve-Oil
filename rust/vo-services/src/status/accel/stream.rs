//! The live stream's data. `VOA1` datagrams from `vo_shaketune` come in, and the frames Valve Oil UI's Motion tab
//! draws go out: spectra, traces, and peaks, laid out as `ui/src/components/tune/motion/live-protocol.ts` reads them
//! (the OpenSpec change `tune-motion-live`, "Interfaces between the parts").

use std::collections::VecDeque;
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant};

use rustfft::num_complex::Complex;
use rustfft::{Fft, FftPlanner};
use serde_json::{json, Value};

use crate::shaketune::dsp::kaiser;

pub const MAGIC: &[u8; 4] = b"VOA1";
/// Frame types, the first byte of each binary frame.
pub const SPECTRUM: u8 = 1;
pub const TRACES: u8 = 2;
/// The spectrum's window: 1.28 s at the chip's 1600 Hz, in 0.78 Hz bins.
pub const WINDOW: usize = 2048;
/// Spectra reach this far, whatever the sample rate.
const MAX_FREQ: f64 = 400.;
const NOMINAL_RATE: f64 = 1600.;
/// Traces are cut to a quarter of the sample rate, 400 Hz.
const DECIMATION: usize = 4;
/// The traces' low-pass filter: a Hamming-windowed sinc cutting at 0.1 of the sample rate, 160 Hz.
const TRACE_TAPS: usize = 33;
const TRACE_CUTOFF: f64 = 0.1;
/// mm/s² per trace unit.
const TRACE_SCALE: f64 = 4.;
/// A spectrum and traces go out for each 0.1 s of new samples. A little less is enough, so batches of about 0.1 s
/// each bring one.
const FRAME_SECONDS: f64 = 0.09;
/// Peaks go out with every fifth spectrum, from the mean of the spectra since the last.
const SPECTRA_PER_PEAKS: usize = 5;
const PEAK_RANGE: (f64, f64) = (5., 200.);
const PEAK_THRESHOLD: f64 = 12.;
/// The weakest peak listed, as a share of the strongest's power.
const MIN_SHARE: f64 = 0.01;
/// The levels, as shares of a peak's power, its frequency is read at.
const CENTRE_LEVELS: [f64; 5] = [0.3, 0.4, 0.5, 0.6, 0.7];
pub const MAX_PEAKS: usize = 4;
/// A gap this long between samples starts the window over.
const GAP_SECONDS: f64 = 0.25;
/// Samples kept: the spectrum's window, with room.
const RING: usize = 4096;
pub const AXES: [&str; 3] = ["x", "y", "z"];

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Sample {
    /// Klipper's print time.
    pub time: f64,
    /// x, y and z in mm/s².
    pub accel: [f64; 3],
}

/// One datagram: a batch of samples with the stream's state when it was sent.
#[derive(Clone, Debug, PartialEq)]
pub struct Batch {
    pub sequence: u32,
    /// The test's excitation frequency at the batch's last sample, NaN when none.
    pub frequency: f64,
    /// Klipper's running counts of the chip's read errors and overflows.
    pub errors: u32,
    pub overflows: u32,
    /// The running measurement, such as `X` or `vib_an45_00sp12_50`, empty when idle.
    pub phase: String,
    pub samples: Vec<Sample>,
}

struct Reader<'a>(&'a [u8]);

impl<'a> Reader<'a> {
    fn take(&mut self, count: usize) -> Option<&'a [u8]> {
        if self.0.len() < count {
            return None;
        }
        let (head, rest) = self.0.split_at(count);
        self.0 = rest;
        Some(head)
    }

    fn array<const N: usize>(&mut self) -> Option<[u8; N]> {
        self.take(N)?.try_into().ok()
    }
}

/// A datagram's batch: magic `VOA1`, `u32` sequence, `f64` frequency, `u32` errors, `u32` overflows, `u16` phase
/// length and the phase, `u32` sample count, then per sample `f64` print time and `f32` x, y and z, little-endian.
/// None for anything else.
#[cfg(test)]
pub fn parse(data: &[u8]) -> Option<Batch> {
    let mut batch = Batch {
        sequence: 0,
        frequency: f64::NAN,
        errors: 0,
        overflows: 0,
        phase: String::new(),
        samples: Vec::new(),
    };
    parse_into(data, &mut batch).then_some(batch)
}

/// [`parse`] into `batch`, reusing its buffers. False, with `batch` left unspecified, for anything else.
pub fn parse_into(data: &[u8], batch: &mut Batch) -> bool {
    parse_fields(data, batch).is_some()
}

fn parse_fields(data: &[u8], batch: &mut Batch) -> Option<()> {
    let mut reader = Reader(data);
    if reader.take(4)? != MAGIC {
        return None;
    }
    let sequence = u32::from_le_bytes(reader.array()?);
    let frequency = f64::from_le_bytes(reader.array()?);
    let errors = u32::from_le_bytes(reader.array()?);
    let overflows = u32::from_le_bytes(reader.array()?);
    let phase_length = u16::from_le_bytes(reader.array()?) as usize;
    let phase = String::from_utf8_lossy(reader.take(phase_length)?);
    let count = u32::from_le_bytes(reader.array()?) as usize;
    if reader.0.len() != count.checked_mul(20)? {
        return None;
    }
    batch.sequence = sequence;
    batch.frequency = frequency;
    batch.errors = errors;
    batch.overflows = overflows;
    batch.phase.clear();
    batch.phase.push_str(&phase);
    batch.samples.clear();
    batch.samples.extend(reader.0.chunks_exact(20).map(|chunk| {
        let axis = |at: usize| f64::from(f32::from_le_bytes(chunk[at..at + 4].try_into().unwrap()));
        Sample {
            time: f64::from_le_bytes(chunk[..8].try_into().unwrap()),
            accel: [axis(8), axis(12), axis(16)],
        }
    }));
    Some(())
}

/// A batch as `vo_shaketune` sends it.
#[cfg(test)]
pub fn encode(batch: &Batch) -> Vec<u8> {
    let mut out = MAGIC.to_vec();
    out.extend_from_slice(&batch.sequence.to_le_bytes());
    out.extend_from_slice(&batch.frequency.to_le_bytes());
    out.extend_from_slice(&batch.errors.to_le_bytes());
    out.extend_from_slice(&batch.overflows.to_le_bytes());
    out.extend_from_slice(&(batch.phase.len() as u16).to_le_bytes());
    out.extend_from_slice(batch.phase.as_bytes());
    out.extend_from_slice(&(batch.samples.len() as u32).to_le_bytes());
    for sample in &batch.samples {
        out.extend_from_slice(&sample.time.to_le_bytes());
        for value in sample.accel {
            out.extend_from_slice(&(value as f32).to_le_bytes());
        }
    }
    out
}

/// A power as a spectrum frame carries it: `round(1000 × (log10(power) + 10))` within 0–65535, 0 for no power.
///
/// Twenty thousand of these a second were a fifth of the stream's work through libm's `log10`, so the logarithm is
/// the exponent's and the mantissa's from a table of 256 steps, read between steps linearly: within 3e-6 of a
/// binary order, a thousandth of a level.
pub fn level(power: f64) -> u16 {
    const STEPS: usize = 256;
    static LOG2: OnceLock<[f64; STEPS + 1]> = OnceLock::new();
    if power.is_nan() || power <= 0. {
        return 0;
    }
    if power.is_infinite() {
        return 65535;
    }
    let bits = power.to_bits();
    let exponent = (bits >> 52) as i64;
    if exponent == 0 {
        // Below 1e-307: far under the scale.
        return 0;
    }
    let table = LOG2.get_or_init(|| std::array::from_fn(|step| (1. + step as f64 / STEPS as f64).log2()));
    let fraction = (bits & 0x000f_ffff_ffff_ffff) as f64 / (1u64 << 52) as f64 * STEPS as f64;
    let step = (fraction as usize).min(STEPS - 1);
    let within = fraction - step as f64;
    let log2 = (exponent - 1023) as f64 + table[step] + within * (table[step + 1] - table[step]);
    (1000. * (log2 * std::f64::consts::LOG10_2 + 10.))
        .round()
        .clamp(0., 65535.) as u16
}

/// A spectrum frame's fields.
#[derive(Clone, Debug, PartialEq)]
pub struct Spectrum {
    pub bin_width: f32,
    pub rate: f32,
    /// NaN when no test frequency is set.
    pub frequency: f32,
    pub errors: u32,
    pub overflows: u32,
    pub dropped: u32,
    pub sequence: u32,
    /// x, y, z, and their sum, as [`level`]s, each as long as the others.
    pub levels: [Vec<u16>; 4],
    pub phase: String,
}

impl Spectrum {
    /// Type 1: a 32-byte header (`u8` type, `u8` flags with bit 0 for a set frequency, `u16` bin count, `f32` bin
    /// width, `f32` sample rate, `f32` frequency, `u32` errors, overflows, dropped datagrams and frame sequence), the
    /// bins of x, y, z and the sum as `u16`, and the phase after its `u8` length. Little-endian.
    pub fn encode(&self) -> Vec<u8> {
        let bins = self.levels[0].len();
        let phase = truncate(&self.phase, 255);
        let mut out = Vec::with_capacity(32 + 8 * bins + 1 + phase.len());
        out.push(SPECTRUM);
        out.push(u8::from(!self.frequency.is_nan()));
        out.extend_from_slice(&(bins as u16).to_le_bytes());
        out.extend_from_slice(&self.bin_width.to_le_bytes());
        out.extend_from_slice(&self.rate.to_le_bytes());
        out.extend_from_slice(&self.frequency.to_le_bytes());
        for count in [self.errors, self.overflows, self.dropped, self.sequence] {
            out.extend_from_slice(&count.to_le_bytes());
        }
        for axis in &self.levels {
            put_values(&mut out, axis.iter().map(|value| value.to_le_bytes()));
        }
        out.push(phase.len() as u8);
        out.extend_from_slice(phase.as_bytes());
        out
    }
}

/// A traces frame's fields.
#[derive(Clone, Debug, PartialEq)]
pub struct Traces {
    pub rate: f32,
    /// The print time of the last sample.
    pub time: f64,
    /// x, y and z in units of 4 mm/s², each as long as the others.
    pub values: [Vec<i16>; 3],
}

impl Traces {
    /// Type 2: a 16-byte header (`u8` type, `u8` axes (3), `u16` count, `f32` rate, `f64` print time of the last
    /// sample), then the x, y and z values as `i16`. Little-endian.
    pub fn encode(&self) -> Vec<u8> {
        let count = self.values[0].len();
        let mut out = Vec::with_capacity(16 + 6 * count);
        out.push(TRACES);
        out.push(3);
        out.extend_from_slice(&(count as u16).to_le_bytes());
        out.extend_from_slice(&self.rate.to_le_bytes());
        out.extend_from_slice(&self.time.to_le_bytes());
        for axis in &self.values {
            put_values(&mut out, axis.iter().map(|value| value.to_le_bytes()));
        }
        out
    }
}

/// Append two-byte values in one step: a value at a time through `extend_from_slice` is a call per value.
fn put_values(out: &mut Vec<u8>, values: impl ExactSizeIterator<Item = [u8; 2]>) {
    let start = out.len();
    out.resize(start + 2 * values.len(), 0);
    for (slot, value) in out[start..].chunks_exact_mut(2).zip(values) {
        slot.copy_from_slice(&value);
    }
}

/// `text` cut to at most `limit` bytes at a character's end.
fn truncate(text: &str, limit: usize) -> &str {
    let mut end = text.len().min(limit);
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    &text[..end]
}

/// |X_k|² of `n` real values for the first bins, from one complex FFT of n/2 points: the even values as the real
/// parts and the odd as the imaginary, separated after (the usual real-input FFT). It gives
/// [`crate::shaketune::dsp::PowerFft`]'s values for half its work, which the printers feel ten times a second.
struct RealPower {
    half: usize,
    fft: Arc<dyn Fft<f64>>,
    buffer: Vec<Complex<f64>>,
    scratch: Vec<Complex<f64>>,
    /// e^(−2πik/n) for k in 0..=n/2.
    twiddles: Vec<Complex<f64>>,
}

impl RealPower {
    fn new(n: usize) -> RealPower {
        let half = n / 2;
        let fft = FftPlanner::new().plan_fft_forward(half);
        let scratch = vec![Complex::new(0., 0.); fft.get_inplace_scratch_len()];
        let twiddles = (0..=half)
            .map(|k| Complex::from_polar(1., -2. * std::f64::consts::PI * k as f64 / n as f64))
            .collect();
        RealPower {
            half,
            fft,
            buffer: vec![Complex::new(0., 0.); half],
            scratch,
            twiddles,
        }
    }

    /// The power of bins 0 up to `out`'s length (at most n/2 + 1) of `input`, n values.
    fn power(&mut self, input: &[f64], out: &mut [f64]) {
        for (slot, pair) in self.buffer.iter_mut().zip(input.chunks_exact(2)) {
            *slot = Complex::new(pair[0], pair[1]);
        }
        self.fft.process_with_scratch(&mut self.buffer, &mut self.scratch);
        let half = self.half;
        let (first, rest) = self.buffer.split_first().expect("an FFT of at least one point");
        for (k, slot) in out.iter_mut().enumerate().take(half + 1) {
            // Z wraps around: Z[half] is Z[0].
            let z = if k == 0 || k == half { *first } else { rest[k - 1] };
            let mirror = if k == 0 || k == half {
                *first
            } else {
                rest[half - k - 1]
            }
            .conj();
            let even = (z + mirror) * 0.5;
            let odd = (z - mirror) * Complex::new(0., -0.5);
            *slot = (even + self.twiddles[k] * odd).norm_sqr();
        }
    }
}

/// Klipper's `ShaperCalibrate._psd` of exactly one window: the mean removed, a Kaiser window (β 6), and the power
/// scaled by the window's energy and the sample rate, doubled but for the first and last bins. It is
/// [`crate::shaketune::dsp::psd`] for one window, with the window and the FFT made once.
pub struct Welch {
    n: usize,
    window: Vec<f64>,
    energy: f64,
    fft: RealPower,
    segment: Vec<f64>,
}

impl Welch {
    pub fn new(n: usize) -> Welch {
        let window = kaiser(n, 6.);
        let energy = window.iter().map(|w| w * w).sum();
        Welch {
            n,
            window,
            energy,
            fft: RealPower::new(n),
            segment: vec![0.; n],
        }
    }

    /// The power spectrum of `n` values at `rate`, in (unit)²/Hz, into `out`, up to its length.
    pub fn psd(&mut self, values: &[f64], rate: f64, out: &mut [f64]) {
        // Four sums at once, which the cores add side by side instead of each waiting on the last.
        let mut sums = [0.; 4];
        for chunk in values.chunks_exact(4) {
            for (sum, value) in sums.iter_mut().zip(chunk) {
                *sum += value;
            }
        }
        let rest: f64 = values.chunks_exact(4).remainder().iter().sum();
        let mean = (sums.iter().sum::<f64>() + rest) / self.n as f64;
        for ((slot, value), weight) in self.segment.iter_mut().zip(values).zip(&self.window) {
            *slot = weight * (value - mean);
        }
        self.fft.power(&self.segment, out);
        let factor = 1. / self.energy / rate;
        let last = self.n / 2;
        for (k, slot) in out.iter_mut().enumerate() {
            *slot *= factor * if k > 0 && k < last { 2. } else { 1. };
        }
    }
}

/// A resonance found in a spectrum.
#[derive(Clone, Debug, PartialEq)]
pub struct Peak {
    pub axis: usize,
    /// The natural frequency, from the spectrum's maximum and the damping.
    pub freq: f64,
    pub zeta: Option<f64>,
    /// The spectrum's maximum, in (mm/s²)²/Hz.
    pub power: f64,
}

impl Peak {
    pub fn json(&self) -> Value {
        json!({
            "axis": AXES[self.axis],
            "freq": (self.freq * 100.).round() / 100.,
            "zeta": self.zeta.map(|zeta| (zeta * 10000.).round() / 10000.),
            "power": self.power,
        })
    }
}

pub fn peaks_json(peaks: &[Peak]) -> Value {
    Value::Array(peaks.iter().map(Peak::json).collect())
}

/// Up to `limit` resonances of the spectra of x, y and z (bins `bin_width` apart from 0 Hz) between `low` and
/// `high` Hz, the strongest first: local maxima above 12 × the median of their axis in that range. Each must also
/// fall to half its power on both sides before rising above it, and have at least 1% of the strongest one's power,
/// so the ripples on a peak's flanks and a window's side lobes aren't taken for resonances. A peak inside a stronger
/// one's half-power band, on any axis, is the same resonance and isn't listed again.
pub fn find_peaks(spectra: [&[f64]; 3], bin_width: f64, (low, high): (f64, f64), limit: usize) -> Vec<Peak> {
    let mut found = Vec::new();
    for (axis, psd) in spectra.iter().enumerate() {
        let first = ((low / bin_width).ceil() as usize).max(1);
        let last = ((high / bin_width).floor() as usize).min(psd.len().saturating_sub(2));
        if last < first + 2 {
            continue;
        }
        let mut range = psd[first..=last].to_vec();
        range.sort_by(f64::total_cmp);
        let median = if range.len() % 2 == 1 {
            range[range.len() / 2]
        } else {
            (range[range.len() / 2 - 1] + range[range.len() / 2]) / 2.
        };
        let threshold = PEAK_THRESHOLD * median;
        for index in first..=last {
            let power = psd[index];
            if power > threshold
                && power > 0.
                && power >= psd[index - 1]
                && power > psd[index + 1]
                && prominent(psd, index)
            {
                found.push(peak_at(axis, psd, index, bin_width));
            }
        }
    }
    found.sort_by(|a, b| b.power.total_cmp(&a.power));
    let floor = found.first().map_or(0., |strongest| strongest.power * MIN_SHARE);
    let mut peaks: Vec<Peak> = Vec::new();
    for peak in found {
        if peaks.len() == limit || peak.power < floor {
            break;
        }
        let separate = peaks.iter().all(|stronger| {
            let half_width = (stronger.freq * stronger.zeta.unwrap_or(0.)).max(2. * bin_width);
            (peak.freq - stronger.freq).abs() >= half_width
        });
        if separate {
            peaks.push(peak);
        }
    }
    peaks
}

/// Whether the value at `index` falls to half on both sides before anything rises above it.
fn prominent(psd: &[f64], index: usize) -> bool {
    let (peak, half) = (psd[index], psd[index] / 2.);
    let falls = |mut values: Box<dyn Iterator<Item = &f64> + '_>| {
        values
            .find(|value| **value <= half || **value > peak)
            .is_some_and(|value| *value <= half)
    };
    falls(Box::new(psd[..index].iter().rev())) && falls(Box::new(psd[index + 1..].iter()))
}

/// The peak at `index`, with its damping from the half-power points and its natural frequency.
///
/// A single mode's power spectrum peaks at fp = fn·√(1 − 2ζ²), and the two points at any one level below the peak,
/// f1 and f2, lie where (f1² + f2²) / 2 = fp². That is read at several levels on the flanks, which noise moves far
/// less than it moves a broad peak's flat top. Without them, the maximum is placed between bins by a parabola.
fn peak_at(axis: usize, psd: &[f64], index: usize, bin_width: f64) -> Peak {
    let (before, power, after) = (psd[index - 1], psd[index], psd[index + 1]);
    let curve = before - 2. * power + after;
    let offset = if curve < 0. {
        (0.5 * (before - after) / curve).clamp(-0.5, 0.5)
    } else {
        0.
    };
    let maximum = (index as f64 + offset) * bin_width;
    let centres: Vec<f64> = CENTRE_LEVELS
        .iter()
        .filter_map(|level| crossings(psd, index, *level))
        .map(|(low, high)| ((low * low + high * high) / 2.).sqrt() * bin_width)
        .collect();
    let half = crossings(psd, index, 0.5);
    let (Some((low, high)), false) = (half, centres.is_empty()) else {
        return Peak {
            axis,
            freq: maximum,
            zeta: None,
            power,
        };
    };
    let peak = centres.iter().sum::<f64>() / centres.len() as f64;
    let zeta = damping((high - low) * bin_width / peak);
    let freq = match zeta {
        Some(zeta) if 2. * zeta * zeta < 1. => peak / (1. - 2. * zeta * zeta).sqrt(),
        _ => peak,
    };
    Peak {
        axis,
        freq,
        zeta,
        power,
    }
}

/// The points either side of the peak at `index` where the power falls to `level` of it, in bins, placed between
/// bins linearly. None when either side reaches the spectrum's end first, or turns up towards another peak by 10% of
/// this one.
fn crossings(psd: &[f64], index: usize, level: f64) -> Option<(f64, f64)> {
    let peak = psd[index];
    let half = peak * level;
    let side = |step: isize| -> Option<f64> {
        let mut lowest = peak;
        let mut at = index;
        loop {
            let next = at.checked_add_signed(step).filter(|next| *next < psd.len())?;
            let value = psd[next];
            if value <= half {
                let fraction = (psd[at] - half) / (psd[at] - value);
                return Some(at as f64 + step as f64 * fraction);
            }
            if value > lowest + 0.1 * peak {
                return None;
            }
            lowest = lowest.min(value);
            at = next;
        }
    };
    Some((side(-1)?, side(1)?))
}

/// A single mode's damping ratio from its half-power bandwidth over its peak frequency (as Shake&Tune's
/// `compute_mechanical_parameters` takes it).
fn damping(bandwidth: f64) -> Option<f64> {
    let b2 = bandwidth * bandwidth;
    let denominator = 4. + 4. * b2 - b2 * b2;
    if denominator <= 0. {
        return None;
    }
    let rest = 0.5 - (1. / denominator).sqrt();
    (rest >= 0. && rest.is_finite()).then(|| rest.sqrt())
}

/// Batches played out a tenth of a second of samples at a time, so the 0.5 s batches Valve Oil's Klipper sends still
/// make ten frames a second. A backlog of more than a second is played at once, so the view never lags further.
#[derive(Default)]
pub struct Playout {
    queue: VecDeque<Batch>,
    next: Option<Instant>,
    /// Pieces' sample buffers handed back by [`Playout::recycle`], so a stream allocates none once running. musl's
    /// allocator maps and unmaps a buffer this size on every allocation and free otherwise.
    spare: Vec<Vec<Sample>>,
}

const TICK: Duration = Duration::from_millis(100);
const BACKLOG: usize = 10;

impl Playout {
    /// Queue a batch, cut into pieces of 0.1 s at `rate`, each with the batch's sequence and state.
    pub fn add(&mut self, batch: &Batch, rate: f64, now: Instant) {
        let size = ((rate * TICK.as_secs_f64()).round() as usize).max(1);
        for chunk in batch.samples.chunks(size) {
            let mut piece = self.spare.pop().unwrap_or_default();
            piece.clear();
            piece.extend_from_slice(chunk);
            self.queue.push_back(Batch {
                sequence: batch.sequence,
                frequency: batch.frequency,
                errors: batch.errors,
                overflows: batch.overflows,
                phase: batch.phase.clone(),
                samples: piece,
            });
        }
        self.next.get_or_insert(now);
    }

    /// Take back a piece [`Playout::due`] handed out, to reuse its buffer.
    pub fn recycle(&mut self, batch: Batch) {
        if self.spare.len() < BACKLOG {
            self.spare.push(batch.samples);
        }
    }

    /// The pieces due at `now`.
    pub fn due(&mut self, now: Instant) -> Vec<Batch> {
        let mut out = Vec::new();
        while self.queue.len() > BACKLOG {
            out.extend(self.queue.pop_front());
        }
        while let Some(next) = self.next.filter(|next| *next <= now) {
            let Some(batch) = self.queue.pop_front() else {
                self.next = None;
                break;
            };
            out.push(batch);
            // A tick missed by more than one starts the beat over.
            self.next = Some(if now - next > TICK { now + TICK } else { next + TICK });
        }
        if self.queue.is_empty() && self.next.is_some_and(|next| next <= now) {
            self.next = None;
        }
        out
    }

    /// How long until the next piece is due, at most `limit`.
    pub fn wait(&self, now: Instant, limit: Duration) -> Duration {
        match self.next {
            Some(next) if !self.queue.is_empty() => next.saturating_duration_since(now).min(limit),
            _ => limit,
        }
    }
}

/// A frame for the viewers.
#[derive(Clone, Debug, PartialEq)]
pub enum Frame {
    Binary(Vec<u8>),
    Text(Value),
}

/// The traces' low-pass filter and decimation, carried across batches.
struct Decimator {
    taps: Vec<f64>,
    /// Each axis's last values, each kept twice, at `at` and `at + TRACE_TAPS`, so the last TRACE_TAPS are always
    /// one slice. None before the first sample.
    history: Option<[[f64; 2 * TRACE_TAPS]; 3]>,
    at: usize,
    count: usize,
    values: [Vec<i16>; 3],
    time: f64,
}

impl Decimator {
    fn new() -> Decimator {
        let middle = (TRACE_TAPS - 1) as f64 / 2.;
        let mut taps: Vec<f64> = (0..TRACE_TAPS)
            .map(|n| {
                let x = n as f64 - middle;
                let sinc = if x == 0. {
                    2. * TRACE_CUTOFF
                } else {
                    (2. * std::f64::consts::PI * TRACE_CUTOFF * x).sin() / (std::f64::consts::PI * x)
                };
                let hamming = 0.54 - 0.46 * (2. * std::f64::consts::PI * n as f64 / (TRACE_TAPS - 1) as f64).cos();
                sinc * hamming
            })
            .collect();
        let sum: f64 = taps.iter().sum();
        taps.iter_mut().for_each(|tap| *tap /= sum);
        Decimator {
            taps,
            history: None,
            at: 0,
            count: 0,
            values: Default::default(),
            time: 0.,
        }
    }

    fn reset(&mut self) {
        self.history = None;
        self.count = 0;
    }

    fn push(&mut self, sample: &Sample) {
        // The filter starts as if the first value had always been there, so gravity doesn't ring it.
        let history = self
            .history
            .get_or_insert_with(|| sample.accel.map(|value| [value; 2 * TRACE_TAPS]));
        self.at = (self.at + 1) % TRACE_TAPS;
        for (history, value) in history.iter_mut().zip(sample.accel) {
            history[self.at] = value;
            history[self.at + TRACE_TAPS] = value;
        }
        self.count += 1;
        if self.count < DECIMATION {
            return;
        }
        self.count = 0;
        let last = self.at + 1..self.at + 1 + TRACE_TAPS;
        for (values, history) in self.values.iter_mut().zip(history.iter()) {
            let filtered: f64 = history[last.clone()]
                .iter()
                .zip(&self.taps)
                .map(|(value, tap)| value * tap)
                .sum();
            values.push((filtered / TRACE_SCALE).round().clamp(-32768., 32767.) as i16);
        }
        self.time = sample.time;
    }
}

/// The stream's analysis: the samples of the last few seconds and what goes out from them.
pub struct Analyzer {
    ring: VecDeque<Sample>,
    sequence: Option<u32>,
    dropped: u32,
    frequency: f64,
    errors: u32,
    overflows: u32,
    phase: String,
    /// Samples since the last frames.
    fresh: usize,
    spectra: u32,
    welch: Welch,
    /// The last window, an axis at a time.
    window: [Vec<f64>; 3],
    psd: [Vec<f64>; 3],
    decimator: Decimator,
    /// The sum of the spectra since the last peaks, and how many.
    peak_sum: [Vec<f64>; 3],
    peak_count: usize,
    /// The spectrum frame's levels and the traces' values between frames, kept to reuse their buffers.
    levels: [Vec<u16>; 4],
    spare_traces: [Vec<i16>; 3],
}

impl Default for Analyzer {
    fn default() -> Analyzer {
        Analyzer {
            ring: VecDeque::with_capacity(RING),
            sequence: None,
            dropped: 0,
            frequency: f64::NAN,
            errors: 0,
            overflows: 0,
            phase: String::new(),
            fresh: 0,
            spectra: 0,
            welch: Welch::new(WINDOW),
            window: Default::default(),
            psd: Default::default(),
            decimator: Decimator::new(),
            peak_sum: Default::default(),
            peak_count: 0,
            levels: Default::default(),
            spare_traces: Default::default(),
        }
    }
}

impl Analyzer {
    /// The sample rate measured over the last window, or the chip's 1600 Hz before there is one.
    pub fn rate(&self) -> f64 {
        let count = self.ring.len().min(WINDOW);
        if count < 2 {
            return NOMINAL_RATE;
        }
        let span = self.ring[self.ring.len() - 1].time - self.ring[self.ring.len() - count].time;
        let rate = (count - 1) as f64 / span;
        if rate.is_finite() && rate > 0. {
            rate
        } else {
            NOMINAL_RATE
        }
    }

    /// The samples kept, oldest first.
    pub fn recent(&self) -> impl DoubleEndedIterator<Item = &Sample> {
        self.ring.iter()
    }

    /// Take in a batch, and add to `out` what goes to the viewers.
    pub fn push(&mut self, batch: &Batch, out: &mut Vec<Frame>) {
        match self.sequence {
            Some(last) if batch.sequence > last => self.dropped += batch.sequence - last - 1,
            _ => {}
        }
        self.sequence = Some(batch.sequence);
        self.frequency = batch.frequency;
        self.errors = batch.errors;
        self.overflows = batch.overflows;
        self.phase.clone_from(&batch.phase);
        for &sample in &batch.samples {
            if self
                .ring
                .back()
                .is_some_and(|last| !(0.0..GAP_SECONDS).contains(&(sample.time - last.time)))
            {
                // A gap, such as after a pause: the window starts over.
                self.ring.clear();
                self.decimator.reset();
                self.fresh = 0;
            }
            if self.ring.len() == RING {
                self.ring.pop_front();
            }
            self.ring.push_back(sample);
            self.decimator.push(&sample);
            self.fresh += 1;
        }
        let rate = self.rate();
        if (self.fresh as f64) < FRAME_SECONDS * rate {
            return;
        }
        self.fresh = 0;
        if !self.decimator.values[0].is_empty() {
            let values = std::mem::replace(&mut self.decimator.values, std::mem::take(&mut self.spare_traces));
            let traces = Traces {
                rate: (rate / DECIMATION as f64) as f32,
                time: self.decimator.time,
                values,
            };
            out.push(Frame::Binary(traces.encode()));
            self.spare_traces = traces.values;
            self.spare_traces.iter_mut().for_each(Vec::clear);
        }
        if self.ring.len() >= WINDOW {
            out.push(Frame::Binary(self.spectrum(rate)));
            if self.peak_count == SPECTRA_PER_PEAKS {
                let bin_width = rate / WINDOW as f64;
                let count = self.peak_count as f64;
                let mean: Vec<Vec<f64>> = self
                    .peak_sum
                    .iter()
                    .map(|sum| sum.iter().map(|value| value / count).collect())
                    .collect();
                let peaks = find_peaks([&mean[0], &mean[1], &mean[2]], bin_width, PEAK_RANGE, MAX_PEAKS);
                out.push(Frame::Text(json!({"type": "peaks", "peaks": peaks_json(&peaks)})));
                self.peak_sum.iter_mut().for_each(Vec::clear);
                self.peak_count = 0;
            }
        }
    }

    /// The spectrum frame of the last window, which also goes into the next peaks.
    fn spectrum(&mut self, rate: f64) -> Vec<u8> {
        let bin_width = rate / WINDOW as f64;
        let bins = (((MAX_FREQ / bin_width) + 1e-9).floor() as usize + 1).min(WINDOW / 2 + 1);
        let start = self.ring.len() - WINDOW;
        for (axis, (psd, values)) in self.psd.iter_mut().zip(&mut self.window).enumerate() {
            values.clear();
            values.extend(self.ring.range(start..).map(|sample| sample.accel[axis]));
            psd.resize(bins, 0.);
            self.welch.psd(values, rate, psd);
        }
        let mut levels = std::mem::take(&mut self.levels);
        levels.iter_mut().for_each(Vec::clear);
        for bin in 0..bins {
            let powers = [self.psd[0][bin], self.psd[1][bin], self.psd[2][bin]];
            for (axis, power) in powers.iter().enumerate() {
                levels[axis].push(level(*power));
            }
            levels[3].push(level(powers.iter().sum()));
        }
        for (sum, psd) in self.peak_sum.iter_mut().zip(&self.psd) {
            if sum.len() != psd.len() {
                sum.clear();
                sum.resize(psd.len(), 0.);
            }
            sum.iter_mut().zip(psd).for_each(|(sum, value)| *sum += value);
        }
        self.peak_count += 1;
        self.spectra = self.spectra.wrapping_add(1);
        let spectrum = Spectrum {
            bin_width: bin_width as f32,
            rate: rate as f32,
            frequency: self.frequency as f32,
            errors: self.errors,
            overflows: self.overflows,
            dropped: self.dropped,
            sequence: self.spectra,
            levels,
            phase: std::mem::take(&mut self.phase),
        };
        let frame = spectrum.encode();
        self.levels = spectrum.levels;
        self.phase = spectrum.phase;
        frame
    }
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use crate::shaketune::dsp::psd;
    use vo_common::pyjson;

    /// A deterministic noise source: xorshift and Box–Muller.
    pub struct Noise(u64);

    impl Noise {
        pub fn new(seed: u64) -> Noise {
            Noise(seed.max(1))
        }

        fn uniform(&mut self) -> f64 {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            ((self.0 >> 11) as f64 + 0.5) / (1u64 << 53) as f64
        }

        pub fn gaussian(&mut self) -> f64 {
            let (u, v) = (self.uniform(), self.uniform());
            (-2. * u.ln()).sqrt() * (2. * std::f64::consts::PI * v).cos()
        }
    }

    /// Batches of 160 samples at 1600 Hz from `signal(t)`, starting at print time `start`.
    pub fn batches(start: f64, seconds: f64, signal: &mut dyn FnMut(f64) -> [f64; 3]) -> Vec<Batch> {
        let total = (seconds * 1600.).round() as usize;
        (0..total)
            .collect::<Vec<_>>()
            .chunks(160)
            .enumerate()
            .map(|(sequence, indices)| Batch {
                sequence: sequence as u32,
                frequency: f64::NAN,
                errors: 0,
                overflows: 0,
                phase: String::new(),
                samples: indices
                    .iter()
                    .map(|&n| {
                        let time = start + n as f64 / 1600.;
                        Sample {
                            time,
                            accel: signal(time - start),
                        }
                    })
                    .collect(),
            })
            .collect()
    }

    #[test]
    fn datagrams_parse_and_anything_else_is_refused() {
        let batch = Batch {
            sequence: 7,
            frequency: 42.5,
            errors: 1,
            overflows: 2,
            phase: "X".into(),
            samples: vec![
                Sample {
                    time: 10.5,
                    accel: [1., -2., 9810.],
                },
                Sample {
                    time: 10.500625,
                    accel: [0.5, 0.25, -0.125],
                },
            ],
        };
        let bytes = encode(&batch);
        assert_eq!(bytes.len(), 4 + 4 + 8 + 4 + 4 + 2 + 1 + 4 + 2 * 20);
        assert_eq!(parse(&bytes), Some(batch));
        assert_eq!(parse(&bytes[..bytes.len() - 1]), None);
        assert_eq!(parse(&[bytes.as_slice(), &[0]].concat()), None);
        assert_eq!(parse(b"VOA2"), None);
        assert_eq!(parse(b""), None);
    }

    #[test]
    fn levels_are_thousandths_of_a_decade_above_1e_minus_10() {
        assert_eq!(level(1.), 10000);
        assert_eq!(level(100.), 12000);
        assert_eq!(level(1e-10), 0);
        assert_eq!(level(1e-11), 0);
        assert_eq!(level(0.), 0);
        assert_eq!(level(f64::NAN), 0);
        assert_eq!(level(f64::INFINITY), 65535);
        assert_eq!(level(2.), 10301);
        assert_eq!(level(f64::MIN_POSITIVE / 2.), 0);
        // Within a thousandth of a decade of libm's, so a level differs by at most one where it rounds.
        let mut power: f64 = 1e-12;
        while power < 1e60 {
            let exact = 1000. * (power.log10() + 10.);
            let fast = f64::from(level(power));
            assert!((fast - exact.round().clamp(0., 65535.)).abs() <= 1., "{power}");
            assert!(
                !(0. ..=65535.).contains(&exact) || (fast - exact).abs() <= 0.5005,
                "{power}: {fast} {exact}"
            );
            power *= 1.0137;
        }
    }

    #[test]
    fn one_window_is_klippers_psd() {
        let mut noise = Noise::new(3);
        let values: Vec<f64> = (0..WINDOW)
            .map(|n| 100. * (n as f64 * 0.3).sin() + noise.gaussian() + 9810.)
            .collect();
        let (_, expected) = psd(&values, 1600., WINDOW);
        let mut found = vec![0.; WINDOW / 2 + 1];
        Welch::new(WINDOW).psd(&values, 1600., &mut found);
        for (a, b) in found.iter().zip(&expected) {
            assert!((a - b).abs() <= 1e-9 * b.abs().max(1e-6), "{a} {b}");
        }
    }

    #[test]
    fn frames_are_laid_out_as_the_ui_reads_them() {
        let spectrum = Spectrum {
            bin_width: 0.78125,
            rate: 1600.,
            frequency: f32::NAN,
            errors: 1,
            overflows: 2,
            dropped: 3,
            sequence: 4,
            levels: [vec![1, 2], vec![3, 4], vec![5, 6], vec![7, 8]],
            phase: "é".into(),
        };
        let bytes = spectrum.encode();
        assert_eq!(bytes.len(), 32 + 16 + 1 + 2);
        assert_eq!(&bytes[..4], &[1, 0, 2, 0]);
        assert_eq!(f32::from_le_bytes(bytes[4..8].try_into().unwrap()), 0.78125);
        assert!(f32::from_le_bytes(bytes[12..16].try_into().unwrap()).is_nan());
        assert_eq!(u32::from_le_bytes(bytes[28..32].try_into().unwrap()), 4);
        assert_eq!(&bytes[32..36], &[1, 0, 2, 0]);
        assert_eq!(&bytes[44..48], &[7, 0, 8, 0]);
        assert_eq!(&bytes[48..], &[2, 0xC3, 0xA9]);
        let set = Spectrum {
            frequency: 42.,
            ..spectrum
        };
        assert_eq!(set.encode()[1], 1);
        let traces = Traces {
            rate: 400.,
            time: 12.25,
            values: [vec![1, -1], vec![2, -2], vec![3, -3]],
        };
        let bytes = traces.encode();
        assert_eq!(bytes.len(), 16 + 12);
        assert_eq!(&bytes[..4], &[2, 3, 2, 0]);
        assert_eq!(f64::from_le_bytes(bytes[8..16].try_into().unwrap()), 12.25);
        assert_eq!(&bytes[16..20], &[1, 0, 0xFF, 0xFF]);
        assert_eq!(truncate(&"é".repeat(200), 255).len(), 254);
    }

    fn decode_spectrum(bytes: &[u8]) -> (f64, Vec<Vec<f64>>) {
        let bins = u16::from_le_bytes([bytes[2], bytes[3]]) as usize;
        let bin_width = f64::from(f32::from_le_bytes(bytes[4..8].try_into().unwrap()));
        let axes = (0..4)
            .map(|axis| {
                (0..bins)
                    .map(|bin| {
                        let at = 32 + 2 * (axis * bins + bin);
                        let level = u16::from_le_bytes([bytes[at], bytes[at + 1]]);
                        if level == 0 {
                            0.
                        } else {
                            10f64.powf(f64::from(level) / 1000. - 10.)
                        }
                    })
                    .collect()
            })
            .collect();
        (bin_width, axes)
    }

    #[test]
    fn a_sine_shows_at_its_frequency_with_its_power() {
        let mut noise = Noise::new(5);
        let mut analyzer = Analyzer::default();
        let mut frames = Vec::new();
        // 1000 mm/s² at 62.3 Hz on y, gravity on z, a little noise on every axis.
        for batch in batches(100., 3., &mut |t| {
            [
                noise.gaussian(),
                1000. * (2. * std::f64::consts::PI * 62.3 * t).sin() + noise.gaussian(),
                9810. + noise.gaussian(),
            ]
        }) {
            analyzer.push(&batch, &mut frames);
        }
        let spectra: Vec<&Vec<u8>> = frames
            .iter()
            .filter_map(|frame| match frame {
                Frame::Binary(bytes) if bytes[0] == SPECTRUM => Some(bytes),
                _ => None,
            })
            .collect();
        let traces = frames
            .iter()
            .filter(|frame| matches!(frame, Frame::Binary(bytes) if bytes[0] == TRACES))
            .count();
        // A frame of each for each 0.1 s, spectra once a window has filled.
        assert_eq!(traces, 30);
        assert_eq!(spectra.len(), 30 - 12);
        let (bin_width, axes) = decode_spectrum(spectra.last().unwrap());
        assert!((bin_width - 0.78125).abs() < 1e-4, "{bin_width}");
        assert_eq!(axes[0].len(), 513);
        let peak = (0..axes[1].len())
            .max_by(|a, b| axes[1][*a].total_cmp(&axes[1][*b]))
            .unwrap();
        assert!(
            (peak as f64 * bin_width - 62.3).abs() <= bin_width,
            "{}",
            peak as f64 * bin_width
        );
        // A sine of amplitude A carries A²/2 of power.
        let power: f64 = axes[1][peak - 6..=peak + 6].iter().sum::<f64>() * bin_width;
        assert!((power / 500_000. - 1.).abs() < 0.05, "{power}");
        let peaks = frames
            .iter()
            .filter_map(|frame| match frame {
                Frame::Text(value) => Some(value.clone()),
                _ => None,
            })
            .next_back()
            .unwrap();
        assert_eq!(peaks["type"], "peaks");
        assert_eq!(peaks["peaks"].as_array().unwrap().len(), 1, "{peaks}");
        assert_eq!(peaks["peaks"][0]["axis"], "y");
        assert!(
            (peaks["peaks"][0]["freq"].as_f64().unwrap() - 62.3).abs() < 0.5,
            "{peaks}"
        );
    }

    #[test]
    fn traces_follow_the_signal_at_400_hz() {
        let mut analyzer = Analyzer::default();
        let mut frames = Vec::new();
        for batch in batches(5., 0.5, &mut |t| {
            [400. * (2. * std::f64::consts::PI * 10. * t).sin(), 0., 9810.]
        }) {
            analyzer.push(&batch, &mut frames);
        }
        let Frame::Binary(last) = frames.last().unwrap() else {
            panic!()
        };
        assert_eq!(last[0], TRACES);
        assert_eq!(u16::from_le_bytes([last[2], last[3]]), 40);
        assert_eq!(f32::from_le_bytes(last[4..8].try_into().unwrap()), 400.);
        assert_eq!(f64::from_le_bytes(last[8..16].try_into().unwrap()), 5. + 799. / 1600.);
        let value = |axis: usize, index: usize| {
            i16::from_le_bytes([last[16 + 2 * (axis * 40 + index)], last[17 + 2 * (axis * 40 + index)]])
        };
        // Gravity passes the filter unchanged; a 10 Hz sine passes with its 10-sample delay.
        assert_eq!(value(2, 0), 2453);
        assert_eq!(value(1, 39), 0);
        let peak = (0..40).map(|index| value(0, index)).max().unwrap();
        assert!((98..=101).contains(&peak), "{peak}");
    }

    #[test]
    fn gaps_in_the_sequence_are_counted_and_gaps_in_time_start_over() {
        let mut analyzer = Analyzer::default();
        let mut frames = Vec::new();
        let mut all = batches(0., 2., &mut |_| [0., 0., 9810.]);
        all.remove(3);
        all.remove(5);
        for batch in all {
            analyzer.push(&batch, &mut frames);
        }
        assert_eq!(analyzer.dropped, 2);
        let mut later = batches(50., 0.2, &mut |_| [0., 0., 9810.]);
        later[0].sequence = 100;
        later[1].sequence = 101;
        for batch in later {
            analyzer.push(&batch, &mut frames);
        }
        assert_eq!(analyzer.dropped, 2 + 100 - 19 - 1);
        assert_eq!(analyzer.recent().count(), 320);
    }

    #[test]
    fn peaks_carry_their_damping() {
        // A single mode's power spectrum: fn 48 Hz, ζ 0.1, in 0.1 Hz bins.
        let bin_width = 0.1;
        let mode: Vec<f64> = (0..4000)
            .map(|bin| {
                let r = bin as f64 * bin_width / 48.;
                1. / ((1. - r * r).powi(2) + (0.2 * r).powi(2))
            })
            .collect();
        let flat = vec![1e-3; 4000];
        let peaks = find_peaks([&flat, &mode, &flat], bin_width, (5., 200.), 4);
        assert_eq!(peaks.len(), 1);
        assert_eq!(peaks[0].axis, 1);
        assert!((peaks[0].freq - 48.).abs() < 0.05, "{:?}", peaks[0]);
        assert!((peaks[0].zeta.unwrap() - 0.1).abs() < 0.002, "{:?}", peaks[0]);
        assert_eq!(peaks[0].json()["axis"], "y");
    }

    /// The analysis's cost: `cargo test --release -- --ignored analysis_cost --nocapture`, under `/usr/bin/time -l`
    /// on a Mac for the instructions it retires.
    #[test]
    #[ignore]
    fn analysis_cost() {
        let mut noise = Noise::new(8);
        let all = batches(0., 600., &mut |t| {
            [
                300. * (2. * std::f64::consts::PI * 47. * t).sin() + 20. * noise.gaussian(),
                20. * noise.gaussian(),
                9810. + 20. * noise.gaussian(),
            ]
        });
        let mut analyzer = Analyzer::default();
        let mut frames = Vec::new();
        let started = Instant::now();
        let mut bytes = 0;
        // With VO_COST_BASELINE set, only the samples are made, for the instructions that takes.
        if std::env::var_os("VO_COST_BASELINE").is_some() {
            println!("{} batches made", all.len());
            return;
        }
        for batch in all {
            analyzer.push(&batch, &mut frames);
            for frame in frames.drain(..) {
                bytes += match frame {
                    Frame::Binary(bytes) => bytes.len(),
                    Frame::Text(value) => pyjson::dumps_compact(&value).len(),
                };
            }
        }
        println!("600 s of samples in {:?}, {bytes} bytes of frames", started.elapsed());
    }

    #[test]
    fn half_second_batches_play_out_a_tenth_at_a_time() {
        let start = Instant::now();
        let mut playout = Playout::default();
        let mut batch = batches(0., 0.5, &mut |_| [0., 0., 9810.]).remove(0);
        batch.samples = batches(0., 0.5, &mut |_| [0., 0., 9810.])
            .into_iter()
            .flat_map(|batch| batch.samples)
            .collect();
        batch.sequence = 9;
        playout.add(&batch, 1600., start);
        let at = |ms: u64| start + Duration::from_millis(ms);
        let sizes = |due: Vec<Batch>| due.iter().map(|batch| batch.samples.len()).collect::<Vec<_>>();
        assert_eq!(sizes(playout.due(at(0))), [160]);
        assert_eq!(playout.wait(at(30), Duration::from_secs(1)), Duration::from_millis(70));
        assert_eq!(sizes(playout.due(at(99))), [0usize; 0]);
        assert_eq!(sizes(playout.due(at(100))), [160]);
        // A late tick plays one, and the beat starts over from it.
        assert_eq!(sizes(playout.due(at(450))), [160]);
        assert_eq!(sizes(playout.due(at(549))), [0usize; 0]);
        let last = playout.due(at(550));
        assert_eq!(sizes(last.clone()), [160]);
        assert_eq!(last[0].sequence, 9);
        assert_eq!(sizes(playout.due(at(650))), [160]);
        assert_eq!(playout.wait(at(700), Duration::from_secs(1)), Duration::from_secs(1));
        // More than a second behind: the backlog goes at once.
        for _ in 0..3 {
            let mut batch = batches(0., 0.5, &mut |_| [0., 0., 9810.]).remove(0);
            batch.samples = (0..800).map(|_| batch.samples[0]).collect();
            playout.add(&batch, 1600., at(700));
        }
        assert_eq!(playout.due(at(700)).len(), 5);
        assert_eq!(playout.due(at(750)).len(), 1);
    }

    const FIXTURE: &str = "src/status/accel/testdata/live-frames.json";

    fn hex(bytes: &[u8]) -> String {
        bytes.iter().map(|byte| format!("{byte:02x}")).collect()
    }

    /// Frames as vo-status sends them, each with what it decodes to, for Valve Oil UI's decoder tests
    /// (`ui/src/components/tune/motion/live-protocol.ts`). A frequency that isn't set decodes to null.
    fn fixture() -> Value {
        let spectrum = Spectrum {
            bin_width: 0.78125,
            rate: 1600.5,
            frequency: 42.5,
            errors: 3,
            overflows: 1,
            dropped: 7,
            sequence: 1234,
            levels: [
                vec![0, 10000, 12345, 65535],
                vec![1, 2, 3, 4],
                vec![9000, 9500, 10000, 10500],
                vec![12346, 12346, 12346, 65535],
            ],
            phase: "vib_an45_00sp12_50".into(),
        };
        let idle = Spectrum {
            frequency: f32::NAN,
            sequence: 1235,
            levels: [vec![10000, 0], vec![0, 0], vec![20000, 1], vec![20000, 1]],
            phase: String::new(),
            ..spectrum.clone()
        };
        let traces = Traces {
            rate: 400.,
            time: 1234.5625,
            values: [
                vec![0, 1, -1, 32767],
                vec![-32768, 100, -100, 0],
                vec![2453, 2452, 2454, 2453],
            ],
        };
        let decoded_spectrum = |spectrum: &Spectrum| {
            json!({
                "type": SPECTRUM,
                "frequency_set": !spectrum.frequency.is_nan(),
                "bins": spectrum.levels[0].len(),
                "bin_width": spectrum.bin_width,
                "rate": spectrum.rate,
                "frequency": if spectrum.frequency.is_nan() { Value::Null } else { json!(spectrum.frequency) },
                "errors": spectrum.errors,
                "overflows": spectrum.overflows,
                "dropped": spectrum.dropped,
                "sequence": spectrum.sequence,
                "x": spectrum.levels[0],
                "y": spectrum.levels[1],
                "z": spectrum.levels[2],
                "sum": spectrum.levels[3],
                "phase": spectrum.phase,
            })
        };
        let text = [
            json!({"type": "state", "state": "streaming", "reason": null}),
            json!({"type": "state", "state": "printing", "reason": "A print is running or paused."}),
            json!({"type": "peaks", "peaks": [
                {"axis": "x", "freq": 42.13, "zeta": 0.071, "power": 1520.5},
                {"axis": "z", "freq": 101.5, "zeta": null, "power": 12.25},
            ]}),
            json!({"type": "tap", "state": "armed"}),
            json!({"type": "tap", "state": "done", "peaks": [{"axis": "y", "freq": 55.2, "zeta": 0.0832, "power": 98000.0}]}),
            json!({"type": "tap", "state": "none"}),
        ];
        json!({
            "binary": [
                {"name": "spectrum during a test", "hex": hex(&spectrum.encode()), "decoded": decoded_spectrum(&spectrum)},
                {"name": "spectrum with no test", "hex": hex(&idle.encode()), "decoded": decoded_spectrum(&idle)},
                {"name": "traces", "hex": hex(&traces.encode()), "decoded": {
                    "type": TRACES,
                    "axes": 3,
                    "count": traces.values[0].len(),
                    "rate": traces.rate,
                    "time": traces.time,
                    "x": traces.values[0],
                    "y": traces.values[1],
                    "z": traces.values[2],
                }},
            ],
            "text": text.iter().map(|message| json!({
                "text": pyjson::dumps_compact(message),
                "decoded": message,
            })).collect::<Vec<_>>(),
        })
    }

    /// The fixture is what vo-status sends. `VO_WRITE_LIVE_FIXTURE=1 cargo test` rewrites it after a change.
    #[test]
    fn the_ui_fixture_is_current() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(FIXTURE);
        let expected = pyjson::dumps_indented(&fixture(), 2, false) + "\n";
        if std::env::var_os("VO_WRITE_LIVE_FIXTURE").is_some() {
            std::fs::write(&path, &expected).unwrap();
        }
        assert_eq!(
            std::fs::read_to_string(&path).unwrap_or_default(),
            expected,
            "{FIXTURE} is stale"
        );
    }
}
