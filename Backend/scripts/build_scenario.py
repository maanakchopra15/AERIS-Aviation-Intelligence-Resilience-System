"""AERIS reproducible 300-movement Heathrow simulation
Observed flight identities are OPDI; all resource times/assignments are simulated."""
from pathlib import Path
import random
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'Data' / 'EUROCONTROL (OPDI)' / 'aeris_heathrow_flights_aug_sep_2026.csv'
OUTPUT = ROOT / 'Data' / 'scenarios' / 'heathrow_300_flight_scenario.csv'
AIRPORT = 'EGLL'
ROTATIONS = 150
SEED = 605
SIMULATION_DATE = '2026-09-01'
GATES = [f'G{i:02}' for i in range(1, 17)]
TEAMS = [f'T{i:02}' for i in range(1, 13)]
WIDE_GATES = set(GATES[:5])


def is_widebody(code):
    code = str(code).strip().upper()
    return code.startswith(('A33', 'A34', 'A35', 'A38', 'B76', 'B77', 'B78'))


def load_pairs():
    if not SOURCE.exists():
        raise FileNotFoundError(f'Missing OPDI extract: {SOURCE}')
    df = pd.read_csv(SOURCE, low_memory=False)
    required = ['dof', 'flt_id', 'adep', 'ades', 'registration', 'typecode', 'first_seen', 'last_seen']
    missing = sorted(set(required) - set(df.columns))
    if missing:
        raise ValueError(f'Missing source columns: {missing}')
    for col in ['flt_id', 'adep', 'ades', 'registration', 'typecode']:
        df[col] = df[col].astype('string').str.strip().str.upper().replace('', pd.NA)
    for col in ['dof', 'first_seen', 'last_seen']:
        df[col] = pd.to_datetime(df[col], errors='coerce', utc=True)
    df['source_day'] = df['dof'].dt.date
    df = df.dropna(subset=['source_day', 'registration', 'flt_id', 'typecode'])
    inbound = df[(df['ades'] == AIRPORT) & (df['adep'].notna()) & (df['adep'] != AIRPORT)].dropna(subset=['last_seen'])
    outbound = df[(df['adep'] == AIRPORT) & (df['ades'].notna()) & (df['ades'] != AIRPORT)].dropna(subset=['first_seen'])
    pairs = inbound.merge(outbound, on=['source_day', 'registration'], suffixes=('_arrival', '_departure'))
    gap = (pairs['first_seen_departure'] - pairs['last_seen_arrival']).dt.total_seconds() / 60
    pairs = pairs[(gap >= 30) & (gap <= 18 * 60)].copy()
    if pairs.empty:
        raise ValueError('No plausible same-day aircraft rotations found')
    pairs['observed_gap_min'] = gap.loc[pairs.index]
    # Choose the best-supported single day, then one candidate pair per registration.
    day_counts = pairs.groupby('source_day')['registration'].nunique().sort_values(ascending=False)
    chosen_day = day_counts.index[0]
    day_pairs = pairs[pairs['source_day'] == chosen_day].sort_values(
        ['last_seen_arrival', 'first_seen_departure', 'registration']
    ).drop_duplicates('registration').head(ROTATIONS)
    if len(day_pairs) != ROTATIONS:
        raise ValueError(f'Only {len(day_pairs)} distinct aircraft pairs available on {chosen_day}')
    if (day_pairs['typecode_arrival'] != day_pairs['typecode_departure']).any():
        # Same registration should not change type; discard mismatches instead of inventing values.
        day_pairs = day_pairs[day_pairs['typecode_arrival'] == day_pairs['typecode_departure']]
        if len(day_pairs) != ROTATIONS:
            raise ValueError('Not enough same-type aircraft pairs after cleaning')
    return str(chosen_day), day_pairs.reset_index(drop=True)


def build_schedule(day, pairs):
    rng = random.Random(SEED)
    base = pd.Timestamp(f'{SIMULATION_DATE} 06:00:00')
    gate_free = {g: base for g in GATES}
    team_free = {t: base for t in TEAMS}
    rows = []
    for idx, pair in pairs.iterrows():
        num = idx + 1
        rotation = f'R{num:03d}'
        aircraft_type = str(pair['typecode_arrival'])
        wide = is_widebody(aircraft_type)
        eligible_gates = sorted(WIDE_GATES) if wide else GATES
        # Arrival and departure service intervals. Gate/team reservation covers
        # the ENTIRE rotation, including the gap between activity records.
        arrival_work = rng.randint(20, 30)
        turnaround = rng.randint(50, 75)  # arrival start -> departure start
        departure_work = rng.randint(20, 30)
        reservation_minutes = turnaround + departure_work
        desired = base + pd.Timedelta(minutes=idx * 6 + rng.randint(0, 8))
        possibilities = [
            (max(desired, gate_free[g], team_free[t]), g, t)
            for g in eligible_gates for t in TEAMS
        ]
        start, gate, team = min(possibilities, key=lambda item: (item[0], item[1], item[2]))
        arrival_end = start + pd.Timedelta(minutes=arrival_work)
        departure_start = start + pd.Timedelta(minutes=turnaround)
        departure_end = departure_start + pd.Timedelta(minutes=departure_work)
        gate_free[gate] = departure_end
        team_free[team] = departure_end
        common = {
            'rotation_id': rotation,
            'aircraft_registration': pair['registration'],
            'aircraft_type': aircraft_type,
            'gate_id': gate,
            'ground_team_id': team,
            'source_date': day,
            'schedule_source': 'simulated',
            'minimum_turnaround_min': 45,
        }
        rows.append({**common, 'flight_id': pair['flt_id_arrival'], 'movement_type': 'arrival',
                     'origin': pair['adep_arrival'], 'destination': AIRPORT,
                     'scheduled_start': start, 'scheduled_end': arrival_end,
                     'observed_reference': pair['last_seen_arrival']})
        rows.append({**common, 'flight_id': pair['flt_id_departure'], 'movement_type': 'departure',
                     'origin': AIRPORT, 'destination': pair['ades_departure'],
                     'scheduled_start': departure_start, 'scheduled_end': departure_end,
                     'observed_reference': pair['first_seen_departure']})
    result = pd.DataFrame(rows).sort_values(['scheduled_start', 'rotation_id']).reset_index(drop=True)
    return result


def main():
    day, pairs = load_pairs()
    result = build_schedule(day, pairs)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(OUTPUT, index=False)
    print('AERIS scenario generated')
    print(f'Observed OPDI source day: {day}')
    print(f'Flight movements: {len(result)}')
    print(f'Aircraft rotations: {result.rotation_id.nunique()}')
    print(f'Distinct aircraft: {result.aircraft_registration.nunique()}')
    print(f'Gates used: {result.gate_id.nunique()} / {len(GATES)}')
    print(f'Ground teams used: {result.ground_team_id.nunique()} / {len(TEAMS)}')
    print(f'Simulated window: {result.scheduled_start.min()} to {result.scheduled_end.max()}')
    print(f'Output: {OUTPUT}')


if __name__ == '__main__':
    main()
