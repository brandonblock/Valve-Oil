#ifndef ITERSOLVE_H
#define ITERSOLVE_H

#include <stdint.h> // int32_t

enum {
    AF_X = 1 << 0, AF_Y = 1 << 1, AF_Z = 1 << 2,
};

struct stepper_kinematics;
struct move;
typedef double (*sk_calc_callback)(struct stepper_kinematics *sk, struct move *m
                                   , double move_time);
typedef void (*sk_post_callback)(struct stepper_kinematics *sk);
// Valve Oil: a per-stepper position filter (phase correction). It gets the
// filter position (the stepper's position plus 'offset') and the stepper's
// signed velocity, and returns the shift to add to the stepper's position.
typedef double (*sk_filter_callback)(void *data, double pos, double velocity);
struct sk_position_filter {
    sk_filter_callback cb;
    void *data;
    double offset, velocity_dt;
};
struct stepper_kinematics {
    double step_dist, commanded_pos;
    struct stepcompress *sc;

    double last_flush_time, last_move_time;
    struct trapq *tq;
    int active_flags;
    double gen_steps_pre_active, gen_steps_post_active;

    sk_calc_callback calc_position_cb;
    sk_post_callback post_cb;

    struct sk_position_filter filter;
};

int32_t itersolve_generate_steps(struct stepper_kinematics *sk
                                 , struct stepcompress *sc, double flush_time);
double itersolve_check_active(struct stepper_kinematics *sk, double flush_time);
int32_t itersolve_is_active_axis(struct stepper_kinematics *sk, char axis);
void itersolve_set_trapq(struct stepper_kinematics *sk, struct trapq *tq
                         , double step_dist);
struct trapq *itersolve_get_trapq(struct stepper_kinematics *sk);
double itersolve_calc_position_from_coord(struct stepper_kinematics *sk
                                          , double x, double y, double z);
void itersolve_set_position(struct stepper_kinematics *sk
                            , double x, double y, double z);
double itersolve_get_commanded_pos(struct stepper_kinematics *sk);
double itersolve_get_gen_steps_pre_active(struct stepper_kinematics *sk);
double itersolve_get_gen_steps_post_active(struct stepper_kinematics *sk);
void itersolve_set_position_filter(struct stepper_kinematics *sk
                                   , sk_filter_callback cb, void *data
                                   , double velocity_dt);
void itersolve_set_position_filter_offset(struct stepper_kinematics *sk
                                          , double offset);
int itersolve_has_position_filter(struct stepper_kinematics *sk);
void itersolve_move_position_filter(struct stepper_kinematics *dest
                                    , struct stepper_kinematics *src);

#endif // itersolve.h
