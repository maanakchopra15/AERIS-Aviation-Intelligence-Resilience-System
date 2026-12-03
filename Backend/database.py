import csv
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / 'Data' / 'scenarios' / 'heathrow_300_flight_scenario.csv'
DB_PATH = ROOT / 'Data' / 'aeris.db'
SCENARIO_ID = 'heathrow_300_v1'
FORMAT = '%Y-%m-%d %H:%M:%S'

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS scenarios (
    scenario_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    airport TEXT NOT NULL DEFAULT 'EGLL',
    data_source TEXT NOT NULL,
    is_simulated INTEGER NOT NULL CHECK (is_simulated IN (0,1))
);
CREATE TABLE IF NOT EXISTS aircraft (
    registration TEXT PRIMARY KEY,
    aircraft_type TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gates (
    gate_id TEXT PRIMARY KEY,
    supports_widebody INTEGER NOT NULL CHECK(supports_widebody IN (0,1))
);
CREATE TABLE IF NOT EXISTS ground_teams (
    team_id TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS rotations (
    scenario_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    gate_id TEXT NOT NULL,
    team_id TEXT NOT NULL,
    reservation_start TEXT NOT NULL,
    reservation_end TEXT NOT NULL,
    minimum_turnaround_min INTEGER NOT NULL CHECK(minimum_turnaround_min >= 0),
    source_date TEXT NOT NULL,
    schedule_source TEXT NOT NULL CHECK(schedule_source='simulated'),
    PRIMARY KEY (scenario_id, rotation_id),
    FOREIGN KEY (scenario_id) REFERENCES scenarios(scenario_id) ON DELETE CASCADE,
    FOREIGN KEY (registration) REFERENCES aircraft(registration),
    FOREIGN KEY (gate_id) REFERENCES gates(gate_id),
    FOREIGN KEY (team_id) REFERENCES ground_teams(team_id),
    CHECK (reservation_start < reservation_end)
);
CREATE TABLE IF NOT EXISTS movements (
    scenario_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    movement_type TEXT NOT NULL CHECK(movement_type IN ('arrival','departure')),
    flight_id TEXT NOT NULL,
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    scheduled_start TEXT NOT NULL,
    scheduled_end TEXT NOT NULL,
    observed_reference TEXT,
    PRIMARY KEY (scenario_id, rotation_id, movement_type),
    FOREIGN KEY (scenario_id, rotation_id) REFERENCES rotations(scenario_id, rotation_id) ON DELETE CASCADE,
    CHECK(scheduled_start < scheduled_end)
);
CREATE TABLE IF NOT EXISTS resource_confirmations (
    confirmation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    scenario_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    resource_kind TEXT NOT NULL CHECK(resource_kind IN ('gate','team','aircraft')),
    status TEXT NOT NULL CHECK(status IN ('unknown','confirmed','unavailable')),
    requested_at TEXT,
    answered_at TEXT,
    FOREIGN KEY (scenario_id, rotation_id) REFERENCES rotations(scenario_id, rotation_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS disruption_events (
    disruption_id INTEGER PRIMARY KEY AUTOINCREMENT,
    scenario_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    delay_minutes INTEGER NOT NULL CHECK(delay_minutes >= 0),
    description TEXT,
    FOREIGN KEY (scenario_id, rotation_id) REFERENCES rotations(scenario_id, rotation_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_rotations_gate_time ON rotations(scenario_id,gate_id,reservation_start);
CREATE INDEX IF NOT EXISTS idx_rotations_team_time ON rotations(scenario_id,team_id,reservation_start);
CREATE INDEX IF NOT EXISTS idx_movements_time ON movements(scenario_id,scheduled_start);
"""


def widebody(code):
    # Simplified *simulation* compatibility assumption, not an actual Heathrow gate inventory.
    return code.upper().startswith(('A33','A34','A35','A38','B76','B77','B78'))


def read_and_validate():
    if not CSV_PATH.exists():
        raise FileNotFoundError(f'Missing scenario: {CSV_PATH}')
    with CSV_PATH.open(encoding='utf-8-sig', newline='') as file:
        reader = csv.DictReader(file)
        required = {'rotation_id','aircraft_registration','aircraft_type','gate_id',
                    'ground_team_id','source_date','schedule_source','minimum_turnaround_min',
                    'flight_id','movement_type','origin','destination',
                    'scheduled_start','scheduled_end','observed_reference'}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f'Missing CSV columns: {sorted(required-set(reader.fieldnames or []))}')
        rows = list(reader)
    if len(rows) != 300:
        raise ValueError(f'Expected 300 movements; got {len(rows)}')

    by_rotation = defaultdict(dict)
    aircraft_types = {}
    for row in rows:
        if any(not row[k].strip() for k in required - {'observed_reference'}):
            raise ValueError(f'Blank required value in {row}')
        if row['schedule_source'] != 'simulated':
            raise ValueError('Expected simulated scheduling data')
        movement = row['movement_type']
        if movement not in ('arrival','departure') or movement in by_rotation[row['rotation_id']]:
            raise ValueError(f'Duplicate/invalid movement for {row["rotation_id"]}')
        start = datetime.strptime(row['scheduled_start'], FORMAT)
        end = datetime.strptime(row['scheduled_end'], FORMAT)
        if start >= end:
            raise ValueError(f'Invalid movement interval: {row["rotation_id"]}')
        row['_start'], row['_end'] = start, end
        by_rotation[row['rotation_id']][movement] = row
        reg, code = row['aircraft_registration'], row['aircraft_type']
        if reg in aircraft_types and aircraft_types[reg] != code:
            raise ValueError(f'Conflicting typecodes for {reg}')
        aircraft_types[reg] = code
        if widebody(code) and row['gate_id'] not in {f'G{i:02}' for i in range(1,6)}:
            raise ValueError(f'Widebody {code} incompatible with {row["gate_id"]}')

    if len(by_rotation) != 150:
        raise ValueError(f'Expected 150 rotations, got {len(by_rotation)}')
    reservations = []
    for rid, movements in by_rotation.items():
        if set(movements) != {'arrival','departure'}:
            raise ValueError(f'Missing movement for {rid}')
        a, d = movements['arrival'], movements['departure']
        for field in ('aircraft_registration','aircraft_type','gate_id','ground_team_id',
                      'minimum_turnaround_min','source_date','schedule_source'):
            if a[field] != d[field]:
                raise ValueError(f'Inconsistent {field} for {rid}')
        minimum = int(a['minimum_turnaround_min'])
        if d['_start'] < a['_end'] or (d['_start']-a['_start']).total_seconds()/60 < minimum:
            raise ValueError(f'Turnaround violation for {rid}')
        reservations.append((rid,a,d))

    for key in ('gate_id','ground_team_id','aircraft_registration'):
        bookings = defaultdict(list)
        for rid,a,d in reservations:
            bookings[a[key]].append((a['_start'],d['_end'],rid))
        for resource, intervals in bookings.items():
            intervals.sort()
            for earlier, later in zip(intervals, intervals[1:]):
                if later[0] < earlier[1]:
                    raise ValueError(f'{key} conflict for {resource}: {earlier[2]} and {later[2]}')
    return rows, reservations, aircraft_types


def import_scenario():
    rows, reservations, types = read_and_validate()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as db:
        db.execute('PRAGMA foreign_keys = ON')
        db.executescript(SCHEMA)
        # An idempotent replacement of this scenario only; no other scenario is deleted.
        with db:
            db.execute('DELETE FROM scenarios WHERE scenario_id=?', (SCENARIO_ID,))
            db.execute('INSERT INTO scenarios VALUES (?,?,?,?,?)',
                       (SCENARIO_ID, 'Heathrow 300-movement test', 'EGLL',
                        'OPDI identities + simulated timings/resources', 1))
            for registration, code in types.items():
                db.execute('INSERT OR IGNORE INTO aircraft VALUES (?,?)', (registration,code))
                existing = db.execute('SELECT aircraft_type FROM aircraft WHERE registration=?',
                                      (registration,)).fetchone()[0]
                if existing != code:
                    raise ValueError(f'Aircraft type mismatch for {registration} in database')
            for _,a,_ in reservations:
                gate = a['gate_id']
                db.execute('INSERT OR IGNORE INTO gates VALUES (?,?)',
                           (gate, int(gate in {f'G{i:02}' for i in range(1,6)})))
                db.execute('INSERT OR IGNORE INTO ground_teams VALUES (?)', (a['ground_team_id'],))
            db.executemany('''INSERT INTO rotations VALUES (?,?,?,?,?,?,?,?,?,?)''', [
                (SCENARIO_ID,rid,a['aircraft_registration'],a['gate_id'],a['ground_team_id'],
                 a['scheduled_start'],d['scheduled_end'],int(a['minimum_turnaround_min']),
                 a['source_date'],a['schedule_source']) for rid,a,d in reservations
            ])
            db.executemany('''INSERT INTO movements VALUES (?,?,?,?,?,?,?,?,?)''', [
                (SCENARIO_ID,r['rotation_id'],r['movement_type'],r['flight_id'],r['origin'],
                 r['destination'],r['scheduled_start'],r['scheduled_end'],r['observed_reference'])
                for r in rows
            ])
        print('AERIS SQLite database created:', DB_PATH)
        for table in ('scenarios','aircraft','gates','ground_teams','rotations','movements'):
            count = db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
            print(f'{table:20} {count}')
        print('Foreign key violations:', len(db.execute('PRAGMA foreign_key_check').fetchall()))
        print('PASS: Validated 300-movement scenario imported')


if __name__ == '__main__':
    import_scenario()
