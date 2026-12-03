import csv
import time
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from flightchain import (load_activities, build_flightchain, detect_conflicts,
                         simulate_delay, rotation_intervals, check_turnarounds)

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'Data' / 'scenarios' / 'ripple_test_results_300.csv'
TEST_ROTATIONS = ['R001', 'R010', 'R030', 'R060', 'R100']
TEST_DELAYS = [15, 30, 45, 60]
MAX_PASSES = 1000


def shift_rotation(activities, rotation_id, minutes):
    if minutes < 0:
        raise ValueError('Cannot shift rotation backwards')
    shifted = []
    for old in activities:
        a = old.copy()
        if a['rotation_id'] == rotation_id:
            a['start'] += timedelta(minutes=minutes)
            a['end'] += timedelta(minutes=minutes)
        shifted.append(a)
    return shifted


def conflicting_resources(a, b):
    return [f'{kind}:{a[kind]}' for kind in ('gate', 'team', 'aircraft')
            if a[kind] == b[kind]]


def resolve_with_hold_rule(activities, initial_rotation, delay_minutes):
    """Hold disrupted rotation fixed and place others in original start order.
    Any displaced rotation moves only forward and preserves its turnaround.
    This intentionally uses NO gate/team reassignment and is the baseline for OR-Tools.
    """
    baseline = rotation_intervals(activities)
    start_by_id = {r['rotation_id']: r['start'] for r in baseline}
    delayed = simulate_delay(activities, initial_rotation, delay_minutes)
    by_id = {r['rotation_id']: r for r in rotation_intervals(delayed)}
    if initial_rotation not in by_id:
        raise ValueError(f'Unknown rotation {initial_rotation}')
    # Prioritise the disrupted rotation; schedule every other one around it.
    ordered = [initial_rotation] + [r['rotation_id'] for r in baseline
                                     if r['rotation_id'] != initial_rotation]
    accepted = []
    shifts = defaultdict(int)
    shifts[initial_rotation] = delay_minutes
    events = []
    for rid in ordered:
        current = by_id[rid].copy()
        for _ in range(MAX_PASSES):
            blockers = []
            for fixed in accepted:
                common = conflicting_resources(current, fixed)
                if common and current['start'] < fixed['end'] and fixed['start'] < current['end']:
                    blockers.append((fixed, common))
            if not blockers:
                break
            # Shift far enough to clear ALL currently overlapping accepted reservations.
            latest_end = max(fixed['end'] for fixed, _ in blockers)
            shift = (latest_end - current['start']).total_seconds() / 60
            if shift <= 0:
                raise AssertionError('Non-positive shift would not resolve conflict')
            delta = timedelta(minutes=shift)
            events.append({'from_rotation': blockers[0][0]['rotation_id'],
                           'to_rotation': rid, 'shift_minutes': shift,
                           'resources': ','.join(sorted({x for _, common in blockers for x in common}))})
            current['start'] += delta
            current['end'] += delta
            shifts[rid] += shift
        else:
            raise RuntimeError(f'Rescheduling did not converge for {rid}')
        accepted.append(current)
    # Apply computed changes to the activity-level schedule.
    updated = delayed
    for rid, minutes in shifts.items():
        if rid != initial_rotation and minutes:
            updated = shift_rotation(updated, rid, minutes)
    return updated, events, dict(shifts)


def run_tests():
    activities = load_activities()
    graph = build_flightchain(activities)
    baseline = detect_conflicts(activities, graph)
    assert not baseline, f'Baseline contains {len(baseline)} resource conflicts'
    assert not check_turnarounds(activities), 'Invalid baseline turnarounds'
    print('AERIS - Ripple Detection')
    print(f'Testing {len(TEST_ROTATIONS)} rotations x {len(TEST_DELAYS)} delays')
    results = []
    for rid in TEST_ROTATIONS:
        for minutes in TEST_DELAYS:
            started = time.perf_counter()
            direct = detect_conflicts(simulate_delay(activities, rid, minutes), graph)
            updated, events, shifts = resolve_with_hold_rule(activities, rid, minutes)
            remaining = detect_conflicts(updated, graph)
            violations = check_turnarounds(updated)
            if remaining or violations:
                raise AssertionError(f'{rid}+{minutes}: remaining conflicts {remaining[:3]}, violations {violations[:3]}')
            downstream = sorted(k for k, v in shifts.items() if k != rid and v > 0)
            total = sum(v for k, v in shifts.items() if k != rid)
            elapsed = (time.perf_counter() - started) * 1000
            results.append({'initial_rotation': rid, 'initial_delay_min': minutes,
                            'direct_resource_conflicts': len(direct),
                            'propagation_events': len(events),
                            'downstream_rotations': ','.join(downstream),
                            'downstream_delay_min': round(total, 1),
                            'remaining_conflicts': len(remaining),
                            'runtime_ms': round(elapsed, 2)})
            print(f'{rid} +{minutes:>2} min | direct={len(direct):>2} | '
                  f'downstream={len(downstream):>2} | extra delay={total:>5.0f} min | '
                  f'remaining={len(remaining)} | {elapsed:.0f} ms')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    print(f'PASS: {len(results)} baseline scenarios; saved to {OUTPUT}')
    print('NOTE: all scenarios reuse the same source operating schedule; independent schedules are future evaluation work.')


if __name__ == '__main__':
    run_tests()
