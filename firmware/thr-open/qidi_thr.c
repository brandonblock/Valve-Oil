// QIDI toolhead board (THR): the CS1237 load cell and boot reason commands
// QIDI's Klipper modules send
//
// Copyright (C) 2026  Valve Oil contributors
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include "autoconf.h" // CONFIG_CLOCK_FREQ
#include "basecmd.h" // oid_alloc
#include "board/gpio.h" // gpio_out_write
#include "board/internal.h" // RCC
#include "board/irq.h" // irq_disable
#include "board/misc.h" // timer_read_time
#include "command.h" // DECL_COMMAND
#include "sched.h" // DECL_TASK
#include "trsync.h" // trsync_do_trigger

// The chip needs 455ns for each SCLK level
#define PULSE_TICKS (CONFIG_CLOCK_FREQ / 2000000)
// How often to look for a reading when the host didn't say
#define POLL_TICKS (CONFIG_CLOCK_FREQ / 20000)
// The chip has a new reading every 781us. For the last 26us before it, DOUT is
// high and clocks do nothing, and then the new reading starts at its first bit.
// So a read must be over this long after DOUT was last seen high.
#define READ_LIMIT_TICKS (CONFIG_CLOCK_FREQ / 2000)
// A read that ran into a new reading leaves DOUT on one of its bits. By this
// long after, the chip has the next one, and it is far from the one after that.
#define RETRY_TICKS (CONFIG_CLOCK_FREQ / 1000000 * 900)
// Homing stops when the chip gives no usable reading for this long
#define HOMING_LIMIT_TICKS (CONFIG_CLOCK_FREQ / 1000 * 10)
// Any other wait for the chip ends after this long
#define WAIT_LIMIT_TICKS (CONFIG_CLOCK_FREQ / 1000 * 150)

#define CMD_WRITE_CONFIG 0x65
#define CMD_READ_CONFIG 0x56
#define CONFIG_TRIES 3
#define SETTLE_READINGS 4
#define ZERO_READINGS 9
#define MAX_THRESHOLD_UV 20000 // More than the chip can measure

struct cs1237_adc {
    struct timer timer;
    uint32_t rest_ticks, ready_clock, progress_clock, high_clock, retry_clock;
    uint32_t sample, zero, zero_samples[ZERO_READINGS];
    uint32_t homing_clock, trigger_clock, threshold;
    struct trsync *ts;
    struct gpio_in dout;
    struct gpio_out sclk;
    uint8_t dout_pin, config, config_tries, configured, jobs;
    uint8_t streaming, homing, polling, ready, seen_high;
    uint8_t has_sample, has_zero, settle_count, zero_count;
    uint8_t trigger_reason, error_reason;
};

// Work waiting for the chip, each ending in the reply its command promised
enum {
    JOB_WRITE_CONFIG = 1<<0, JOB_VERIFY_CONFIG = 1<<1, JOB_READ_CONFIG = 1<<2,
    JOB_ZERO = 1<<3, JOB_SAMPLE = 1<<4,
};

static struct task_wake cs1237_wake;

void command_config_cs1237(uint32_t *args);


/****************************************************************
 * Chip access
 ****************************************************************/

static void
pulse_delay(void)
{
    uint32_t start = timer_read_time();
    while (timer_read_time() - start < PULSE_TICKS)
        ;
}

// Clock one bit. SCLK is never high with interrupts on, because the chip powers
// down when SCLK stays high for 100us.
static uint_fast8_t
clock_bit(struct cs1237_adc *cs)
{
    irq_disable();
    gpio_out_write(cs->sclk, 1);
    pulse_delay();
    uint_fast8_t bit = gpio_in_read(cs->dout);
    gpio_out_write(cs->sclk, 0);
    irq_enable();
    pulse_delay();
    return bit;
}

static uint32_t
read_bits(struct cs1237_adc *cs, uint_fast8_t count)
{
    uint32_t value = 0;
    while (count--)
        value = (value << 1) | clock_bit(cs);
    return value;
}

static void
write_bits(struct cs1237_adc *cs, struct gpio_out dout, uint32_t value
           , uint_fast8_t count)
{
    while (count--) {
        gpio_out_write(dout, (value >> count) & 1);
        clock_bit(cs);
    }
}

// Clocks 1 to 24 shift out the reading, 25 to 29 announce a command, 30 to 36
// carry it, 37 sets the direction, 38 to 45 carry the register, and 46 ends it.
static uint8_t
config_exchange(struct cs1237_adc *cs, uint8_t command)
{
    read_bits(cs, 29);
    struct gpio_out dout = gpio_out_setup(cs->dout_pin, 0);
    write_bits(cs, dout, command, 7);
    uint8_t value = cs->config;
    if (command == CMD_WRITE_CONFIG) {
        write_bits(cs, dout, 0x100 | value, 9);
        gpio_in_reset(cs->dout, 1);
    } else {
        gpio_in_reset(cs->dout, 1);
        value = read_bits(cs, 9);
    }
    clock_bit(cs);
    return value;
}


/****************************************************************
 * Polling
 ****************************************************************/

// Look for a finished reading, and for one that is overdue. DOUT is low while
// a reading waits, but also when one has waited for any time, and when a read
// stopped on a 0 bit. Only DOUT going from high to low, with no clocks between,
// shows that a reading has just finished. A low that no high came before is
// read too, to get DOUT high again, and thrown away (take_reading).
static uint_fast8_t
cs1237_event(struct timer *timer)
{
    struct cs1237_adc *cs = container_of(timer, struct cs1237_adc, timer);
    if (!cs->jobs && !cs->homing && !cs->streaming) {
        cs->polling = 0;
        return SF_DONE;
    }
    uint32_t now = timer_read_time();
    if (!cs->ready && gpio_in_read(cs->dout)) {
        cs->seen_high = 1;
        cs->high_clock = now;
    } else if (!cs->ready
               && (cs->seen_high || !timer_is_before(now, cs->retry_clock))) {
        cs->ready = 1;
        cs->ready_clock = now;
        sched_wake_task(&cs1237_wake);
    }
    if ((int32_t)(now - cs->progress_clock) > HOMING_LIMIT_TICKS) {
        sched_wake_task(&cs1237_wake);
    }
    cs->timer.waketime = now + cs->rest_ticks;
    return SF_RESCHEDULE;
}

static void
start_polling(struct cs1237_adc *cs)
{
    irq_disable();
    if (!cs->polling) {
        cs->polling = 1;
        cs->ready = cs->seen_high = 0;
        cs->retry_clock = timer_read_time();
        cs->timer.waketime = cs->retry_clock + cs->rest_ticks;
        sched_add_timer(&cs->timer);
    }
    irq_enable();
}

// Go back to looking for a reading after clocking the chip. Returns whether
// DOUT is high, as the last clock of a whole read or register command leaves it.
static uint_fast8_t
resume_polling(struct cs1237_adc *cs)
{
    uint32_t now = timer_read_time();
    uint_fast8_t high = gpio_in_read(cs->dout);
    irq_disable();
    cs->seen_high = high;
    cs->high_clock = now;
    cs->retry_clock = now + RETRY_TICKS;
    cs->ready = 0;
    irq_enable();
    return high;
}

static void
start_job(struct cs1237_adc *cs, uint8_t job)
{
    if (!cs->jobs && !cs->homing)
        cs->progress_clock = timer_read_time();
    cs->jobs |= job;
    start_polling(cs);
}


/****************************************************************
 * Readings
 ****************************************************************/

static void
send_reading(uint8_t oid, uint32_t reading, uint8_t job)
{
    uint8_t data[4] = { reading, reading >> 8, reading >> 16, 0 };
    if (job == JOB_ZERO)
        sendf("query_cs1237_zero_read oid=%c data=%*s", oid, 4, data);
    else if (job == JOB_SAMPLE)
        sendf("query_cs1237_data oid=%c data=%*s", oid, 4, data);
    else
        sendf("query_cs1237_zero_read_o oid=%c data=%*s", oid, 4, data);
}

static void
end_homing(struct cs1237_adc *cs, uint8_t reason)
{
    cs->homing = 0;
    irq_disable();
    trsync_do_trigger(cs->ts, reason);
    irq_enable();
}

static int32_t
sign_extend(uint32_t reading)
{
    return (int32_t)(reading << 8) >> 8;
}

// Readings mean contact only at the right gain, and next to a zero
static uint_fast8_t
can_measure(struct cs1237_adc *cs)
{
    return cs->configured && cs->has_zero;
}

static void
check_homing(struct cs1237_adc *cs)
{
    if (!cs->homing || !can_measure(cs)
        || timer_is_before(cs->ready_clock, cs->homing_clock))
        return;
    // Clocks compare right only within 29.8s, and a long move takes more
    cs->homing_clock = cs->ready_clock;
    int32_t change = sign_extend(cs->sample) - sign_extend(cs->zero);
    if ((uint32_t)(change < 0 ? -change : change) < cs->threshold)
        return;
    cs->trigger_clock = cs->ready_clock;
    end_homing(cs, cs->trigger_reason);
}

// Add a reading to the zero, which is the median of ZERO_READINGS
static void
add_zero_reading(struct cs1237_adc *cs, uint8_t oid)
{
    uint_fast8_t pos = cs->zero_count++;
    int32_t value = sign_extend(cs->sample);
    for (; pos && sign_extend(cs->zero_samples[pos-1]) > value; pos--)
        cs->zero_samples[pos] = cs->zero_samples[pos-1];
    cs->zero_samples[pos] = cs->sample;
    if (cs->zero_count < ZERO_READINGS)
        return;
    cs->zero = cs->zero_samples[ZERO_READINGS / 2];
    cs->has_zero = 1;
    cs->jobs &= ~JOB_ZERO;
    send_reading(oid, cs->zero, JOB_ZERO);
}

// Take the finished reading. Bits 25 to 27 follow it. Bit 26 is always 0, and
// clock 27 leaves DOUT high, so anything else means the read and the chip were
// out of step.
static void
take_reading(struct cs1237_adc *cs, uint8_t oid)
{
    uint_fast8_t fresh = cs->seen_high;
    uint32_t raw = read_bits(cs, 27);
    uint32_t took = timer_read_time() - cs->high_clock;
    uint_fast8_t whole = resume_polling(cs);
    uint32_t reading = raw >> 3;
    if (!fresh || !whole || took > READ_LIMIT_TICKS || raw & 0x02 || !reading
        || reading == 0xffffff)
        return;
    if (cs->settle_count) {
        // The first readings after a configuration change are not settled
        cs->settle_count--;
        cs->progress_clock = cs->ready_clock;
        return;
    }
    if (reading == 0x800000 || reading == 0x7fffff) {
        // Out of range, so contact can't be measured
        if (cs->homing && !timer_is_before(cs->ready_clock, cs->homing_clock))
            end_homing(cs, cs->error_reason);
        return;
    }
    cs->sample = reading;
    cs->has_sample = 1;
    cs->progress_clock = cs->ready_clock;
    if (cs->jobs & JOB_ZERO)
        add_zero_reading(cs, oid);
    else
        check_homing(cs);
    if (cs->jobs & JOB_SAMPLE) {
        cs->jobs &= ~JOB_SAMPLE;
        send_reading(oid, reading, JOB_SAMPLE);
    }
}

static void
exchange_config(struct cs1237_adc *cs, uint8_t oid)
{
    if (cs->jobs & JOB_WRITE_CONFIG) {
        config_exchange(cs, CMD_WRITE_CONFIG);
        cs->jobs = (cs->jobs & ~JOB_WRITE_CONFIG) | JOB_VERIFY_CONFIG;
        cs->settle_count = SETTLE_READINGS;
    } else {
        uint8_t config = config_exchange(cs, CMD_READ_CONFIG);
        if (cs->jobs & JOB_VERIFY_CONFIG) {
            cs->configured = config == cs->config;
            if (!cs->configured && --cs->config_tries) {
                cs->jobs |= JOB_WRITE_CONFIG;
                goto done;
            }
            sendf("query_cs1237_begin_read oid=%c config=%u", oid, config);
        }
        if (cs->jobs & JOB_READ_CONFIG)
            sendf("query_cs1237_zero_config_read oid=%c config=%u", oid
                  , config);
        cs->jobs &= ~(JOB_VERIFY_CONFIG | JOB_READ_CONFIG);
    }
done:
    resume_polling(cs);
    cs->progress_clock = timer_read_time();
}

// End homing that has no readings to go by, or none it can use, and any other
// wait that has gone on too long
static void
check_overdue(struct cs1237_adc *cs, uint8_t oid)
{
    uint32_t now = timer_read_time();
    int32_t waited = now - cs->progress_clock;
    if (cs->homing && !timer_is_before(now, cs->homing_clock)
        && (!can_measure(cs) || waited > HOMING_LIMIT_TICKS))
        end_homing(cs, cs->error_reason);
    if (!cs->jobs || waited <= WAIT_LIMIT_TICKS)
        return;
    uint8_t jobs = cs->jobs;
    cs->jobs = 0;
    if (jobs != JOB_SAMPLE || !cs->has_sample)
        shutdown("CS1237 timeout");
    send_reading(oid, cs->sample, JOB_SAMPLE);
}

void
cs1237_task(void)
{
    if (!sched_check_wake(&cs1237_wake))
        return;
    uint8_t oid;
    struct cs1237_adc *cs;
    foreach_oid(oid, cs, command_config_cs1237) {
        if (cs->ready) {
            if (cs->seen_high && cs->jobs & (JOB_WRITE_CONFIG
                                             | JOB_VERIFY_CONFIG
                                             | JOB_READ_CONFIG))
                exchange_config(cs, oid);
            else
                take_reading(cs, oid);
        }
        check_overdue(cs, oid);
    }
}
DECL_TASK(cs1237_task);


/****************************************************************
 * Commands
 ****************************************************************/

void
command_config_cs1237(uint32_t *args)
{
    struct cs1237_adc *cs = oid_alloc(args[0], command_config_cs1237
                                      , sizeof(*cs));
    cs->timer.func = cs1237_event;
    cs->rest_ticks = POLL_TICKS;
    cs->dout_pin = args[1];
    // A chip that is missing or unpowered leaves DOUT high, which is not ready
    cs->dout = gpio_in_setup(args[1], 1);
    // SCLK stays low between readings, so the chip never powers down
    cs->sclk = gpio_out_setup(args[2], 0);
}
DECL_COMMAND(command_config_cs1237,
             "config_cs1237 oid=%c dout_pin=%u sclk_pin=%c");

static struct cs1237_adc *
cs1237_lookup(uint8_t oid)
{
    return oid_lookup(oid, command_config_cs1237);
}

void
command_query_cs1237_begin(uint32_t *args)
{
    struct cs1237_adc *cs = cs1237_lookup(args[0]);
    cs->config = args[1];
    cs->config_tries = CONFIG_TRIES;
    start_job(cs, JOB_WRITE_CONFIG);
}
DECL_COMMAND(command_query_cs1237_begin,
             "query_cs1237_begin oid=%c config=%u");

void
command_query_cs1237_config_r(uint32_t *args)
{
    start_job(cs1237_lookup(args[0]), JOB_READ_CONFIG);
}
DECL_COMMAND(command_query_cs1237_config_r, "query_cs1237_config_r oid=%c");

void
command_query_cs1237_zero(uint32_t *args)
{
    struct cs1237_adc *cs = cs1237_lookup(args[0]);
    cs->zero_count = 0;
    start_job(cs, JOB_ZERO);
}
DECL_COMMAND(command_query_cs1237_zero, "query_cs1237_zero oid=%c");

void
command_query_cs1237_zero_read_only(uint32_t *args)
{
    send_reading(args[0], cs1237_lookup(args[0])->zero, 0);
}
DECL_COMMAND(command_query_cs1237_zero_read_only,
             "query_cs1237_zero_read_only oid=%c");

// The host always sends reg and read_len as 0
void
command_query_cs1237_read(uint32_t *args)
{
    start_job(cs1237_lookup(args[0]), JOB_SAMPLE);
}
DECL_COMMAND(command_query_cs1237_read,
             "query_cs1237_read oid=%c reg=%u read_len=%u");

// Start (rest_ticks sets the polling interval) or stop taking readings
void
command_query_cs1237(uint32_t *args)
{
    struct cs1237_adc *cs = cs1237_lookup(args[0]);
    cs->streaming = !!args[1];
    if (!args[1])
        return;
    cs->rest_ticks = args[1] < POLL_TICKS / 5 ? POLL_TICKS / 5
        : args[1] > POLL_TICKS * 2 ? POLL_TICKS * 2 : args[1];
    start_polling(cs);
}
DECL_COMMAND(command_query_cs1237, "query_cs1237 oid=%c rest_ticks=%u");

// Trigger the trsync when a reading from `clock` on is `threshold` microvolts
// from the zero. A threshold of 0 stops homing. `filter` is not applied.
void
command_cs1237_setup_home(uint32_t *args)
{
    struct cs1237_adc *cs = cs1237_lookup(args[0]);
    cs->homing = 0;
    uint32_t microvolts = args[2];
    if (!microvolts)
        return;
    if (microvolts > MAX_THRESHOLD_UV)
        microvolts = MAX_THRESHOLD_UV;
    // The gain is 128, and full scale (2^23 - 1) is half of the 5V reference
    cs->threshold = microvolts * 429 + microvolts / 2;
    cs->ts = trsync_oid_lookup(args[3]);
    cs->trigger_reason = args[4];
    cs->error_reason = args[5];
    cs->trigger_clock = 0;
    cs->homing_clock = args[1];
    uint32_t now = timer_read_time();
    cs->progress_clock = (timer_is_before(now, args[1]) ? args[1] : now);
    cs->homing = 1;
    start_polling(cs);
}
DECL_COMMAND(command_cs1237_setup_home,
             "cs1237_setup_home oid=%c clock=%u threshold=%u trsync_oid=%c"
             " trigger_reason=%c error_reason=%c filter=%u");

void
command_query_cs1237_home_state(uint32_t *args)
{
    struct cs1237_adc *cs = cs1237_lookup(args[0]);
    sendf("cs1237_home_state oid=%c homing=%c trigger_clock=%u"
          , args[0], cs->homing, cs->trigger_clock);
}
DECL_COMMAND(command_query_cs1237_home_state,
             "query_cs1237_home_state oid=%c");


/****************************************************************
 * Late timers
 ****************************************************************/

// A timer added after its time, or found long overdue, runs late instead of
// shutting the board down. The scheduler counts it here, often from an
// interrupt, where output() would add to the lateness and is dropped if the
// main code is sending. A task reports the count and the worst lateness, at
// most once a second, so a burst costs one message.
static struct {
    uint32_t added, overdue, worst, reported_at;
} late;

// Called by the scheduler with interrupts disabled
void
qidi_thr_late_timer(uint32_t ticks, uint_fast8_t added)
{
    if (added)
        late.added++;
    else
        late.overdue++;
    if (ticks > late.worst)
        late.worst = ticks;
}

// The scheduler wakes all tasks every 100ms, so the last of a burst is
// reported even if nothing else happens.
void
late_timer_task(void)
{
    uint32_t now = timer_read_time();
    if ((!late.added && !late.overdue)
        || now - late.reported_at < timer_from_us(1000000))
        return;
    irq_disable();
    uint32_t added = late.added, overdue = late.overdue;
    uint32_t worst_us = late.worst / timer_from_us(1);
    late.added = late.overdue = late.worst = 0;
    irq_enable();
    late.reported_at = now;
    // One stall can cause both, and is one message
    if (added)
        output("Timer too close, events=%u worst_late_us=%u", added, worst_us);
    else
        output("Rescheduled timer in the past, events=%u worst_late_us=%u"
               , overdue, worst_us);
}
DECL_TASK(late_timer_task);

/****************************************************************
 * Boot reason
 ****************************************************************/

static uint32_t reset_flags;

void
boot_reason_init(void)
{
    reset_flags = RCC->CSR;
    RCC->CSR |= RCC_CSR_RMVF;
}
DECL_INIT(boot_reason_init);

// Reply with the reset flags, and the likeliest of them as the number the host
// has a name for. Most resets also set the pin reset flag.
void
command_get_boot_reason(uint32_t *args)
{
    static const uint32_t causes[] = {
        RCC_CSR_LPWRRSTF, RCC_CSR_WWDGRSTF, RCC_CSR_IWDGRSTF, RCC_CSR_SFTRSTF,
        RCC_CSR_PORRSTF, RCC_CSR_PINRSTF,
    };
    uint_fast8_t i;
    for (i = 0; i < ARRAY_SIZE(causes); i++)
        if (reset_flags & causes[i])
            break;
    sendf("send_boot_reason flag=%u reg=%u"
          , i < ARRAY_SIZE(causes) ? i + 1 : 0, reset_flags);
}
DECL_COMMAND_FLAGS(command_get_boot_reason, HF_IN_SHUTDOWN, "get_boot_reason");
