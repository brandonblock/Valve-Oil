"""The ordering check's command line: python3 -m installer.tests.safety.ordering [--deep] [--printer NAME]
[--flow NAME] [--replay ID] [--jobs N] [--shard K/N].

It runs every flow on every printer the harness covers from each start state the flow names, injects one event at
each point, and checks the rank-2 properties. It exits 1 on a counterexample that known.yaml
doesn't list, or on a listed one that no longer happens.
"""
from __future__ import annotations

import argparse
import fnmatch
import logging
import os
import sys
import time

import installer.runtime  # noqa: F401  (puts the vendored yaml on the path)
import yaml

from installer.tests.gcode_flow import hardware
from installer.tests.safety.ordering import actors, events, explore, flows, properties

KNOWN = properties.CONTRACT / "known.yaml"
FIX = ("Fix the code so the property holds. Don't weaken the property or add a known entry to pass; bring the "
       "counterexample to the maintainer if the fix isn't clear.")


def parse(argv):
    parser = argparse.ArgumentParser(prog="python3 -m installer.tests.safety.ordering", description=__doc__)
    parser.add_argument("--deep", action="store_true", help="every event at every point, without pruning, as before a release")
    parser.add_argument("--printer", action="append", choices=flows.PRINTERS + (flows.Q2,),
                        help="a printer to run (default: every printer)")
    parser.add_argument("--flow", action="append", help="a flow to run (default: every flow)")
    parser.add_argument("--start", action="append", help="a start state to run (default: each the flow names)")
    parser.add_argument("--replay", help="run one case alone, by the id a failure printed")
    parser.add_argument("--jobs", type=int, default=None, help="children at once (default: one per core)")
    parser.add_argument("--shard", metavar="K/N",
                        help="with --deep, run only the K-th of N shares of the flow runs")
    parser.add_argument("--expect", help="exit 0 only if this property fails (for a regression patch)")
    parser.add_argument("--regressions", nargs="*", metavar="NAME",
                        help="check that each rank-2 regression patch (or those named) breaks its property")
    return parser.parse_args(argv)


def known_entries():
    """{(id, property): entry}: an id can be listed once for each property it breaks."""
    data = yaml.safe_load(KNOWN.read_text(encoding="utf-8")) or {}
    return {(entry["id"], entry["property"]): entry for entry in data.get("known") or []}


def _is_pattern(entry_id) -> bool:
    return any(char in entry_id for char in "*?[")


def _known_match(known, result, violation):
    """The known entry that lists this counterexample: its id is the replay id, or a pattern that matches it, and its
    property is the one that failed."""
    for key in known:
        entry_id, property_id = key
        if property_id != violation["property"]:
            continue
        if entry_id == result.replay or fnmatch.fnmatchcase(result.replay, entry_id):
            return key
    return None


def format_failure(result, violation) -> str:
    lines = [
        "%s %s: %s" % (violation["property"], properties.contract_name(violation["property"]), violation["sentence"]),
        "  %s" % (violation["message"],),
        "  printer: %s; flow: %s; start state: %s" % (result.printer, result.flow, result.start),
        "  injected: %s at point %s%s" % (result.event, result.point,
                                           " (%s)" % (result.source,) if result.source else ""),
        "  broke at: %s" % (violation["step"],),
        "  replay: python3 scripts/check_safety.py --replay '%s'" % (result.replay,),
        "  " + FIX,
    ]
    return "\n".join(lines)


def run(argv=None) -> int:
    options = parse(argv if argv is not None else sys.argv[1:])
    logging.disable(logging.CRITICAL)
    if options.regressions is not None:
        from installer.tests.safety.ordering import regressions
        return regressions.run(options.regressions)
    if options.replay:
        return _replay(options)
    if options.shard and not options.deep:
        # At PR depth an event is tried once for each context it meets in any flow of a printer, so the flows of a
        # printer run together.
        print("--shard splits only the deep run")
        return 2
    printers = options.printer or list(flows.PRINTERS) + [flows.Q2]
    known = known_entries()
    runs = _flow_runs(printers, options)
    explorer = explore.Explorer(deep=options.deep, jobs=options.jobs)
    print("Ordering check on %d cores%s%s" % (explorer.jobs, ", deep" if options.deep else "",
                                               ", shard %s" % (options.shard,) if options.shard else ""))
    for printer_id in printers:
        mine = [(flow, start) for runs_printer, flow, start in runs if runs_printer == printer_id]
        if not mine:
            continue
        started = time.monotonic()
        before = dict(explorer.stats)
        explorer.operator_commands[printer_id] = events.operator_commands(printer_id, explorer.jobs)
        for flow, start in mine:
            explorer.run_flow(printer_id, flow, start)
        explorer._reap(0)
        explorer.seen.clear()
        spent = time.monotonic() - started
        counts = {key: explorer.stats[key] - before.get(key, 0) for key in explorer.stats}
        print("%s: %.0f s, %d flow runs, %d points, %d events, %d pruned, %d children"
              % (printer_id, spent, counts["flows"], counts["points"], counts["events"], counts["pruned"],
                 counts["runs"]))
    # Children report as they finish, so the report goes by id, the same whatever order they ran in.
    explorer.results.sort(key=lambda result: result.replay)
    return _report(explorer, known, printers, options, runs)


def _flow_runs(printers, options):
    """(printer, flow, start state) for each flow run, in order, and with --shard K/N only every N-th from the K-th."""
    runs = []
    for printer_id in printers:
        for flow in flows.FLOWS.values():
            if options.flow and flow.name not in options.flow:
                continue
            if flow.deep_only and not options.deep:
                continue
            for start_name in flow.starts:
                start = flows.START_STATES[start_name]
                if options.start and start_name not in options.start:
                    continue
                if not flows.applies(flow, start, printer_id):
                    continue
                runs.append((printer_id, flow, start))
    if options.shard:
        index, count = (int(part) for part in options.shard.split("/"))
        runs = runs[index - 1::count]
    return runs


def _report(explorer, known, printers, options, runs) -> int:
    failed, warned, gaps, crashes = [], [], [], []
    seen_ids = set()
    for result in explorer.results:
        if result.status == "fail":
            for violation in result.violations:
                entry_id = _known_match(known, result, violation)
                if entry_id is not None:
                    seen_ids.add(entry_id)
                    warned.append((entry_id, result, violation))
                else:
                    failed.append((result, violation))
        elif result.status == "gap":
            gaps.append(result)
        elif result.status in ("crash", "timeout"):
            crashes.append(result)
    for result, violation in failed:
        print()
        print(format_failure(result, violation))
    for key in sorted(seen_ids):
        cases = [(result, violation) for listed, result, violation in warned if listed == key]
        result, violation = cases[0]
        print("warning: known counterexample %s (%s, issue %s), %d case%s, such as %s: %s"
              % (key[0], key[1], known[key].get("issue"), len(cases),
                 "" if len(cases) == 1 else "s", result.replay, violation["message"]))
    ran = ["%s/%s" % (p, f) for p in printers for f in flows.FLOWS if not options.flow or f in options.flow]
    # A pattern can stop matching in part of a run only because that part didn't run, so a pattern is held to the
    # whole run.
    whole_run = not (options.flow or options.start or options.printer or options.shard)
    if options.shard:
        # A shard runs some of a flow's start states: an entry is held to its own flow run.
        ran = ["%s/%s/%s" % (p, flow.name, start.name) for p, flow, start in runs]
    stopped = [entry for key, entry in known.items()
               if key not in seen_ids and not options.start
               and (whole_run if _is_pattern(key[0]) else
                    fnmatch.filter(ran, "/".join(key[0].split("/")[:3 if options.shard else 2])))]
    for entry in stopped:
        print("%s in known.yaml no longer happens: remove the entry with its fix (%s)" % (entry["id"],
                                                                                         entry.get("issue")))
    if gaps:
        print("%d runs reached vendor code with no stand-in and weren't judged, such as %s: %s"
              % (len(gaps), gaps[0].replay, (gaps[0].gaps or ["?"])[0]))
    for result in crashes[:5]:
        print("check error in %s: %s" % (result.replay, result.detail.strip().splitlines()[-1:] or ["?"]))
    actor_failures = actors.runtime_failures(explorer.runtime_actors)
    for failure in actor_failures:
        print(failure)
    print("Not run, as the stand-ins can't: " + "; ".join("%s (%s)" % item for item in flows.NOT_RUN.items()))
    bad = len(failed) + len(stopped) + len(crashes) + len(actor_failures)
    if options.expect:
        # Only a counterexample known.yaml doesn't list, so a listed one can't stand in for the regression's.
        broke = {violation["property"] for _result, violation in failed}
        print("expected %s to fail: %s" % (options.expect, "it did" if options.expect in broke else "it didn't"))
        return 0 if options.expect in broke else 1
    print("%d counterexamples, %d known, %d unjudged" % (len(failed), len(warned), len(gaps)))
    return 1 if bad else 0


def _replay(options) -> int:
    replayer = explore.Replayer(options.replay)
    printer_id = replayer.printer_id
    replayer.operator_commands[printer_id] = events.operator_commands(printer_id, options.jobs or os.cpu_count() or 1)
    result = replayer.replay()
    print("%s: %s" % (result.replay, result.status))
    for violation in result.violations:
        print(format_failure(result, violation))
    if result.gaps:
        print("harness gaps: %s" % (result.gaps,))
    if result.detail:
        print(result.detail)
    return 0 if result.status == "pass" else 1


def main():
    sys.exit(run())
