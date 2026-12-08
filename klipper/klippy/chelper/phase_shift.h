#ifndef PHASE_SHIFT_H
#define PHASE_SHIFT_H

struct phase_shift;
struct stepper_kinematics;

struct phase_shift *phase_shift_alloc(void);
void phase_shift_free(struct phase_shift *ps);
void phase_shift_limits(int *maxh, int *nspd);
double phase_shift_velocity_window(void);
void phase_shift_set_mute(struct phase_shift *ps, int mute);
void phase_shift_set_params(struct phase_shift *ps, double origin
                            , double angle0, double k, double vmin
                            , double vfull, double vfade0, double vfade1
                            , double vband);
int phase_shift_set_harmonics(struct phase_shift *ps, int nh, int *h);
int phase_shift_set_table(struct phase_shift *ps, int dir, int slot, int n
                          , double *v, double *mag_mm, double *pha);
double phase_shift_eval(struct phase_shift *ps, double pos, double velocity);
void phase_shift_install(struct stepper_kinematics *sk
                         , struct phase_shift *ps);

#endif // phase_shift.h
