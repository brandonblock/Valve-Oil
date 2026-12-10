// Test harness for Valve Oil's Klipper step compression flushed in parts
// (stepcompress.c's stepcompress_flush_partial), driven through ctypes by
// installer/tests/klipper/test_step_flush_parts.py.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include "stepcompress.c"
#include "msgblock.c"

void
errorf(const char *fmt, ...)
{
}

#define CLOCK_FREQ 520000000.
#define MAX_ERROR 13000 // 25 us at CLOCK_FREQ

// Compress the step times 'times' (with directions 'dirs') for one stepper
// and copy the encoded messages to 'out'. The steps before 'split' are
// appended first and flushed up to 'split_flush_time' (with
// stepcompress_flush_partial() if 'partial', else stepcompress_flush()),
// then the rest are appended and everything is flushed. Returns the number
// of bytes written, and the bytes the first flush made in 'first_len'.
int
harness_compress(double *times, int *dirs, int count, int split
                 , double split_flush_time, int partial
                 , uint8_t *out, int max_out, int *first_len)
{
    struct list_head msgs;
    list_init(&msgs);
    struct stepcompress *sc = stepcompress_alloc(&msgs);
    stepcompress_fill(sc, 1, MAX_ERROR, 10, 11);
    stepcompress_set_time(sc, 0., CLOCK_FREQ);
    int i, len = 0, ret = 0;
    *first_len = -1;
    for (i = 0; i <= count && !ret; i++) {
        if (i == split) {
            uint64_t clock = split_flush_time * CLOCK_FREQ;
            ret = (partial ? stepcompress_flush_partial(sc, clock)
                   : stepcompress_flush(sc, clock));
            int first = 0;
            struct queue_message *qm;
            list_for_each_entry(qm, &msgs, node) {
                first += qm->len;
            }
            *first_len = first;
        }
        if (i < count && !ret)
            ret = stepcompress_append(sc, dirs[i], 0., times[i]);
    }
    if (!ret)
        ret = stepcompress_flush(sc, UINT64_MAX);
    struct queue_message *qm;
    list_for_each_entry(qm, &msgs, node) {
        if (len + qm->len <= max_out)
            memcpy(&out[len], qm->msg, qm->len);
        len += qm->len;
    }
    message_queue_free(&msgs);
    stepcompress_free(sc);
    return ret ? -1 : len;
}
