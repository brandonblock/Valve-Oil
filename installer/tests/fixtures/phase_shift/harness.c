// Test harness for Valve Oil's Klipper position filter (phase_shift.c and
// itersolve.c's filter), driven through ctypes by
// installer/tests/klipper/test_phase_shift.py.
//
// It includes itersolve.c to reach its static filtered position, and stands
// in for stepcompress with a recorder of the step times itersolve appends.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <stdarg.h> // va_list
#include <stdlib.h> // calloc
#include "itersolve.c"

// Stand-ins for what itersolve.c, trapq.c and kin_*.c call

void
errorf(const char *fmt, ...)
{
}

struct stepcompress {
    int dir, count, max;
    double *times;
    int *dirs;
};

int
stepcompress_get_step_dir(struct stepcompress *sc)
{
    return sc->dir;
}

int
stepcompress_append(struct stepcompress *sc, int sdir, double print_time
                    , double step_time)
{
    if (sc->count < sc->max) {
        sc->times[sc->count] = print_time + step_time;
        sc->dirs[sc->count] = sdir;
    }
    sc->count++;
    sc->dir = sdir;
    return 0;
}

int
stepcompress_commit(struct stepcompress *sc)
{
    return 0;
}

// The move 'idx' moves after the head sentinel
static struct move *
harness_move(struct stepper_kinematics *sk, int idx)
{
    struct move *m = list_first_entry(&sk->tq->moves, struct move, node);
    while (idx-- >= 0)
        m = list_next_entry(m, node);
    return m;
}

// The position step generation uses at 'move_time' into move 'idx'
double
harness_position(struct stepper_kinematics *sk, int idx, double move_time)
{
    struct move *m = harness_move(sk, idx);
    if (sk->filter.cb)
        return filter_calc_position(sk, m, move_time);
    return sk->calc_position_cb(sk, m, move_time);
}

// Generate the steps up to 'flush_time' and record their times
int
harness_generate_steps(struct stepper_kinematics *sk, double flush_time
                       , double *times, int *dirs, int max)
{
    trapq_check_sentinels(sk->tq);
    struct stepcompress sc = { .times = times, .dirs = dirs, .max = max };
    int32_t ret = itersolve_generate_steps(sk, &sc, flush_time);
    if (ret)
        return -1;
    return sc.count;
}
