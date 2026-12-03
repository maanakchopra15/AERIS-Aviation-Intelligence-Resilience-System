"""AERIS Recovery Engine: single-file CP-SAT model and benchmark runner.

From the AERIS project root:
  py -3.13 Backend/recovery_engine.py
  py -3.13 Backend/recovery_engine.py --seconds 30 --rounds 15

Primary objective: minimise cumulative reservation shifts WITHIN an explicit
resource-change budget. Secondary objective: minimise resource changes at
equal delay. This prevents marginal delay savings from requiring large-scale
unnecessary reassignments. Ground teams are modelled
as interchangeable capacity (as in current scenario); exact team identities are
assigned and verified, then reduced using a separate OR-Tools CP-SAT pass.

This is a simulated model, NOT a live operational airport management system.
The method does not guarantee a globally optimal timetable or a particular
percentage improvement. Validations and history are stored in Testing/.
"""
from __future__ import annotations
import argparse
import json
import math
import random
import sqlite3
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from ortools.sat.python import cp_model

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "Data" / "aeris.db"
SCENARIO = "heathrow_300_v1"
MAX_SHIFT = 480
SOLVER_SECONDS = 18
DISRUPTIONS = {"R001": 15, "R030": 60, "R075": 30}
OUTPUT = ROOT / "Testing" / "recovery_results.json"
SEED = 605
# Operational policy: at most 24 individual gate/team reassignments per
# initiating disruption by default (12 gate + 12 team changes is a typical
# upper-range expectation, not a claim about airport staffing rules).
# This is a configurable modelling assumption, not a physical constraint.
CHANGES_PER_DISRUPTION = 24
PREVIOUS = (
    "recovery_local_search_results.json",
    "recovery_advanced_results.json",
    "recovery_hybrid_results.json",
    "recovery_cp_sat_v3_results.json",
    "recovery_results.json",
)

def read_scenario():
    if not DATABASE.is_file():
        raise FileNotFoundError(f"Missing AERIS database: {DATABASE}")
    with sqlite3.connect(DATABASE.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rotations = [dict(row) for row in db.execute("""
            SELECT r.rotation_id, r.registration, a.aircraft_type,
                   r.gate_id, r.team_id, r.reservation_start, r.reservation_end
            FROM rotations AS r
            JOIN aircraft AS a ON a.registration = r.registration
            WHERE r.scenario_id = ?
            ORDER BY r.reservation_start, r.rotation_id
        """, (SCENARIO,))]
        gates = [dict(row) for row in db.execute("""
            SELECT gate_id, supports_widebody FROM gates ORDER BY gate_id
        """)]
        teams = [row[0] for row in db.execute("""
            SELECT team_id FROM ground_teams ORDER BY team_id
        """)]
    if not rotations or not gates or not teams:
        raise ValueError("Scenario, gates or ground teams are missing")
    if len({r["rotation_id"] for r in rotations}) != len(rotations):
        raise ValueError("Duplicate rotation IDs")
    return rotations, gates, teams


def is_widebody(aircraft_type: str) -> bool:
    return str(aircraft_type).upper().startswith(
        ("A33", "A34", "A35", "A38", "B76", "B77", "B78")
    )


def prepare(rotations, gates, teams, disruptions, clock_minutes=0):
    """Prepare a scenario and freeze every reservation already started at the clock."""
    if type(clock_minutes) is not int or clock_minutes < 0:
        raise ValueError("clock_minutes must be a non-negative integer")
    if not disruptions:
        raise ValueError("Supply at least one disruption")
    if len(disruptions) > 20:
        raise ValueError("At most 20 initiating disruptions are supported")
    ids = {r["rotation_id"] for r in rotations}
    for rid, delay in disruptions.items():
        if rid not in ids:
            raise ValueError(f"Unknown rotation: {rid}")
        if type(delay) is not int or not 1 <= delay <= 240:
            raise ValueError(f"Delay for {rid} must be 1-240 minutes")

    epoch = min(datetime.fromisoformat(r["reservation_start"])
                for r in rotations).replace(second=0, microsecond=0)
    prepared = []
    for row in rotations:
        rid = row["rotation_id"]
        start_dt = datetime.fromisoformat(row["reservation_start"])
        end_dt = datetime.fromisoformat(row["reservation_end"])
        start_seconds = (start_dt - epoch).total_seconds()
        duration_seconds = (end_dt - start_dt).total_seconds()
        if duration_seconds <= 0 or duration_seconds % 60 or start_seconds % 60:
            raise ValueError(f"Invalid minute-aligned reservation for {rid}")
        eligible = [g["gate_id"] for g in gates
                    if not is_widebody(row["aircraft_type"]) or bool(g["supports_widebody"])]
        if row["gate_id"] not in eligible:
            raise ValueError(f"Original gate incompatible with {rid}")
        if row["team_id"] not in teams:
            raise ValueError(f"Original team missing for {rid}")
        start_min = int(start_seconds // 60)
        if rid in disruptions and start_min < clock_minutes:
            raise ValueError(
                f"{rid} has already started at simulation minute {clock_minutes}; "
                "choose an upcoming rotation or move the simulation clock earlier"
            )
        status = ("completed" if start_min + int(duration_seconds // 60) <= clock_minutes
                  else "in_progress" if start_min < clock_minutes else "upcoming")
        prepared.append({**row,
                         "start_min": start_min,
                         "operational_status": status,
                         "locked": status != "upcoming",
                         "simulation_clock_minutes": clock_minutes,
                         "duration_min": int(duration_seconds // 60),
                         "compatible_gates": eligible,
                         "minimum_shift": disruptions.get(rid, 0)})
    return prepared


def earliest_free_start(bookings, earliest, duration):
    """Find earliest time when a resource can accept a reservation."""
    candidate = earliest
    for start, end in sorted(bookings):
        if candidate + duration <= start:
            break
        if candidate < end and candidate + duration > start:
            candidate = end
    return candidate


def greedy_schedule(prepared, teams, allow_reassignment):
    """Deterministic, conflict-free forward scheduler used as a CP-SAT hint.

    Rotations are considered in original start-time order. This is a feasible
    starting point, NOT a guarantee of an optimal or realistic airport plan.
    """
    reservations = defaultdict(list)
    assignments = {}

    for r in prepared:
        rid = r["rotation_id"]
        initial_start = r["start_min"] + r["minimum_shift"]
        duration = r["duration_min"]
        if r["locked"]:
            candidates_g = [r["gate_id"]]
            candidates_t = [r["team_id"]]
        elif allow_reassignment:
            candidates_g = [r["gate_id"]] + [g for g in r["compatible_gates"]
                                                  if g != r["gate_id"]]
            candidates_t = [r["team_id"]] + [t for t in teams if t != r["team_id"]]
        else:
            candidates_g = [r["gate_id"]]
            candidates_t = [r["team_id"]]

        aircraft_key = ("aircraft", r["registration"])
        aircraft_start = earliest_free_start(
            reservations[aircraft_key], initial_start, duration)

        best = None
        for gate in candidates_g:
            gate_key = ("gate", gate)
            for team in candidates_t:
                team_key = ("team", team)
                candidate = aircraft_start
                # Recheck until all three resource constraints agree.
                while True:
                    next_start = max(
                        earliest_free_start(reservations[aircraft_key], candidate, duration),
                        earliest_free_start(reservations[gate_key], candidate, duration),
                        earliest_free_start(reservations[team_key], candidate, duration),
                    )
                    if next_start == candidate:
                        break
                    candidate = next_start
                shift = candidate - r["start_min"]
                changes = int(gate != r["gate_id"]) + int(team != r["team_id"])
                # Minimise delay first, then changes, then prefer original resources.
                score = (shift, changes, gate != r["gate_id"], team != r["team_id"], gate, team)
                if best is None or score < best[0]:
                    best = (score, gate, team, candidate)

        if best is None or best[0][0] > MAX_SHIFT:
            return None
        if r["locked"] and best[0][0] != 0:
            # A booked past/in-progress operation must never be moved.
            return None
        _, gate, team, begins = best
        ends = begins + duration
        reservations[aircraft_key].append((begins, ends))
        reservations[("gate", gate)].append((begins, ends))
        reservations[("team", team)].append((begins, ends))
        assignments[rid] = {"shift": begins - r["start_min"],
                            "gate": gate, "team": team}
    return assignments


def assignment_metrics(assignments, prepared):
    if assignments is None:
        return None
    total = sum(a["shift"] for a in assignments.values())
    gate_changes = sum(assignments[r["rotation_id"]]["gate"] != r["gate_id"]
                       for r in prepared)
    team_changes = sum(assignments[r["rotation_id"]]["team"] != r["team_id"]
                       for r in prepared)
    return {"total_final_shift_minutes": total,
            "gate_changes": gate_changes, "team_changes": team_changes}




def metrics(plan, prepared):
    return {
        "total_final_shift_minutes": sum(v["shift"] for v in plan.values()),
        "gate_changes": sum(plan[r["rotation_id"]]["gate"] != r["gate_id"] for r in prepared),
        "team_changes": sum(plan[r["rotation_id"]]["team"] != r["team_id"] for r in prepared),
    }


def validate_plan(plan, prepared):
    """Independent interval overlap and minimum-shift validation."""
    resource_bookings = defaultdict(list)
    for r in prepared:
        rid = r["rotation_id"]
        a = plan[rid]
        if not isinstance(a["shift"], int) or not r["minimum_shift"] <= a["shift"] <= MAX_SHIFT:
            raise ValueError(f"Invalid shift for {rid}")
        if r["locked"] and (a["shift"] != 0 or a["gate"] != r["gate_id"]
                            or a["team"] != r["team_id"]):
            raise ValueError(f"Locked {r['operational_status']} rotation modified: {rid}")
        if a["gate"] not in r["compatible_gates"]:
            raise ValueError(f"Incompatible gate for {rid}")
        begin = r["start_min"] + a["shift"]
        end = begin + r["duration_min"]
        for resource in (("gate", a["gate"]), ("team", a["team"]),
                         ("aircraft", r["registration"])):
            resource_bookings[resource].append((begin, end, rid))
    for key, bookings in resource_bookings.items():
        bookings.sort()
        for (_, earlier_end, earlier_id), (later_begin, _, later_id) in zip(bookings, bookings[1:]):
            if earlier_end > later_begin:
                raise ValueError(f"Overlapping {key}: {earlier_id} and {later_id}")




def resource_changes(plan, prepared):
    m = metrics(plan, prepared)
    return m["gate_changes"] + m["team_changes"]


def resource_budget(args, disruptions, prepared):
    """Scenario-wide cap on individual gate/team changes; never above 2*N."""
    requested = getattr(args, "resource_change_budget", None)
    if requested is None:
        return min(2 * len(prepared), CHANGES_PER_DISRUPTION * len(disruptions))
    if type(requested) is not int or requested < 0:
        raise ValueError("resource_change_budget must be a non-negative integer")
    return min(2 * len(prepared), requested)


def score(plan, prepared):
    """Delay is strictly primary; changes break ties only."""
    m = metrics(plan, prepared)
    return (m["total_final_shift_minutes"],
            m["gate_changes"] + m["team_changes"])


def full_or_changed_plan(path, baseline, prepared, disruptions):
    """Load previous same-scenario results without trusting reported totals."""
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        if obj.get("scenario_id") != SCENARIO or obj.get("disruptions") != disruptions:
            return None
        if obj.get("simulation_clock_minutes", 0) != prepared[0]["simulation_clock_minutes"]:
            return None
        entries = obj.get("full_schedule") or obj.get("changed_rotations")
        if not isinstance(entries, list) or not entries:
            return None
        plan = {rid: dict(a) for rid, a in baseline.items()}
        seen = set()
        for entry in entries:
            rid = entry["rotation_id"]
            if rid in seen or rid not in plan:
                return None
            seen.add(rid)
            plan[rid] = {
                "shift": int(entry.get("shift_minutes", entry.get("final_shift_minutes"))),
                "gate": entry.get("gate", entry.get("assigned_gate")),
                "team": entry.get("team", entry.get("assigned_team")),
            }
        if obj.get("full_schedule") is not None and len(seen) != len(plan):
            return None
        validate_plan(plan, prepared)
        return plan
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None


def assign_teams(prepared, plan, team_ids):
    """Exact interval colouring for interchangeable identical ground teams.

    At a fixed schedule, the required number of team identities is exactly the
    peak number of simultaneous intervals. Prefer current team, then original.
    No unmodelled transfer time, staffing qualification or travel constraint.
    """
    team_ids = list(team_ids)
    busy = {team: -10**15 for team in team_ids}
    solution = {rid: dict(a) for rid, a in plan.items()}
    chronological = sorted(prepared, key=lambda r: (
        r["start_min"] + solution[r["rotation_id"]]["shift"], r["rotation_id"]
    ))
    for r in chronological:
        rid = r["rotation_id"]
        start = r["start_min"] + solution[rid]["shift"]
        available = [t for t in team_ids if busy[t] <= start]
        if not available:
            raise ValueError(f"Team capacity violated at {rid}")
        preferred = [solution[rid]["team"], r["team_id"]]
        if r["locked"]:
            if r["team_id"] not in available:
                raise ValueError(f"Locked ground team is unavailable for {rid}")
            chosen = r["team_id"]
        else:
            chosen = next((t for t in preferred if t in available), available[0])
        solution[rid]["team"] = chosen
        busy[chosen] = start + r["duration_min"]
    validate_plan(solution, prepared)
    return solution


def refine_team_assignments(prepared, plan, teams, seconds=6.0):
    """Fix times/gates; use CP-SAT to reduce named-team changes exactly.

    This solves a *separate* problem with no movement of any reservations, so
    it cannot increase delay or introduce new gate or aircraft conflicts.
    If no feasible improvement is found, return the already validated plan.
    """
    if seconds <= 0:
        return plan, "SKIPPED"
    model = cp_model.CpModel()
    intervals = defaultdict(list)
    choose = {}
    change_cost = []
    for r in prepared:
        rid = r["rotation_id"]
        begin = r["start_min"] + plan[rid]["shift"]
        end = begin + r["duration_min"]
        options = []
        for team in ([r["team_id"]] if r["locked"] else teams):
            b = model.new_bool_var(f"team_{rid}_{team}")
            choose[rid, team] = b
            options.append(b)
            intervals[team].append(model.new_optional_interval_var(
                begin, r["duration_min"], end, b, f"res_{rid}_{team}"
            ))
            model.add_hint(b, int(team == plan[rid]["team"]))
        model.add_exactly_one(options)
        change_cost.append(1 - choose[rid, r["team_id"]])
    for group in intervals.values():
        if len(group) > 1:
            model.add_no_overlap(group)
    model.minimize(sum(change_cost))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_search_workers = 8
    status = solver.solve(model)
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return plan, solver.status_name(status)
    candidate = {rid: dict(a) for rid, a in plan.items()}
    for r in prepared:
        rid = r["rotation_id"]
        candidate[rid]["team"] = next(t for t in teams if (rid, t) in choose and solver.value(choose[rid, t]))
    validate_plan(candidate, prepared)
    return (candidate if score(candidate, prepared) <= score(plan, prepared) else plan,
            solver.status_name(status))


def choose_neighbourhood(prepared, plan, disruptions, size, index, rng):
    """Focus on delayed reservations and nearby temporal/resource competitors."""
    eligible = [r for r in prepared if not r["locked"]]
    if size >= len(eligible):
        return {r["rotation_id"] for r in eligible}
    rows = {r["rotation_id"]: r for r in prepared}
    delayed = sorted((rid for rid, a in plan.items() if a["shift"] > 0),
                     key=lambda rid: (-plan[rid]["shift"], rid))
    if not delayed:
        return set(disruptions)
    # Alternates between biggest remaining shifts and other delayed clusters.
    if index % 3 == 0:
        focus = delayed[0]
    elif index % 3 == 1:
        focus = delayed[(index * 7) % len(delayed)]
    else:
        focus = rng.choice(delayed[:max(1, len(delayed) // 2)])
    anchor = rows[focus]
    anchor_time = anchor["start_min"] + plan[focus]["shift"]
    anchor_end = anchor_time + anchor["duration_min"]
    # Keep the currently delayed roots in play when they fit.
    roots = list(disruptions)
    first = list(dict.fromkeys([focus] + roots))[:size]
    chosen = set(first)

    def rank(r):
        rid = r["rotation_id"]
        a = plan[rid]
        s = r["start_min"] + a["shift"]
        e = s + r["duration_min"]
        gap = max(0, anchor_time - e, s - anchor_end)
        common_resource = (a["gate"] == plan[focus]["gate"] or
                           a["team"] == plan[focus]["team"])
        return (0 if common_resource else 1,
                gap + rng.random() * (25 if index % 2 else 5),
                -a["shift"], rid)

    for r in sorted(eligible, key=rank):
        if len(chosen) >= size:
            break
        chosen.add(r["rotation_id"])
    return chosen


def solve_neighbourhood(prepared, teams, current, active, seconds, seed, change_budget=None):
    """Optimize compatible gates + shifts with exact team capacity.

    No strict-improvement constraint: the incumbent itself remains a feasible
    assignment, avoiding false 'INFEASIBLE' results attributable to the search
    artificially forbidding the current plan.
    """
    model = cp_model.CpModel()
    gates = defaultdict(list)
    aircraft = defaultdict(list)
    team_reservations = []
    shifts = {}
    choices = {}
    current_total = sum(a["shift"] for a in current.values())
    active = set(active) - {r["rotation_id"] for r in prepared if r["locked"]}
    n = len(prepared)

    for r in prepared:
        rid, start, duration = r["rotation_id"], r["start_min"], r["duration_min"]
        if rid not in active:
            a = current[rid]
            begin = start + a["shift"]
            interval = model.new_interval_var(begin, duration, begin + duration, f"fixed_{rid}")
            gates[a["gate"]].append(interval)
            aircraft[r["registration"]].append(interval)
            team_reservations.append(interval)
            continue
        upper = min(MAX_SHIFT, current_total)  # broad but always includes incumbent
        shift = model.new_int_var(r["minimum_shift"], upper, f"shift_{rid}")
        shifts[rid] = shift
        begin = start + shift
        end = begin + duration
        aircraft[r["registration"]].append(model.new_interval_var(
            begin, duration, end, f"aircraft_{rid}"
        ))
        team_reservations.append(model.new_interval_var(
            begin, duration, end, f"team_capacity_{rid}"
        ))
        choices[rid] = {}
        for gate in r["compatible_gates"]:
            b = model.new_bool_var(f"gate_{rid}_{gate}")
            choices[rid][gate] = b
            gates[gate].append(model.new_optional_interval_var(
                begin, duration, end, b, f"res_{rid}_{gate}"
            ))
            model.add_hint(b, int(gate == current[rid]["gate"]))
        model.add_exactly_one(choices[rid].values())
        model.add_hint(shift, current[rid]["shift"])

    for group in list(gates.values()) + list(aircraft.values()):
        if len(group) > 1:
            model.add_no_overlap(group)
    model.add_cumulative(team_reservations, [1] * len(team_reservations), len(teams))

    frozen_minutes = sum(a["shift"] for rid, a in current.items() if rid not in active)
    delay_total = frozen_minutes + sum(shifts.values())
    # The incumbent is feasible by construction. Keep it feasible within a
    # resource-change budget, counting both fixed and active gate assignments.
    model.add(delay_total <= current_total)
    if change_budget is not None:
        frozen_gate_changes = sum(
            current[r["rotation_id"]]["gate"] != r["gate_id"]
            for r in prepared if r["rotation_id"] not in active
        )
        frozen_team_changes = sum(
            current[r["rotation_id"]]["team"] != r["team_id"]
            for r in prepared if r["rotation_id"] not in active
        )
        # Team identities are assigned in a later exact interval-colouring
        # pass. Reserving *no* future team-change allowance here would
        # exclude feasible improvements, so this is a necessary gate-side
        # bound. The completed plan is checked against the total budget.
        active_gate_changes = sum(
            1 - choices[r["rotation_id"]][r["gate_id"]]
            for r in prepared if r["rotation_id"] in active
        )
        model.add(frozen_gate_changes + frozen_team_changes + active_gate_changes
                  <= change_budget)
    # Lexicographic delay/gate changes; the team min-change stage is separate.
    gate_changes = sum(1 - choices[r["rotation_id"]][r["gate_id"]]
                       for r in prepared if r["rotation_id"] in active)
    model.minimize((n + 1) * delay_total + gate_changes)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_search_workers = 8
    solver.parameters.random_seed = seed
    status = solver.solve(model)
    info = {
        "status": solver.status_name(status),
        "seconds": round(solver.wall_time, 3),
        "active_rotations": len(active),
        "variables": len(model.proto.variables),
        "constraints": len(model.proto.constraints),
        "objective_bound": (solver.best_objective_bound if status in
                            (cp_model.FEASIBLE, cp_model.OPTIMAL) else None),
    }
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return None, info

    candidate = {rid: dict(a) for rid, a in current.items()}
    for rid in active:
        candidate[rid]["shift"] = int(solver.value(shifts[rid]))
        candidate[rid]["gate"] = next(
            gate for gate, b in choices[rid].items() if solver.value(b)
        )
    # Specific team assignment is deliberately separate from capacity.
    candidate = assign_teams(prepared, candidate, teams)
    validate_plan(candidate, prepared)
    return candidate, info



def optimise_approved_fallback(prepared, baseline, approved_options, *, seconds=4.0):
    """CP-SAT recovery when some originally proposed reassignments are not approved.

    `approved_options` is {rotation_id: {'gate': ..., 'team': ...}} for
    confirmations received on time. For each eligible rotation, the solver may
    retain the original gate/team pair or use its *approved* pair. Pending,
    declined and expired reassignments are not made available to the solver.

    No brand-new, unapproved gate/team reassignments are introduced. The
    unchanged-resource baseline is always a feasible candidate. This is a
    schedule for the original planning snapshot, not live re-dispatch at the
    later decision clock. No database files or checkpoint results are written.
    """
    if not 0 < seconds <= 120:
        raise ValueError("Fallback solver seconds must be between 0 and 120")
    validate_plan(baseline, prepared)
    rows = {r["rotation_id"]: r for r in prepared}
    if set(approved_options) - set(rows):
        raise ValueError("Confirmation refers to an unknown rotation")
    for rid, option in approved_options.items():
        row = rows[rid]
        if row["locked"]:
            raise ValueError(f"Cannot reassign locked rotation {rid}")
        if option["gate"] not in row["compatible_gates"] or not isinstance(option["team"], str):
            raise ValueError(f"Invalid approved resource for {rid}")

    model = cp_model.CpModel()
    by_resource = defaultdict(list)
    shifts = {}
    selected = {}
    change_penalties = []
    limit = metrics(baseline, prepared)["total_final_shift_minutes"]

    for r in prepared:
        rid = r["rotation_id"]
        earliest = r["minimum_shift"]
        if r["locked"]:
            shift = model.new_constant(0)
        else:
            shift = model.new_int_var(earliest, MAX_SHIFT, f"fallback_shift_{rid}")
            model.add_hint(shift, baseline[rid]["shift"])
        shifts[rid] = shift
        begin = r["start_min"] + shift
        end = begin + r["duration_min"]
        by_resource[("aircraft", r["registration"])].append(
            model.new_interval_var(begin, r["duration_min"], end, f"fallback_aircraft_{rid}"))

        original = (r["gate_id"], r["team_id"])
        proposed = approved_options.get(rid)
        alternatives = [original]
        if proposed is not None and not r["locked"]:
            approved_pair = (proposed["gate"], proposed["team"])
            if approved_pair != original:
                alternatives.append(approved_pair)
        if len(alternatives) == 1:
            gate, team = original
            for kind, name in (("gate", gate), ("team", team)):
                by_resource[(kind, name)].append(model.new_interval_var(
                    begin, r["duration_min"], end, f"fallback_{kind}_{rid}"))
            selected[rid] = None
        else:
            options = []
            for index, (gate, team) in enumerate(alternatives):
                use = model.new_bool_var(f"fallback_choice_{rid}_{index}")
                options.append(use)
                for kind, name in (("gate", gate), ("team", team)):
                    by_resource[(kind, name)].append(model.new_optional_interval_var(
                        begin, r["duration_min"], end, use, f"fallback_{kind}_{rid}_{index}"))
                # Explore the confirmed alternative first; it is permitted, not mandatory.
                model.add_hint(use, int(index == 1))
            model.add_exactly_one(options)
            selected[rid] = options[1]
            change_penalties.append(2 * options[1])

    for intervals in by_resource.values():
        if len(intervals) > 1:
            model.add_no_overlap(intervals)
    total = sum(shifts.values())
    model.add(total <= limit)
    # Delay strictly dominates resource changes at a one-minute granularity.
    model.minimize((2 * len(prepared) + 1) * total + sum(change_penalties))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_search_workers = 8
    solver.parameters.random_seed = SEED
    status = solver.solve(model)
    diagnostic = {"status": solver.status_name(status),
                  "seconds": round(solver.wall_time, 3),
                  "approved_options": len(approved_options),
                  "baseline_minutes": limit,
                  "candidate_minutes": None,
                  "approved_pairs_used": [],
                  "proven_no_better_plan": False,
                  "outcome": "no_verified_candidate",
                  "optimised": False}
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        # UNKNOWN commonly means the bounded search expired without a solution;
        # never present this as proof that a better contingency cannot exist.
        return {rid: dict(action) for rid, action in baseline.items()}, diagnostic

    candidate = {}
    for r in prepared:
        rid = r["rotation_id"]
        permission = approved_options.get(rid)
        take_approved = selected[rid] is not None and bool(solver.value(selected[rid]))
        candidate[rid] = {
            "shift": int(solver.value(shifts[rid])),
            "gate": permission["gate"] if take_approved else r["gate_id"],
            "team": permission["team"] if take_approved else r["team_id"],
        }
    validate_plan(candidate, prepared)
    diagnostic["candidate_minutes"] = metrics(candidate, prepared)["total_final_shift_minutes"]
    diagnostic["approved_pairs_used"] = [
        rid for rid, option in approved_options.items()
        if (candidate[rid]["gate"], candidate[rid]["team"]) ==
           (option["gate"], option["team"])
        and (option["gate"], option["team"]) !=
            (rows[rid]["gate_id"], rows[rid]["team_id"])
    ]
    if score(candidate, prepared) < score(baseline, prepared):
        diagnostic["optimised"] = True
        diagnostic["outcome"] = "verified_improvement"
        return candidate, diagnostic
    diagnostic["proven_no_better_plan"] = status == cp_model.OPTIMAL
    diagnostic["outcome"] = ("no_better_plan_proven" if status == cp_model.OPTIMAL
                             else "no_improvement_found_within_limit")
    return {rid: dict(action) for rid, action in baseline.items()}, diagnostic


def save_result(prepared, best, baseline, disruptions, history, source,
                elapsed, output, final=False, change_budget=None):
    initial = sum(disruptions.values())
    base = metrics(baseline, prepared)
    recovered = metrics(best, prepared)
    changed = [
        {"rotation_id": r["rotation_id"],
         "old_gate": r["gate_id"], "new_gate": best[r["rotation_id"]]["gate"],
         "old_team": r["team_id"], "new_team": best[r["rotation_id"]]["team"],
         "shift_minutes": best[r["rotation_id"]]["shift"]}
        for r in prepared if (
            best[r["rotation_id"]]["gate"] != r["gate_id"] or
            best[r["rotation_id"]]["team"] != r["team_id"]
        )
    ]
    total = recovered["total_final_shift_minutes"]
    data = {
        "scenario_id": SCENARIO,
        "method": "CP-SAT multi-neighbourhood delay-first with exact interchangeable-team capacity and team reassignment optimisation",
        "simulated": True,
        "disruptions": disruptions,
        "baseline": base,
        "recovery": recovered,
        "baseline_total_shift_minutes": base["total_final_shift_minutes"],
        "recovery_total_shift_minutes": total,
        "unavoidable_initial_shift_minutes": initial,
        "additional_shift_beyond_initial_minutes": total - initial,
        "additional_shift_baseline_minutes": base["total_final_shift_minutes"] - initial,
        "cascading_shift_reduction_minutes": base["total_final_shift_minutes"] - total,
        "propagated_shift_minutes": sum(best[r["rotation_id"]]["shift"] for r in prepared if r["rotation_id"] not in disruptions),
        "baseline_propagated_shift_minutes": sum(baseline[r["rotation_id"]]["shift"] for r in prepared if r["rotation_id"] not in disruptions),
        "reduction_percent": round(100 * (base["total_final_shift_minutes"] - total) /
                                   max(1, base["total_final_shift_minutes"]), 3),
        "delayed_rotations": sum(best[r["rotation_id"]]["shift"] > 0 for r in prepared),
        "propagated_delayed_rotations": sum(best[r["rotation_id"]]["shift"] > 0 for r in prepared if r["rotation_id"] not in disruptions),
        "changed_rotations": changed,
        "objective_lexicographic": [total, recovered["gate_changes"] + recovered["team_changes"]],
        "resource_change_budget": change_budget,
        "resource_change_total": recovered["gate_changes"] + recovered["team_changes"],
        "resource_policy": "Minimise cumulative shift within resource-change budget; break equal-delay ties by minimising reassignments",
        "optimality_proven": False,
        "modelled_metric": "cumulative shifts of resource reservation starts, not measured flight departure delays",
        "prior_solution_source": source,
        "elapsed_seconds": round(elapsed, 3),
        "history": history,
        "full_schedule": [
            {"rotation_id": r["rotation_id"], "shift_minutes": best[r["rotation_id"]]["shift"],
             "gate": best[r["rotation_id"]]["gate"], "team": best[r["rotation_id"]]["team"]}
            for r in prepared
        ],
        "validated": True,
        "simulation_clock_minutes": prepared[0].get("simulation_clock_minutes", 0),
        "operational_status_counts": {
            status: sum(r["operational_status"] == status for r in prepared)
            for status in ("completed", "in_progress", "upcoming")
        },
        "locked_rotations": [r["rotation_id"] for r in prepared if r["locked"]],
        "reassignment_policy": "Completed and in-progress operations are immutable; only upcoming operations may change",
        "final_checkpoint": final,
        "limitations": "Reservation-shift proxy; no direct flight departure/passenger delay. Identical teams, no travel, staffing, curfews, maintenance or crew legality constraints. All reservations use original fixed durations.",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temp.replace(output)
    return data


def run(args, disruptions=None):
    disruptions = dict(DISRUPTIONS if disruptions is None else disruptions)
    rotations, gates, teams = read_scenario()
    clock = getattr(args, "clock_minutes", 0)
    prepared = prepare(rotations, gates, teams, disruptions, clock_minutes=clock)
    baseline = greedy_schedule(prepared, teams, allow_reassignment=False)
    if baseline is None:
        raise RuntimeError("Cannot construct a feasible fixed-resource baseline")
    validate_plan(baseline, prepared)
    incumbent = {rid: dict(a) for rid, a in baseline.items()}
    change_budget = resource_budget(args, disruptions, prepared)
    source = "fixed_resource_baseline"
    for name in PREVIOUS:
        path = ROOT / "Testing" / name
        imported = full_or_changed_plan(path, baseline, prepared, disruptions)
        if (imported is not None and resource_changes(imported, prepared) <= change_budget
                and score(imported, prepared) < score(incumbent, prepared)):
            incumbent = imported
            source = name
    print("AERIS RECOVERY ENGINE — DELAY FIRST, RESOURCE STABILITY SECOND", flush=True)
    counts = {status: sum(r["operational_status"] == status for r in prepared)
              for status in ("completed", "in_progress", "upcoming")}
    print(f"Simulation clock: +{clock} minutes from scenario start | statuses: {counts}", flush=True)
    print("Baseline:", metrics(baseline, prepared), flush=True)
    print("Starting:", metrics(incumbent, prepared), "from", source, flush=True)
    print("Resource-change budget:", change_budget, "combined gate/team changes", flush=True)
    print("Initial-disruption theoretical floor:", sum(disruptions.values()), flush=True)
    print("No artificial percentage target and no artificial strict-improvement infeasibility.", flush=True)

    rng = random.Random(SEED)
    history = []
    started = time.perf_counter()
    sizes = [18, 25, 32, 40, 50, 65, 80, 100, 125, len(prepared)]
    rounds = (sizes + [32, 45, 65, 90, len(prepared)])[:args.rounds]
    for i, size in enumerate(rounds):
        size = min(size, len(prepared))
        active = choose_neighbourhood(prepared, incumbent, disruptions, size, i, rng)
        candidate, diag = solve_neighbourhood(
            prepared, teams, incumbent, active,
            seconds=args.seconds, seed=SEED + 997 * i, change_budget=change_budget
        )
        accepted = False
        if candidate is not None:
            # Refinement may reduce team changes enough to satisfy the budget.
            candidate, team_status = refine_team_assignments(
                prepared, candidate, teams, seconds=args.team_seconds
            )
            diag["team_refinement_status"] = team_status
            if resource_changes(candidate, prepared) > change_budget:
                diag["budget_rejection"] = True
            if (resource_changes(candidate, prepared) <= change_budget
                    and score(candidate, prepared) < score(incumbent, prepared)):
                incumbent = candidate
                accepted = True
        diag["round"] = i + 1
        diag["improved"] = accepted
        diag["best"] = metrics(incumbent, prepared)
        history.append(diag)
        print(f"Round {i+1:02} | size={size:3} | {diag['status']:10} | "
              f"best={score(incumbent, prepared)[0]:4} min | "
              f"gate={diag['best']['gate_changes']:3} "
              f"team={diag['best']['team_changes']:3} | "
              f"better={accepted}", flush=True)
        save_result(prepared, incumbent, baseline, disruptions, history, source,
                    time.perf_counter() - started, OUTPUT, change_budget=change_budget)
        if score(incumbent, prepared)[0] == sum(disruptions.values()):
            print("Reached proven absolute delay floor.", flush=True)
            break

    validate_plan(incumbent, prepared)
    final = save_result(prepared, incumbent, baseline, disruptions, history,
                        source, time.perf_counter() - started, OUTPUT, final=True,
                        change_budget=change_budget)
    print("\nFINAL", flush=True)
    print("Baseline:", final["baseline"], flush=True)
    print("Recovery:", final["recovery"], flush=True)
    print("Cumulative reservation shift reduction:", final["cascading_shift_reduction_minutes"],
          f"minutes ({final['reduction_percent']}%)", flush=True)
    print("Remaining beyond initiating delays:", final["additional_shift_beyond_initial_minutes"],
          "minutes", flush=True)
    print("Results saved:", OUTPUT, flush=True)
    return final


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clock-minutes", type=int, default=0,
                        help="Simulation clock in minutes since first reservation (default 0)")
    parser.add_argument("--seconds", type=float, default=18,
                        help="CP-SAT seconds per neighbourhood (default 18)")
    parser.add_argument("--team-seconds", type=float, default=4,
                        help="Team-name refinement seconds per neighbourhood (default 4)")
    parser.add_argument("--resource-change-budget", type=int, default=None,
                        help="Maximum combined gate/team changes (default: 24 per initiating disruption)")
    parser.add_argument("--rounds", type=int, default=15,
                        help="Number of neighbourhood rounds, up to 15 (default 15)")
    args = parser.parse_args()
    if args.resource_change_budget is not None and args.resource_change_budget < 0:
        parser.error("--resource-change-budget must be >= 0")
    if args.clock_minutes < 0:
        parser.error("--clock-minutes must be non-negative")
    if args.seconds <= 0 or args.team_seconds < 0 or not 1 <= args.rounds <= 15:
        parser.error("Use --seconds > 0, --team-seconds >= 0 and 1 <= --rounds <= 15")
    return args


def optimise(disruptions: dict[str, int], *, time_limit_seconds: float = SOLVER_SECONDS,
             clock_minutes: int = 0, resource_change_budget: int | None = None):
    """Programmatic entry point: current same-schema simulation and full result."""
    if time_limit_seconds <= 0:
        raise ValueError("time_limit_seconds must be > 0")
    args = argparse.Namespace(clock_minutes=clock_minutes, seconds=float(time_limit_seconds),
                              team_seconds=min(4.0, float(time_limit_seconds)),
                              resource_change_budget=resource_change_budget,
                              rounds=15)
    return run(args, disruptions)


if __name__ == "__main__":
    run(parse_args())
