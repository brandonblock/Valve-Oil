from __future__ import annotations

from collections.abc import Callable

from .errors import InstallerError
from .naming import has_marker


# QIDI runs Klipper, Moonraker, and the touchscreen app at the same CPU priority. Keeping a print alive comes first,
# so Klipper gets the CPU before Moonraker, and both before the touchscreen app.
#
# QIDI's qidi-tuning.service (see cpu_tuning.py) also pinned these processes to CPUs with taskset every 35 s: Klipper
# on CPUs 1-2, and Moonraker, nginx, and ustreamer on CPU 0, with nginx and ustreamer at nice 1 and 2. systemd now
# applies the same placement whenever each service starts, except Moonraker, which also gets CPU 3: on the test Max 4,
# Moonraker on CPU 0 alone was preempted about 45 times a second by the touchscreen app and the camera, and about 18
# times on CPUs 0 and 3, and its status updates reached clients in a median 8.7 ms instead of 12.5 ms. With algo_app
# running on CPU 3 the gain mostly went (about 42 preemptions a second instead of 47), and nothing got worse. The touchscreen
# app keeps the CPU 0 its own start script gives it. algo_app keeps the CPU 3 and nice 19 of QIDI's unit.
KLIPPER_OPERATION = "klipper_priority"
MOONRAKER_OPERATION = "moonraker_priority"
QIDICLIENT_OPERATION = "qidiclient_priority"
NGINX_OPERATION = "nginx_priority"
CROWSNEST_OPERATION = "crowsnest_priority"
ALGO_APP_OPERATION = "algo_app_priority"
USER_SLICE_OPERATION = "user_slice_priority"
SERVICES = {
    KLIPPER_OPERATION: "klipper.service",
    MOONRAKER_OPERATION: "moonraker.service",
    QIDICLIENT_OPERATION: "qidi-client.service",
    NGINX_OPERATION: "nginx.service",
    # ustreamer, the camera stream, runs under crowsnest.
    CROWSNEST_OPERATION: "crowsnest.service",
    ALGO_APP_OPERATION: "algo_app.service",
    # Everything an SSH login runs, sudo included.
    USER_SLICE_OPERATION: "user.slice",
}
NICE = {
    KLIPPER_OPERATION: -10,
    MOONRAKER_OPERATION: -5,
    QIDICLIENT_OPERATION: 5,
    NGINX_OPERATION: 1,
    CROWSNEST_OPERATION: 2,
    ALGO_APP_OPERATION: 19,
}
# Nice= ranks only the processes of one service: Moonraker above the ffmpeg it starts, for example. Once any service has
# a CPUQuota=, as Valve Oil's have, systemd shares a CPU between services by weight instead, 100 for each unless set. A
# service at nice 10 then took half of a CPU from one at nice 0 (Smart 5). These are about the shares the nice values
# mean. A higher weight for Moonraker slows the touchscreen while work Moonraker starts keeps both of its CPUs busy, as
# ffmpeg does rendering a timelapse. A tap then took a median 28 to 45 ms to show, and 93 ms at worst, at 300. It took 50
# to 52 ms and 112 ms at 500, 74 ms and 184 ms at 1000, and 29 to 33 ms and 81 ms before.
#
# What SSH logins run is a slice of its own beside all the services together, so without a low weight one command took
# half of a CPU from Klipper whatever Klipper's weight.
WEIGHT = {
    KLIPPER_OPERATION: 1000,
    MOONRAKER_OPERATION: 300,
    USER_SLICE_OPERATION: 10,
}
CPU_AFFINITY = {
    KLIPPER_OPERATION: "1 2",
    MOONRAKER_OPERATION: "0 3",
    NGINX_OPERATION: "0",
    CROWSNEST_OPERATION: "0",
    ALGO_APP_OPERATION: "3",
}
# Moonraker's worker threads (file walks, SQLite) would each get a glibc malloc arena, whose freed memory the event loop
# can't reuse. Valve Oil's add-ons run with the same settings (addons.py). Klipper keeps glibc's defaults: its reactor
# and serial threads would contend for fewer arenas, and returning memory sooner adds page faults to the reactor.
ENVIRONMENT = {
    MOONRAKER_OPERATION: ("MALLOC_ARENA_MAX=2", "MALLOC_TRIM_THRESHOLD_=65536"),
}
# Settings apply when the service starts. Restarting algo_app would start it, and Valve Oil keeps it off, so they
# apply only if something starts it again; they match QIDI's unit anyway. The slice's weight applies with the daemon-reload.
# The camera may be missing, so its restart can fail.
RESTART = {operation: service for operation, service in SERVICES.items()
           if operation not in (ALGO_APP_OPERATION, USER_SLICE_OPERATION)}
OPTIONAL_RESTART = frozenset({CROWSNEST_OPERATION})
FILES = {operation: f"/etc/systemd/system/{service}.d/vo-priority.conf" for operation, service in SERVICES.items()}
# Package-created files start with a marker line so later package versions replace earlier ones.
MARKER = "# vo:priority\n"


# Klipper locks its memory in RAM at start-up (klipper/extras/klipper_health.py), so another process's memory spike
# can't swap it out and stall it. mlockall needs the locked-memory limit raised: a sized limit fails mlockall at once,
# since the kernel checks it against the whole address space (about 590 MB with Klipper's thread stacks and malloc
# arenas reserved), and after the lock would make Klipper's later mmap calls fail. What Klipper keeps can't go to
# swap, so the out-of-memory killer takes another process first. Its children inherit the setting, such as the
# analysis Valve Oil's Shake&Tune runs after a measurement.
MEMORY = {
    KLIPPER_OPERATION: ("LimitMEMLOCK=infinity", "OOMScoreAdjust=-900"),
}


def content(operation: str) -> str:
    if operation == USER_SLICE_OPERATION:
        return MARKER + f"""\
# Puts what SSH logins run behind the printer's services. Installed by Valve Oil.
[Slice]
CPUWeight={WEIGHT[operation]}
"""
    weight = f"CPUWeight={WEIGHT[operation]}\n" if operation in WEIGHT else ""
    affinity = f"CPUAffinity={CPU_AFFINITY[operation]}\n" if operation in CPU_AFFINITY else ""
    environment = "".join(f'Environment="{setting}"\n' for setting in ENVIRONMENT.get(operation, ()))
    memory = "".join(f"{setting}\n" for setting in MEMORY.get(operation, ()))
    return MARKER + f"""\
# Sets this service's CPU priority and CPUs. Installed by Valve Oil.
[Service]
Nice={NICE[operation]}
{weight}{affinity}{environment}{memory}"""


def patch_dropin(operation: str) -> Callable[[str], str]:
    def patch(current: str) -> str:
        if current == "" or has_marker(current, MARKER):
            return content(operation)
        raise InstallerError(f"Existing {FILES[operation]} is unrecognized and was preserved.")
    return patch
