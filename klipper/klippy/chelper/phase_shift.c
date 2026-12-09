// Step-timing phase correction: a per-stepper position filter
//
// Adapted for Valve Oil from phase_correction/phase_sk.c of
// klipper-phase-correction (https://github.com/tetsu97/klipper-phase-correction,
// commit f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7), Copyright (C) tetsu97.
// Its correction model follows Prusa's Buddy firmware phase stepping (GPLv3).
// Upstream wraps a stepper_kinematics. Here the same math is a position
// filter that itersolve applies (itersolve_set_position_filter), so the
// stepper's own kinematics, input shaper included, stay in place.
//
// shift(pos, v) = gain(|v|) * sum_h mag_h,dir(|v|) * sin(h*angle + pha_h,dir(|v|))
// angle = angle0 + k*(pos - origin)     (electrical angle, rad)
//
// 'pos' is the motor position the filter is given. itersolve passes the
// stepper's position plus the filter offset that MCU_stepper keeps equal to
// its MCU position offset, so 'pos' is mcu_position * step_dist and stays
// valid across set_position() and set_stepper_kinematics().
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <math.h>    // floor, sin, fabs
#include <stdlib.h>  // calloc, free
#include "compiler.h" // __visible
#include "itersolve.h" // itersolve_set_position_filter
#include "phase_shift.h" // phase_shift_alloc

#define PS_MAXH 8            // harmonic slots
#define PS_NSPD 16           // speed points per table
#define PS_2PI 6.283185307179586
// The motor velocity window. itersolve takes a backward difference over this
// time on the stepper's (shaped) trajectory, across move boundaries. It is
// short against the correction's own period (>= 1 ms at the highest speeds)
// and long against the solver's time resolution. itersolve extends the
// stepper's post-active window by it, so the trapq keeps the history the
// difference reads.
#define PS_VELOCITY_DT .000020
// Sine table with linear interpolation. The error is below
// (2pi/4096)^2/8 = 3e-7 of the amplitude, far below a microstep, and it is
// cheaper than sin() several times per step, harmonic and direction.
#define PS_LUT_BITS 12
#define PS_LUT_SIZE (1 << PS_LUT_BITS)

struct ps_table {
    int n;
    // The segment the last lookup found. Only the stepper's own thread
    // looks up while it generates steps.
    int hint;
    double v[PS_NSPD], mag[PS_NSPD], pha[PS_NSPD];  // mm/s, mm, rad
    double inv_dv[PS_NSPD];      // 1 / (v[j] - v[j - 1])
};

struct phase_shift {
    int nh, h[PS_MAXH];
    int mute;                    // homing or probing move, no shift
    double origin, angle0, k;
    double vmin, vfull, vfade0, vfade1, vband;
    // Reciprocals of the gain and direction ramps' widths, as multiplying
    // costs less than dividing for every step
    double inv_full, inv_fade, inv_band;
    struct ps_table t[2][PS_MAXH];  // [dir 0=neg,1=pos][harmonic slot]
};

static float ps_sin_lut[PS_LUT_SIZE + 1];
static int ps_lut_ready;

static void
ps_lut_init(void)
{
    if (ps_lut_ready)
        return;
    int i;
    for (i = 0; i <= PS_LUT_SIZE; i++)
        ps_sin_lut[i] = sin(PS_2PI * i / PS_LUT_SIZE);
    ps_lut_ready = 1;
}

static inline double
ps_sin(double x)
{
    if (!isfinite(x))
        return 0.;
    double u = x * (PS_LUT_SIZE / PS_2PI);
    int i;
    double f;
    if (fabs(u) < 4.e18) {
        // floor() without libm (a call per use on x86-64 and 32-bit ARM
        // with the default flags). It gives the same values as the branch
        // below.
        long long iu = (long long)u;
        if ((double)iu > u)
            iu--;
        f = (double)iu;
        i = (int)(iu & (PS_LUT_SIZE - 1));
    } else {
        f = floor(u);
        i = (int)(f - PS_LUT_SIZE * floor(f / PS_LUT_SIZE));
    }
    double fr = u - f;
    return ps_sin_lut[i] + fr * (ps_sin_lut[i + 1] - ps_sin_lut[i]);
}

static inline double
ps_smoothstep(double u)
{
    if (u <= 0.)
        return 0.;
    if (u >= 1.)
        return 1.;
    return u * u * (3. - 2. * u);
}

// Polar interpolation of a speed table, holding the end values
static inline void
ps_lookup(struct ps_table *t, double av, double *mag, double *pha)
{
    int n = t->n;
    if (n <= 0) {
        *mag = 0.;
        *pha = 0.;
        return;
    }
    if (n == 1 || av <= t->v[0]) {
        *mag = t->mag[0];
        *pha = t->pha[0];
        return;
    }
    if (av >= t->v[n - 1]) {
        *mag = t->mag[n - 1];
        *pha = t->pha[n - 1];
        return;
    }
    // The speed changes little from one step to the next, so the search
    // starts at the last segment when the speed is at or past its start.
    // The speeds ascend, so it finds the segment a search from the first
    // one finds.
    int j = t->hint;
    if (j < 1 || j > n - 1 || av <= t->v[j - 1])
        j = 1;
    while (j < n - 1 && av > t->v[j])
        j++;
    t->hint = j;
    double u = (av - t->v[j - 1]) * t->inv_dv[j];
    *mag = t->mag[j - 1] + u * (t->mag[j] - t->mag[j - 1]);
    *pha = t->pha[j - 1] + u * (t->pha[j] - t->pha[j - 1]);
}

// Shift for a given motor position and signed velocity, ignoring mute
static double
ps_shift(struct phase_shift *ps, double pos, double v)
{
    double av = fabs(v);
    // zero at standstill and below vmin, whatever the configuration
    if (!(av > ps->vmin) || !isfinite(av))
        return 0.;
    // faded out (travel), the same zero as below without table lookups
    if (ps->vfade1 > ps->vfade0 && av >= ps->vfade1)
        return 0.;
    double gain = 1.;
    if (ps->vfull > ps->vmin)
        gain = ps_smoothstep((av - ps->vmin) * ps->inv_full);
    if (ps->vfade1 > ps->vfade0)
        gain *= 1. - ps_smoothstep((av - ps->vfade0) * ps->inv_fade);
    if (gain <= 0.)
        return 0.;
    double w = v > 0. ? 1. : 0.;
    if (ps->vband > 0.)
        w = ps_smoothstep((v + ps->vband) * ps->inv_band);
    double angle = ps->angle0 + ps->k * (pos - ps->origin);
    double shift = 0.;
    int i, d;
    for (i = 0; i < ps->nh; i++) {
        double ha = ps->h[i] * angle;
        for (d = 0; d < 2; d++) {
            double wd = d ? w : 1. - w;
            if (wd <= 0.)
                continue;
            double mag, pha;
            ps_lookup(&ps->t[d][i], av, &mag, &pha);
            if (mag != 0.)
                shift += wd * mag * ps_sin(ha + pha);
        }
    }
    return gain * shift;
}

// itersolve's position filter callback
static double
ps_filter(void *data, double pos, double velocity)
{
    struct phase_shift *ps = data;
    if (ps->mute)
        return 0.;
    return ps_shift(ps, pos, velocity);
}

struct phase_shift * __visible
phase_shift_alloc(void)
{
    ps_lut_init();
    return calloc(1, sizeof(struct phase_shift));
}

void __visible
phase_shift_free(struct phase_shift *ps)
{
    free(ps);
}

// Table limits this helper was built with
void __visible
phase_shift_limits(int *maxh, int *nspd)
{
    *maxh = PS_MAXH;
    *nspd = PS_NSPD;
}

// The time the velocity difference looks back, which itersolve adds to the
// stepper's post-active window
double __visible
phase_shift_velocity_window(void)
{
    return PS_VELOCITY_DT;
}

// Install 'ps' as the position filter of 'sk', or remove the filter with
// ps NULL. MCU_stepper.set_position_filter() calls this.
void __visible
phase_shift_install(struct stepper_kinematics *sk, struct phase_shift *ps)
{
    if (ps)
        itersolve_set_position_filter(sk, ps_filter, ps, PS_VELOCITY_DT);
    else
        itersolve_set_position_filter(sk, NULL, NULL, 0.);
}

// Suppress the shift (homing and probing moves). Set it only while step
// generation stands still, after toolhead.flush_step_generation().
void __visible
phase_shift_set_mute(struct phase_shift *ps, int mute)
{
    ps->mute = mute;
}

void __visible
phase_shift_set_params(struct phase_shift *ps, double origin, double angle0
                       , double k, double vmin, double vfull, double vfade0
                       , double vfade1, double vband)
{
    ps->origin = origin;
    ps->angle0 = angle0;
    ps->k = k;
    ps->vmin = vmin;
    ps->vfull = vfull;
    ps->vfade0 = vfade0;
    ps->vfade1 = vfade1;
    ps->vband = vband;
    ps->inv_full = vfull > vmin ? 1. / (vfull - vmin) : 0.;
    ps->inv_fade = vfade1 > vfade0 ? 1. / (vfade1 - vfade0) : 0.;
    ps->inv_band = vband > 0. ? 1. / (2. * vband) : 0.;
}

// Returns 0, or -1 with nothing changed if out of the built limits
int __visible
phase_shift_set_harmonics(struct phase_shift *ps, int nh, int *h)
{
    if (nh < 0 || nh > PS_MAXH)
        return -1;
    int i;
    for (i = 0; i < nh; i++)
        ps->h[i] = h[i];
    ps->nh = nh;
    return 0;
}

// Returns 0, or -1 with nothing changed if out of the built limits
int __visible
phase_shift_set_table(struct phase_shift *ps, int dir, int slot, int n
                      , double *v, double *mag_mm, double *pha)
{
    if (dir < 0 || dir > 1 || slot < 0 || slot >= PS_MAXH
        || n < 0 || n > PS_NSPD)
        return -1;
    struct ps_table *t = &ps->t[dir][slot];
    t->n = 0;
    int i;
    for (i = 0; i < n; i++) {
        t->v[i] = v[i];
        t->mag[i] = mag_mm[i];
        t->pha[i] = pha[i];
        t->inv_dv[i] = i ? 1. / (v[i] - v[i - 1]) : 0.;
    }
    t->hint = 1;
    t->n = n;
    return 0;
}

// The shift in mm the filter adds at motor position 'pos' (the filter's
// coordinates, see above) and signed motor velocity 'velocity' in mm/s.
// It is zero while muted.
double __visible
phase_shift_eval(struct phase_shift *ps, double pos, double velocity)
{
    return ps_filter(ps, pos, velocity);
}
