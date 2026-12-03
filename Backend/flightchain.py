import csv
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
import networkx as nx

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Data' / 'scenarios' / 'heathrow_300_flight_scenario.csv'
DATE_FORMAT = '%Y-%m-%d %H:%M:%S'
DEFAULT_MIN_TURNAROUND = 45


def load_activities(path=SOURCE):
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f'Scenario not found: {path}. Run build_scenario.py first.')
    with path.open(newline='', encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    required = {'rotation_id', 'flight_id', 'movement_type', 'aircraft_registration',
                'aircraft_type', 'gate_id', 'ground_team_id', 'scheduled_start', 'scheduled_end'}
    if not rows or not required.issubset(rows[0]):
        raise ValueError(f'Empty scenario or missing columns: {required - (set(rows[0]) if rows else set())}')
    for i, row in enumerate(rows, 1):
        row['activity_id'] = f'A{i:04d}'
        row['start'] = datetime.strptime(row['scheduled_start'], DATE_FORMAT)
        row['end'] = datetime.strptime(row['scheduled_end'], DATE_FORMAT)
        if row['end'] <= row['start']:
            raise ValueError(f'Invalid activity interval at {row["activity_id"]}')
    return rows


def group_rotations(activities):
    rotations = defaultdict(dict)
    for a in activities:
        rid, movement = a['rotation_id'], a['movement_type']
        if movement in rotations[rid]:
            raise ValueError(f'Duplicate {movement} movement for {rid}')
        rotations[rid][movement] = a
    for rid, m in rotations.items():
        if set(m) != {'arrival', 'departure'}:
            raise ValueError(f'Incomplete rotation {rid}: {list(m)}')
        arrival, dep = m['arrival'], m['departure']
        if arrival['end'] > dep['start']:
            raise ValueError(f'Overlapping arrival/departure activities for {rid}')
        if arrival['aircraft_registration'] != dep['aircraft_registration']:
            raise ValueError(f'Aircraft changed within {rid}')
        if arrival['gate_id'] != dep['gate_id'] or arrival['ground_team_id'] != dep['ground_team_id']:
            raise ValueError(f'Resource changed within {rid}; current model assumes one per rotation')
    return rotations


def rotation_intervals(activities):
    """Full [arrival.start, departure.end) resource reservations for each rotation."""
    rotations = group_rotations(activities)
    result = []
    for rid, r in rotations.items():
        a, d = r['arrival'], r['departure']
        result.append({'rotation_id': rid, 'start': a['start'], 'end': d['end'],
                       'gate': a['gate_id'], 'team': a['ground_team_id'],
                       'aircraft': a['aircraft_registration'],
                       'typecode': a['aircraft_type'],
                       'turnaround_minutes': (d['start'] - a['start']).total_seconds() / 60,
                       'required_turnaround': int(a.get('minimum_turnaround_min') or DEFAULT_MIN_TURNAROUND)})
    return sorted(result, key=lambda r: (r['start'], r['rotation_id']))


def is_widebody(code):
    return str(code).upper().startswith(('A33', 'A34', 'A35', 'A38', 'B76', 'B77', 'B78'))


def build_flightchain(activities):
    graph = nx.Graph()
    for a in activities:
        node = a['activity_id']
        graph.add_node(node, kind='activity', flight=a['flight_id'],
                       rotation=a['rotation_id'], movement=a['movement_type'])
        for kind, field in [('aircraft', 'aircraft_registration'),
                            ('gate', 'gate_id'), ('team', 'ground_team_id')]:
            res = f'{kind}:{a[field]}'
            graph.add_node(res, kind=kind, label=a[field])
            graph.add_edge(node, res, relation='assigned_to')
    # Add explicitly directed predecessor relationships separately from shared resources.
    # Existing graph remains undirected for fast resource-neighbour queries.
    return graph


def check_turnarounds(activities):
    return [f'{r["rotation_id"]}: {r["turnaround_minutes"]:.0f} min < {r["required_turnaround"]}'
            for r in rotation_intervals(activities)
            if r['turnaround_minutes'] < r['required_turnaround']]


def detect_conflicts(activities, graph=None):
    """Detect overlapping full-rotation reservations; graph arg retained for compatibility."""
    bookings = defaultdict(list)
    for r in rotation_intervals(activities):
        for kind in ('gate', 'team', 'aircraft'):
            bookings[f'{kind}:{r[kind]}'].append(r)
    conflicts = []
    for resource, reservations in bookings.items():
        reservations.sort(key=lambda r: r['start'])
        for i, first in enumerate(reservations):
            for other in reservations[i + 1:]:
                if other['start'] >= first['end']:
                    break
                overlap = (min(first['end'], other['end']) - max(first['start'], other['start'])).total_seconds() / 60
                if overlap > 0:
                    conflicts.append({'resource': resource, 'rotation_1': first['rotation_id'],
                                      'rotation_2': other['rotation_id'], 'overlap_minutes': int(overlap)})
    return sorted(conflicts, key=lambda c: (c['resource'], c['rotation_1'], c['rotation_2']))


def simulate_delay(activities, rotation_id, delay_minutes):
    if delay_minutes < 0:
        raise ValueError('Negative delays are not supported')
    if rotation_id not in {a['rotation_id'] for a in activities}:
        raise ValueError(f'Unknown rotation: {rotation_id}')
    shifted = []
    for old in activities:
        a = old.copy()
        if a['rotation_id'] == rotation_id:
            a['start'] += timedelta(minutes=delay_minutes)
            a['end'] += timedelta(minutes=delay_minutes)
        shifted.append(a)
    return shifted


def trace_dependencies(graph, activities, rotation_id):
    mine = [a['activity_id'] for a in activities if a['rotation_id'] == rotation_id]
    resources = {res for aid in mine for res in graph.neighbors(aid)}
    connected = {graph.nodes[aid]['rotation'] for res in resources for aid in graph.neighbors(res)} - {rotation_id}
    return sorted(resources), sorted(connected)


def main():
    activities = load_activities()
    graph = build_flightchain(activities)
    print('AERIS - Temporal FlightChain')
    print(f'Movements: {len(activities)}, rotations: {len(group_rotations(activities))}')
    print(f'Graph: {graph.number_of_nodes()} nodes, {graph.number_of_edges()} edges')
    conflicts = detect_conflicts(activities, graph)
    violations = check_turnarounds(activities)
    print(f'Baseline conflicts: {len(conflicts)}; turnaround violations: {len(violations)}')
    if conflicts or violations:
        print('Sample issues:', (conflicts + violations)[:5])
        raise AssertionError('Invalid baseline')
    res, related = trace_dependencies(graph, activities, 'R001')
    print(f'R001 resources: {res}; related rotations: {related[:15]}')
    delayed = simulate_delay(activities, 'R001', 45)
    new_conflicts = detect_conflicts(delayed, graph)
    print(f'R001 +45 min: {len(new_conflicts)} resource conflicts')
    for c in new_conflicts[:10]:
        print(f'  {c["resource"]}: {c["rotation_1"]} vs {c["rotation_2"]}, {c["overlap_minutes"]} min')
    print('PASS: 300-movement baseline valid')


if __name__ == '__main__':
    main()
