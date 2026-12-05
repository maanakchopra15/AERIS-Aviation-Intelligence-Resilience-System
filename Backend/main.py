"""AERIS local read-only API: operational feed, FlightChain and ripple simulation.
Run from AERIS root:
    py -3.13 -m uvicorn main:app --app-dir Backend --reload
"""

import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta
from argparse import Namespace
from threading import Lock
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "Data" / "aeris.db"
DEFAULT_SCENARIO = "heathrow_300_v1"
RESOURCE_FIELDS = (
    ("aircraft", "aircraft_registration"),
    ("gate", "gate_id"),
    ("team", "ground_team_id"),
)

RECOVERY_LOCK = Lock()  # Serialise checkpoint writes and bounded contingency searches.
_fallback_cache = {}  # Short-lived, in-process validated contingency solutions.

app = FastAPI(
    title="AERIS API",
    description="Local API for simulated Heathrow operations and disruption research.",
    version="0.2.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@contextmanager
def db_connection():
    if not DB_PATH.is_file():
        raise HTTPException(
            status_code=503,
            detail="AERIS database not found. Run: py -3.13 Backend/database.py",
        )
    connection = None
    try:
        connection = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
    except sqlite3.Error as exc:
        raise HTTPException(status_code=500, detail=f"Database error: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()


def select_rows(sql: str, params: tuple = ()) -> list[dict]:
    with db_connection() as connection:
        return [dict(row) for row in connection.execute(sql, params).fetchall()]


def fetch_rotations(scenario_id: str = DEFAULT_SCENARIO) -> list[dict]:
    return select_rows("""
        SELECT r.scenario_id, r.rotation_id,
               r.registration AS aircraft_registration, a.aircraft_type,
               r.gate_id, r.team_id AS ground_team_id,
               r.reservation_start, r.reservation_end,
               r.minimum_turnaround_min, r.source_date, r.schedule_source
        FROM rotations AS r
        JOIN aircraft AS a ON a.registration = r.registration
        WHERE r.scenario_id = ?
        ORDER BY r.reservation_start, r.rotation_id
    """, (scenario_id,))


@app.get("/")
def home():
    index = ROOT / "Frontend" / "dist" / "index.html"
    if index.is_file():
        return FileResponse(index)
    return {"project": "AERIS", "message": "Airport disruption research API", "docs": "/docs"}


@app.get("/api/health")
def health():
    with db_connection() as connection:
        movements = connection.execute("SELECT COUNT(*) FROM movements").fetchone()[0]
        rotations = connection.execute("SELECT COUNT(*) FROM rotations").fetchone()[0]
    return {"status": "ok", "database": "connected", "movements": movements, "rotations": rotations}


@app.get("/api/scenarios")
def scenarios():
    return select_rows("""
        SELECT scenario_id, name, airport, data_source, is_simulated
        FROM scenarios ORDER BY scenario_id
    """)


@app.get("/api/flights")
def flights(
    scenario_id: str = DEFAULT_SCENARIO,
    movement_type: str | None = Query(default=None, pattern="^(arrival|departure)$"),
    limit: int = Query(default=50, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
):
    return select_rows("""
        SELECT m.scenario_id, m.rotation_id, m.flight_id, m.movement_type,
               m.origin, m.destination, m.scheduled_start, m.scheduled_end,
               r.registration AS aircraft_registration, a.aircraft_type,
               r.gate_id, r.team_id AS ground_team_id, r.schedule_source
        FROM movements AS m
        JOIN rotations AS r
          ON r.scenario_id = m.scenario_id AND r.rotation_id = m.rotation_id
        JOIN aircraft AS a ON a.registration = r.registration
        WHERE m.scenario_id = ?
          AND (? IS NULL OR m.movement_type = ?)
        ORDER BY m.scheduled_start, m.rotation_id, m.movement_type
        LIMIT ? OFFSET ?
    """, (scenario_id, movement_type, movement_type, limit, offset))


@app.get("/api/rotations")
def rotations(
    scenario_id: str = DEFAULT_SCENARIO,
    limit: int = Query(default=50, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
):
    return fetch_rotations(scenario_id)[offset:offset + limit]


@app.get("/api/gates")
def gates():
    return select_rows("""
        SELECT g.gate_id, g.supports_widebody,
               COUNT(r.rotation_id) AS assigned_rotations
        FROM gates AS g
        LEFT JOIN rotations AS r ON r.gate_id = g.gate_id
        GROUP BY g.gate_id, g.supports_widebody
        ORDER BY g.gate_id
    """)


@app.get("/api/ground-teams")
def ground_teams():
    return select_rows("""
        SELECT t.team_id, COUNT(r.rotation_id) AS assigned_rotations
        FROM ground_teams AS t
        LEFT JOIN rotations AS r ON r.team_id = t.team_id
        GROUP BY t.team_id
        ORDER BY t.team_id
    """)


def resource_keys(rotation: dict) -> list[tuple[str, str]]:
    return [(kind, str(rotation[field])) for kind, field in RESOURCE_FIELDS]


def get_rotation(scenario: list[dict], rotation_id: str) -> dict:
    rotation = next((r for r in scenario if r["rotation_id"] == rotation_id), None)
    if rotation is None:
        raise HTTPException(status_code=404, detail=f"Rotation {rotation_id} not found")
    return rotation


@app.get("/api/flightchain/{rotation_id}")
def flightchain(rotation_id: str):
    rotation_id = rotation_id.strip().upper()
    scenario = fetch_rotations()
    selected = get_rotation(scenario, rotation_id)
    selected_resources = set(resource_keys(selected))
    related = [
        r for r in scenario
        if r["rotation_id"] != rotation_id
        and selected_resources.intersection(resource_keys(r))
    ]

    def rotation_node(r: dict, selected_node: bool = False) -> dict:
        return {
            "id": r["rotation_id"],
            "type": "rotation",
            "label": r["rotation_id"],
            "selected": selected_node,
            "start": r["reservation_start"],
            "end": r["reservation_end"],
        }

    nodes = [rotation_node(selected, True)] + [rotation_node(r) for r in related]
    resources = resource_keys(selected)
    for kind, identifier in resources:
        nodes.append({
            "id": f"{kind}:{identifier}",
            "type": kind,
            "label": identifier,
            "selected": False,
        })

    edges = []
    for r in [selected] + related:
        keys = set(resource_keys(r))
        for kind, identifier in resources:
            if (kind, identifier) in keys:
                edges.append({
                    "source": r["rotation_id"],
                    "target": f"{kind}:{identifier}",
                    "type": "resource_assignment",
                })

    return {
        "scenario_id": DEFAULT_SCENARIO,
        "selected_rotation": rotation_id,
        "resource_count": len(resources),
        "related_rotation_count": len(related),
        "nodes": nodes,
        "edges": edges,
    }



@app.get("/api/flightchain/{rotation_id}/traverse")
def traverse_flightchain(
    rotation_id: str,
    algorithm: str = Query(default="bfs", pattern="^(bfs|dfs)$"),
    depth: int = Query(default=4, ge=1, le=6),
):
    """Explore shared-resource connectivity, not physical delay causation.

    A bipartite undirected NetworkX graph joins each rotation to its assigned
    aircraft, gate and ground team. BFS explores nearest connections first;
    DFS explores one branch before backtracking. The depth counts graph edges,
    so depth=2 reaches directly related rotations via one shared resource.
    """
    import networkx as nx

    scenario = fetch_rotations()
    selected_id = rotation_id.strip().upper()
    if not any(r["rotation_id"] == selected_id for r in scenario):
        raise HTTPException(status_code=404, detail=f"Rotation {selected_id} not found")

    graph = nx.Graph()
    for rotation in scenario:
        rid = rotation["rotation_id"]
        graph.add_node(rid, kind="rotation")
        for kind, resource_id in resource_keys(rotation):
            resource_node = f"{kind}:{resource_id}"
            graph.add_node(resource_node, kind=kind)
            graph.add_edge(rid, resource_node)

    if algorithm == "bfs":
        traversed_edges = list(nx.bfs_edges(graph, selected_id, depth_limit=depth))
    else:
        traversed_edges = list(nx.dfs_edges(graph, selected_id, depth_limit=depth))

    # Each edge introduces one previously unseen node in this traversal tree.
    discovered = [selected_id]
    distance = {selected_id: 0}
    for parent, child in traversed_edges:
        discovered.append(child)
        distance[child] = distance[parent] + 1

    rotations = [
        {"rotation_id": node, "hops": distance[node]}
        for node in discovered
        if node != selected_id and graph.nodes[node]["kind"] == "rotation"
    ]
    return {
        "scenario_id": DEFAULT_SCENARIO,
        "selected_rotation": selected_id,
        "algorithm": algorithm.upper(),
        "max_depth": depth,
        "graph_node_count": graph.number_of_nodes(),
        "graph_edge_count": graph.number_of_edges(),
        "visited_node_count": len(discovered),
        "related_rotation_count": len(rotations),
        "related_rotations": rotations,
        "traversal_order": discovered,
        "note": "Connectivity only: shared resources do not prove an overlap, delay or causal ripple.",
    }


def parse_times(scenario: list[dict]) -> tuple[dict, dict]:
    starts = {r["rotation_id"]: datetime.fromisoformat(r["reservation_start"]) for r in scenario}
    ends = {r["rotation_id"]: datetime.fromisoformat(r["reservation_end"]) for r in scenario}
    return starts, ends


def resource_bookings(scenario: list[dict], starts: dict) -> dict:
    bookings = defaultdict(list)
    for r in scenario:
        for key in resource_keys(r):
            bookings[key].append(r["rotation_id"])
    for ids in bookings.values():
        ids.sort(key=lambda rid: (starts[rid], rid))
    return bookings


def detect_resource_conflicts(bookings: dict, starts: dict, ends: dict, shifts: dict) -> list[dict]:
    conflicts = []
    for (kind, identifier), ids in bookings.items():
        for previous_id, current_id in zip(ids, ids[1:]):
            previous_end = ends[previous_id] + timedelta(minutes=shifts[previous_id])
            current_start = starts[current_id] + timedelta(minutes=shifts[current_id])
            if current_start < previous_end:
                overlap = (previous_end - current_start).total_seconds() / 60
                conflicts.append({
                    "resource_type": kind,
                    "resource_id": identifier,
                    "earlier_rotation": previous_id,
                    "later_rotation": current_id,
                    "overlap_minutes": round(overlap, 2),
                })
    return conflicts




class Disruption(BaseModel):
    rotation_id: str = Field(min_length=1, max_length=20)
    delay_minutes: int = Field(ge=1, le=240)


class MultiRippleRequest(BaseModel):
    disruptions: list[Disruption] = Field(min_length=1, max_length=20)


def run_ripple_simulation(disruptions: list[Disruption]) -> dict:
    """Simulate all initial delays on ONE fresh, read-only baseline schedule.

    Each initial delay is a minimum shift. Further shifts may be needed if
    two delayed rotations or their downstream activities compete for a resource.
    Existing gate, aircraft and team assignments, and baseline ordering remain
    fixed. This is a hold-and-postpone baseline, NOT an optimiser.
    """
    scenario = fetch_rotations()
    known_ids = {r["rotation_id"] for r in scenario}
    initial_delays = {}

    for item in disruptions:
        rid = item.rotation_id.strip().upper()
        if rid not in known_ids:
            raise HTTPException(status_code=404, detail=f"Rotation {rid} not found")
        if rid in initial_delays:
            raise HTTPException(
                status_code=422,
                detail=f"Rotation {rid} appears more than once; enter one delay per rotation",
            )
        initial_delays[rid] = item.delay_minutes

    starts, ends = parse_times(scenario)
    bookings = resource_bookings(scenario, starts)
    shifts = {r["rotation_id"]: 0.0 for r in scenario}
    baseline_conflicts = detect_resource_conflicts(bookings, starts, ends, shifts)
    if baseline_conflicts:
        raise HTTPException(status_code=409, detail="Baseline schedule contains resource conflicts")

    # Apply EVERY disruption first, then calculate conflicts ONCE.
    shifts.update(initial_delays)
    direct_conflicts = detect_resource_conflicts(bookings, starts, ends, shifts)

    events = []
    for iteration in range(1, len(scenario) + 2):
        changed = False
        for (kind, identifier), ids in bookings.items():
            for previous_id, current_id in zip(ids, ids[1:]):
                current_start = starts[current_id] + timedelta(minutes=shifts[current_id])
                previous_end = ends[previous_id] + timedelta(minutes=shifts[previous_id])
                if current_start >= previous_end:
                    continue

                extra = (previous_end - current_start).total_seconds() / 60
                shifts[current_id] += extra
                changed = True
                events.append({
                    "iteration": iteration,
                    "resource_type": kind,
                    "resource_id": identifier,
                    "caused_by": previous_id,
                    "affected_rotation": current_id,
                    "additional_shift_minutes": round(extra, 2),
                    "cumulative_shift_minutes": round(shifts[current_id], 2),
                })
        if not changed:
            break
    else:
        raise HTTPException(status_code=500, detail="Ripple simulation did not converge")

    remaining = detect_resource_conflicts(bookings, starts, ends, shifts)
    affected = [
        {
            "rotation_id": r["rotation_id"],
            "initial_delay_minutes": initial_delays.get(r["rotation_id"], 0),
            "final_shift_minutes": round(shifts[r["rotation_id"]], 2),
            "propagated_delay_minutes": round(
                shifts[r["rotation_id"]] - initial_delays.get(r["rotation_id"], 0), 2
            ),
            "is_initiating_disruption": r["rotation_id"] in initial_delays,
        }
        for r in scenario
        if shifts[r["rotation_id"]] > 0
    ]
    downstream = [
        {
            "rotation_id": r["rotation_id"],
            "additional_delay_minutes": round(shifts[r["rotation_id"]], 2),
        }
        for r in scenario
        if r["rotation_id"] not in initial_delays and shifts[r["rotation_id"]] > 0
    ]

    return {
        "scenario_id": DEFAULT_SCENARIO,
        "simulation_type": "hold_and_postpone_baseline",
        "schedule_source": "simulated",
        "disruptions": [
            {"rotation_id": rid, "delay_minutes": minutes}
            for rid, minutes in initial_delays.items()
        ],
        "initial_disruption_count": len(initial_delays),
        "direct_conflict_count": len(direct_conflicts),
        "direct_conflicts": direct_conflicts,
        "affected_rotation_count": len(affected),
        "affected_rotations": affected,
        "downstream_rotation_count": len(downstream),
        "downstream_rotations": downstream,
        "total_downstream_delay_minutes": round(
            sum(item["additional_delay_minutes"] for item in downstream), 2
        ),
        "total_final_shift_minutes": round(sum(shifts.values()), 2),
        "propagation_event_count": len(events),
        "propagation_events": events,
        "remaining_conflict_count": len(remaining),
        "remaining_conflicts": remaining,
        "recovery_valid": len(remaining) == 0,
        "note": (
            "All initial delays applied together. Resource assignment and baseline "
            "order are fixed; additional postponements may affect initially delayed "
            "rotations. No live data, gate reassignment or optimisation."
        ),
    }


@app.post("/api/ripple/multi")
def analyse_multiple_disruptions(request: MultiRippleRequest):
    """Request body: {"disruptions":[{"rotation_id":"R001","delay_minutes":15}, ...]}."""
    return run_ripple_simulation(request.disruptions)


@app.get("/api/ripple/{rotation_id}")
def analyse_ripple(rotation_id: str, delay_minutes: int = Query(default=30)):
    """Keep the existing single-disruption endpoint compatible."""
    if delay_minutes not in (15, 30, 45, 60):
        raise HTTPException(status_code=422, detail="Delay must be 15, 30, 45 or 60 minutes.")
    result = run_ripple_simulation([
        Disruption(rotation_id=rotation_id, delay_minutes=delay_minutes)
    ])
    result["selected_rotation"] = rotation_id.strip().upper()
    result["initial_delay_minutes"] = delay_minutes
    return result


# --- Recovery Engine ---------------------------------------------------------
# The optimisation reads the original scenario and writes only a Testing
# checkpoint. It never updates the SQLite scenario database.
class RecoveryRequest(BaseModel):
    disruptions: list[Disruption] = Field(min_length=1, max_length=20)
    clock_minutes: int = Field(default=0, ge=0, le=1440)
    search_mode: str = Field(default="standard", pattern="^(quick|standard|deep)$")


@app.get("/api/recovery/context")
def recovery_context(clock_minutes: int = Query(default=0, ge=0, le=1440)):
    scenario = fetch_rotations()
    if not scenario:
        raise HTTPException(status_code=503, detail="Scenario is empty")
    first = min(datetime.fromisoformat(r["reservation_start"]) for r in scenario)
    anchor = first.replace(second=0, microsecond=0)
    clock = anchor + timedelta(minutes=clock_minutes)
    result = []
    for r in scenario:
        start = datetime.fromisoformat(r["reservation_start"])
        end = datetime.fromisoformat(r["reservation_end"])
        status = "completed" if end <= clock else "in_progress" if start < clock else "upcoming"
        result.append({
            "rotation_id": r["rotation_id"],
            "aircraft_registration": r["aircraft_registration"],
            "gate_id": r["gate_id"],
            "ground_team_id": r["ground_team_id"],
            "reservation_start": r["reservation_start"],
            "reservation_end": r["reservation_end"],
            "status": status,
            "eligible": status == "upcoming",
        })
    return {
        "scenario_id": DEFAULT_SCENARIO,
        "scenario_start": anchor.isoformat(timespec="minutes"),
        "clock_minutes": clock_minutes,
        "simulation_datetime": clock.isoformat(timespec="minutes"),
        "rotations": result,
        "status_counts": {
            status: sum(item["status"] == status for item in result)
            for status in ("completed", "in_progress", "upcoming")
        },
        "simulated": True,
    }


@app.post("/api/recovery/optimise")
def optimise_recovery(request: RecoveryRequest):
    # Keep engine imports lazy so existing /api/flights, /api/ripple and
    # /api/flightchain remain available if OR-Tools is not installed.
    try:
        import recovery_engine
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=f"Recovery Engine dependency unavailable: {exc}") from exc

    scenario_ids = {r["rotation_id"] for r in fetch_rotations()}
    disruptions: dict[str, int] = {}
    for entry in request.disruptions:
        rotation_id = entry.rotation_id.strip().upper()
        if rotation_id not in scenario_ids:
            raise HTTPException(status_code=404, detail=f"Rotation {rotation_id} not found")
        if rotation_id in disruptions:
            raise HTTPException(status_code=422, detail=f"Duplicate disruption for {rotation_id}")
        disruptions[rotation_id] = entry.delay_minutes

    # A bounded preview, with an optional deeper research run. Previous valid
    # matching checkpoints can be reused by the engine for continuity.
    modes = {
        "quick": (3, 4.0, 1.0),
        "standard": (7, 8.0, 2.0),
        "deep": (15, 18.0, 4.0),
    }
    rounds, seconds, team_seconds = modes[request.search_mode]
    args = Namespace(clock_minutes=request.clock_minutes,
                     seconds=seconds, team_seconds=team_seconds, rounds=rounds)
    if not RECOVERY_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A recovery search is already running. Please retry after it completes.")
    try:
        result = recovery_engine.run(args, disruptions)
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        # Keep error response readable; log the real traceback in the terminal.
        import logging
        logging.getLogger("aeris.recovery").exception("Recovery optimisation failed")
        raise HTTPException(status_code=500, detail="Recovery engine failed. See the FastAPI terminal for details.") from exc
    finally:
        RECOVERY_LOCK.release()
    return {
        **result,
        "search_mode": request.search_mode,
        "is_preview": True,
        "database_unchanged": True,
        "recovery_options": [
            {"id": "baseline", "name": "Hold and postpone", "metrics": result["baseline"]},
            {"id": "optimised", "name": "OR-Tools recommended", "metrics": result["recovery"]},
        ],
    }


# DECISION INTELLIGENCE ----------------------------------------------------
# An explicit research-only approval workflow built on the *validated* recovery
# schedule. "Unknown" here means gate/team reassignment approval, not live airport
# telemetry. Deadlines use declared preparation times (modelling assumptions).
class DecisionAction(BaseModel):
    rotation_id: str = Field(min_length=1, max_length=20)
    gate: str = Field(min_length=1, max_length=32)
    team: str = Field(min_length=1, max_length=32)
    shift_minutes: int = Field(ge=0, le=480)


class DecisionRequest(BaseModel):
    disruptions: list[Disruption] = Field(min_length=1, max_length=20)
    clock_minutes: int = Field(ge=0, le=1440)
    full_schedule: list[DecisionAction] = Field(min_length=1, max_length=300)
    # Explicit assumptions for the experimental approval process, not real
    # airport standards. For a modified gate+team, both lead times apply.
    gate_lead_minutes: int = Field(default=10, ge=0, le=120)
    team_lead_minutes: int = Field(default=15, ge=0, le=120)
    confirmations: dict[str, str] = Field(default_factory=dict)
    decision_clock_minutes: int | None = Field(default=None, ge=0, le=1440)
    confirmation_minutes: dict[str, int] = Field(default_factory=dict)


@app.post("/api/decision/analyse")
def analyse_decision(request: DecisionRequest):
    """Prioritise approval questions, calculate deadlines, verify a fallback.

    No recovery optimisation is rerun. Both schedules are independently checked
    against the *current* SQLite scenario and simulation clock. The fallback is
    the original-resource hold/postpone schedule; a rejected reassignment is
    treated as an approval refusal, not as physical resource unavailability.
    """
    try:
        import recovery_engine as re
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=f"OR-Tools unavailable: {exc}") from exc

    disruptions = {}
    for item in request.disruptions:
        rid = item.rotation_id.strip().upper()
        if rid in disruptions:
            raise HTTPException(status_code=422, detail=f"Duplicate disruption: {rid}")
        disruptions[rid] = item.delay_minutes
    try:
        rotations, gates, teams = re.read_scenario()
        prepared = re.prepare(rotations, gates, teams, disruptions,
                              clock_minutes=request.clock_minutes)
        original = {row["rotation_id"]: row for row in prepared}
        schedule = {}
        for entry in request.full_schedule:
            rid = entry.rotation_id.strip().upper()
            if rid in schedule or rid not in original:
                raise ValueError(f"Duplicate or unknown plan rotation: {rid}")
            schedule[rid] = {"shift": entry.shift_minutes,
                             "gate": entry.gate, "team": entry.team}
        if set(schedule) != set(original):
            raise ValueError("The recovery plan must include every scenario rotation")
        re.validate_plan(schedule, prepared)
        baseline = re.greedy_schedule(prepared, teams, allow_reassignment=False)
        if baseline is None:
            raise ValueError("No feasible baseline exists for this scenario")
        re.validate_plan(baseline, prepared)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"Decision input is not feasible: {exc}") from exc

    rec = re.metrics(schedule, prepared)
    base = re.metrics(baseline, prepared)
    if rec["total_final_shift_minutes"] > base["total_final_shift_minutes"]:
        raise HTTPException(status_code=422, detail="Recovery plan is worse than baseline")

    decision_clock = (request.clock_minutes if request.decision_clock_minutes is None
                      else request.decision_clock_minutes)
    if decision_clock < request.clock_minutes:
        raise HTTPException(status_code=422, detail="Decision clock cannot precede the recovery snapshot")

    items = []
    for r in prepared:
        rid = r["rotation_id"]
        a = schedule[rid]
        gate_change = a["gate"] != r["gate_id"]
        team_change = a["team"] != r["team_id"]
        if not (gate_change or team_change):
            continue
        if r["locked"]:
            raise HTTPException(status_code=422, detail=f"Locked rotation reassigned: {rid}")
        lead = max(request.gate_lead_minutes if gate_change else 0,
                   request.team_lead_minutes if team_change else 0)
        # The approval must precede *the proposed reservation start*. The
        # requisite lead time is made explicit and can be changed by the user.
        planned_start = r["start_min"] + a["shift"]
        latest_approval = planned_start - lead
        remaining = latest_approval - decision_clock
        requested_status = request.confirmations.get(rid, "pending")
        if requested_status not in ("pending", "confirmed", "unavailable"):
            raise HTTPException(status_code=422, detail=f"Invalid approval status for {rid}")
        approval_minute = request.confirmation_minutes.get(rid)
        if requested_status == "confirmed":
            # Confirmations made earlier remain valid after the clock advances.
            # They cannot be created retroactively after their deadline.
            if approval_minute is None:
                if request.decision_clock_minutes is not None:
                    raise HTTPException(status_code=422, detail=f"Missing confirmation timestamp for {rid}")
                approval_minute = request.clock_minutes  # legacy callers without replay clock
            if not request.clock_minutes <= approval_minute <= decision_clock:
                raise HTTPException(status_code=422, detail=f"Invalid confirmation time for {rid}")
            effective_status = ("confirmed" if approval_minute <= latest_approval else "too_late")
        else:
            effective_status = ("too_late" if remaining < 0 else requested_status)
        # Simple, transparent heuristic: urgency first, followed by the
        # operational consequence of changing two resources instead of one.
        changes = int(gate_change) + int(team_change)
        importance = ("urgent" if remaining <= 15 else
                      "soon" if remaining <= 60 else "later")
        items.append({
            "rotation_id": rid,
            "question": ("Approve gate and ground-team reassignment" if changes == 2
                         else "Approve gate reassignment" if gate_change
                         else "Approve ground-team reassignment"),
            "original_gate": r["gate_id"], "proposed_gate": a["gate"],
            "original_team": r["team_id"], "proposed_team": a["team"],
            "gate_change": gate_change, "team_change": team_change,
            "proposed_start_minute": planned_start,
            "lead_minutes": lead,
            "latest_decision_minute": latest_approval,
            "minutes_remaining": remaining,
            "importance": importance,
            "requested_status": requested_status,
            "confirmed_at_minute": approval_minute if requested_status == "confirmed" else None,
            "effective_status": effective_status,
            "relative_to_simulation_clock": True,
        })

    # Counterfactual impact: remove ONE proposed approval while keeping all
    # other proposed pairs permissible. This is independent of today's approval
    # status; it estimates the consequence of losing that decision. The solver
    # is bounded, so the estimate is not claimed to be a proven causal value.
    # Cache by full preferred schedule, scenario freshness, preparation times,
    # and disruptions: clock ticks and approval changes must not restart it.
    impact_key = (
        tuple(sorted(disruptions.items())), request.clock_minutes,
        re.DATABASE.stat().st_mtime_ns,
        tuple((rid, a["shift"], a["gate"], a["team"])
              for rid, a in sorted(schedule.items())),
        request.gate_lead_minutes, request.team_lead_minutes,
    )
    if items:
        with RECOVERY_LOCK:
            impact_cache = getattr(analyse_decision, "_impact_cache", {})
            sensitivity = impact_cache.get(impact_key)
            if sensitivity is None:
                all_options = {
                    i["rotation_id"]: {"gate": i["proposed_gate"], "team": i["proposed_team"]}
                    for i in items
                }
                sensitivity = {}
                for item in items:
                    rid = item["rotation_id"]
                    remaining_options = {k: v for k, v in all_options.items() if k != rid}
                    alternative, diag = re.optimise_approved_fallback(
                        prepared, baseline, remaining_options, seconds=3.0)
                    alternative_total = re.metrics(alternative, prepared)["total_final_shift_minutes"]
                    sensitivity[rid] = {
                        "impact_minutes": max(0, alternative_total - rec["total_final_shift_minutes"]),
                        "counterfactual_minutes": alternative_total,
                        "impact_solver_status": diag["status"],
                        "impact_proven": diag["status"] == "OPTIMAL",
                    }
                impact_cache[impact_key] = sensitivity
                if len(impact_cache) > 16:
                    impact_cache.pop(next(iter(impact_cache)))
                analyse_decision._impact_cache = impact_cache
            for item in items:
                item.update(sensitivity[item["rotation_id"]])
                # Urgency takes precedence, then impact and complexity.
                item["priority_band"] = (
                    "critical" if item["minutes_remaining"] <= 15 else
                    "near" if item["minutes_remaining"] <= 60 else "normal"
                )

    # Prioritise within urgency bands by observed counterfactual impact.
    # Never let a distant, high-impact approval displace a deadline within
    # 15 minutes. Earlier deadline breaks ties inside each impact tier.
    bands = {"critical": 0, "near": 1, "normal": 2}
    items.sort(key=lambda item: (
        bands.get(item.get("priority_band", "normal"), 2),
        -item.get("impact_minutes", 0),
        item["latest_decision_minute"],
        -int(item["gate_change"]) - int(item["team_change"]),
        item["rotation_id"],
    ))
    for rank, item in enumerate(items, 1):
        item["priority_rank"] = rank
    if set(request.confirmations) - {a["rotation_id"] for a in items}:
        raise HTTPException(status_code=422, detail="Confirmation references an unchanged rotation")

    failed = [a for a in items if a["effective_status"] in ("unavailable", "too_late")]
    awaiting = [a for a in items if a["effective_status"] == "pending"]
    ready = not failed and not awaiting
    if failed:
        recommendation = "fallback"
        reason = "A reassignment was declined or its preparation deadline passed."
    elif awaiting:
        recommendation = "await_confirmation"
        reason = "The proposed plan still requires confirmation before its deadlines."
    else:
        recommendation = "recovery"
        reason = "All required changes have been confirmed in this simulation."

    # Re-optimise the contingency at the *original recovery snapshot*.
    # Confirmations grant permission to use the proposed resource pair; they do
    # not force that assignment. Unconfirmed, expired and declined changes are
    # excluded. A bounded CP-SAT run cannot introduce new approval requirements.
    # This is a replay-planning comparison, not an attempt to change operations
    # that have already taken place as the simulated clock advances.
    approved_options = {
        item["rotation_id"]: {
            "gate": item["proposed_gate"], "team": item["proposed_team"]
        }
        for item in items if item["effective_status"] == "confirmed"
    }
    contingency = baseline
    contingency_diagnostic = {"status": "NOT_REQUIRED", "seconds": 0.0,
                              "approved_options": len(approved_options),
                              "optimised": False}
    if failed:
        # Only approval-state changes alter this snapshot search. The replay
        # clock can tick continuously without repeatedly starting CP-SAT.
        key = (tuple(sorted(disruptions.items())), request.clock_minutes,
               re.DATABASE.stat().st_mtime_ns,
               tuple((rid, a["gate"], a["team"])
                     for rid, a in sorted(approved_options.items())))
        with RECOVERY_LOCK:
            cached = _fallback_cache.get(key)
            if cached is None:
                contingency, contingency_diagnostic = re.optimise_approved_fallback(
                    prepared, baseline, approved_options, seconds=15.0)
                _fallback_cache[key] = (contingency, contingency_diagnostic)
                if len(_fallback_cache) > 32:
                    _fallback_cache.pop(next(iter(_fallback_cache)))
            else:
                contingency, contingency_diagnostic = cached
                re.validate_plan(contingency, prepared)
    elif awaiting:
        contingency_diagnostic["status"] = "AWAITING_APPROVALS"

    # Each selected contingency is independently validated against the same
    # minimum disruptions, locks and resource-overlap rules. Denying approval
    # to change a resource does not imply that the original is unavailable.
    def full_plan_view(plan):
        actions = []
        for row in prepared:
            rid = row["rotation_id"]
            choice = plan[rid]
            change_gate = choice["gate"] != row["gate_id"]
            change_team = choice["team"] != row["team_id"]
            actions.append({
                "rotation_id": rid,
                "aircraft_registration": row.get("registration", ""),
                "original_start_minute": row["start_min"],
                "proposed_start_minute": row["start_min"] + choice["shift"],
                "original_gate": row["gate_id"],
                "assigned_gate": choice["gate"],
                "original_team": row["team_id"],
                "assigned_team": choice["team"],
                "shift_minutes": choice["shift"],
                "gate_changed": change_gate,
                "team_changed": change_team,
                "locked_at_plan_start": bool(row["locked"]),
                "affected": bool(choice["shift"] or change_gate or change_team),
            })
        return actions

    if failed and contingency_diagnostic["optimised"]:
        reason = "An approval failed. OR-Tools found a new valid plan using confirmed changes only."
    elif failed:
        outcome = contingency_diagnostic.get("outcome")
        if outcome == "no_better_plan_proven":
            reason = ("An approval failed. The optimiser proved that no better schedule "
                      "exists under the currently approved gate/team options and model constraints; "
                      "the validated baseline is selected.")
        elif outcome == "no_improvement_found_within_limit":
            reason = ("An approval failed. No improvement was found within the search limit; "
                      "a better partial plan has not been ruled out. The validated baseline is selected.")
        else:
            reason = ("An approval failed. The bounded search returned no verified candidate; "
                      "the validated baseline is selected. This does not prove a better plan is impossible.")

    initial_start = min(row["start_min"] for row in prepared)
    selected_schedule = schedule if ready else contingency
    selected_actions = full_plan_view(selected_schedule)
    return {
        "scenario_id": re.SCENARIO,
        "simulation_clock_minutes": decision_clock,
        "plan_snapshot_clock_minutes": request.clock_minutes,
        "scenario_start_minute": initial_start,
        "information_queue": items,
        "priority_method": "urgency band, then bounded counterfactual impact, then deadline and resource complexity",
        "impact_note": "Impact compares the preferred recovery with a bounded search excluding this approval; non-optimal statuses do not prove the maximum possible impact.",
        "required_confirmation_count": len(items),
        "pending_count": len(awaiting),
        "failed_count": len(failed),
        "decision": recommendation,
        "reason": reason,
        "recovery_ready": ready,
        "preferred": {**rec, "validated": True},
        "fallback": {**re.metrics(contingency, prepared), "validated": True},
        "fallback_solver": contingency_diagnostic,
        "selected_plan": "recovery" if ready else "fallback",
        "selected_plan_metrics": rec if ready else re.metrics(contingency, prepared),
        "selected_schedule": selected_actions,
        "selected_affected_count": sum(action["affected"] for action in selected_actions),
        "selected_schedule_validated": True,
        "confirmation_requirements_met": ready,
        "saved_if_confirmed_minutes": base["total_final_shift_minutes"] - rec["total_final_shift_minutes"],
        "lead_assumptions": {"gate_minutes": request.gate_lead_minutes,
                             "team_minutes": request.team_lead_minutes},
        "assumptions": (
            "Approvals are simulated, not live availability data. Lead times are adjustable "
            "research assumptions. The fallback is the independently validated original-resource "
            "hold/postpone schedule or a verified approved-only contingency. Priority uses "
            "urgency bands and bounded counterfactual searches; impact is an estimate, not "
            "proven causal value. Reassignments are not applied to SQLite."
        ),
        "model_metric": "cumulative reservation-start shifts, not measured departure delay",
        "timeline_note": (
            "Approval-state changes can trigger a bounded CP-SAT contingency search at the "
            "original recovery snapshot. Replay time changes approval availability but "
            "does not reconstruct already-executed airport activity. This is not live dispatch."
        ),
    }


# Serve the compiled frontend and the API on one origin in hosted deployments.
# Local development remains unchanged: Vite still proxies /api to port 8000.
DIST_DIR = ROOT / "Frontend" / "dist"
if (DIST_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="frontend-assets")
for static_name in ("favicon.svg", "icons.svg"):
    if (DIST_DIR / static_name).is_file():
        app.add_route(
            "/" + static_name,
            lambda request, name=static_name: FileResponse(DIST_DIR / name),
            methods=["GET"],
        )
