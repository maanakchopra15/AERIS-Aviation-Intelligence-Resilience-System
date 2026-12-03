import { useEffect, useMemo, useState } from 'react'
import {
  Activity, AlertTriangle, ArrowRight, CheckCircle2, Clock3,
  Layers3, Plus, RotateCcw, Trash2, Zap,
} from 'lucide-react'

type Disruption = { key: number; rotation_id: string; delay_minutes: number }
type Rotation = { rotation_id: string }
type Conflict = {
  resource_type: string
  resource_id: string
  earlier_rotation: string
  later_rotation: string
  overlap_minutes: number
}
type AffectedRotation = {
  rotation_id: string
  initial_delay_minutes: number
  final_shift_minutes: number
  propagated_delay_minutes: number
  is_initiating_disruption: boolean
}
type PropagationEvent = {
  iteration: number
  resource_type: string
  resource_id: string
  caused_by: string
  affected_rotation: string
  additional_shift_minutes: number
  cumulative_shift_minutes: number
}
type RippleResult = {
  scenario_id: string
  simulation_type: string
  schedule_source: string
  disruptions: { rotation_id: string; delay_minutes: number }[]
  initial_disruption_count: number
  direct_conflict_count: number
  direct_conflicts: Conflict[]
  affected_rotation_count: number
  affected_rotations: AffectedRotation[]
  downstream_rotation_count: number
  total_downstream_delay_minutes: number
  total_final_shift_minutes: number
  propagation_event_count: number
  propagation_events: PropagationEvent[]
  remaining_conflict_count: number
  recovery_valid: boolean
  note?: string
}

const DEFAULT_DISRUPTIONS: Disruption[] = [
  { key: 1, rotation_id: 'R001', delay_minutes: 15 },
  { key: 2, rotation_id: 'R030', delay_minutes: 60 },
  { key: 3, rotation_id: 'R075', delay_minutes: 30 },
]

function formatMinutes(value: number): string {
  return `${Number(value ?? 0).toLocaleString()} min`
}

type RecoveryHandoff = { rotation_id: string; delay_minutes: number }[]

type RippleDetectionProps = {
  onContinueToRecovery?: (disruptions: RecoveryHandoff) => void
}

export default function RippleDetectionView({ onContinueToRecovery }: RippleDetectionProps) {
  const [rows, setRows] = useState<Disruption[]>(DEFAULT_DISRUPTIONS)
  const [nextKey, setNextKey] = useState(4)
  const [rotationOptions, setRotationOptions] = useState<string[]>([])
  const [loadingRotations, setLoadingRotations] = useState(true)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<RippleResult | null>(null)
  const [expandedChain, setExpandedChain] = useState<string | null>(null)
  const [requestCount, setRequestCount] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    async function loadRotations() {
      setLoadingRotations(true)
      try {
        const response = await fetch('/api/rotations?limit=300', {
          signal: controller.signal,
        })
        if (!response.ok) throw new Error(`Could not load rotations (HTTP ${response.status}).`)
        const data: unknown = await response.json()
        if (!Array.isArray(data)) throw new Error('Unexpected rotations response.')
        const ids = (data as Rotation[])
          .map(item => item.rotation_id)
          .filter((id): id is string => typeof id === 'string')
          .sort()
        setRotationOptions([...new Set(ids)])
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Could not load rotation list.')
        }
      } finally {
        if (!controller.signal.aborted) setLoadingRotations(false)
      }
    }
    loadRotations()
    return () => controller.abort()
  }, [])

  const canSubmit = useMemo(() => {
    const ids = rows.map(row => row.rotation_id)
    return rows.length > 0 && rows.length <= 20 &&
      ids.every(Boolean) && new Set(ids).size === ids.length &&
      rows.every(row => Number.isInteger(row.delay_minutes) &&
        row.delay_minutes >= 1 && row.delay_minutes <= 240)
  }, [rows])

  const chains = useMemo(() => {
    if (!result) return []
    const events = result.propagation_events ?? []
    return result.disruptions.map(seed => {
      const visited = new Set<string>([seed.rotation_id])
      const reached: PropagationEvent[] = []
      let changed = true
      while (changed) {
        changed = false
        for (const event of events) {
          if (visited.has(event.caused_by) && !visited.has(event.affected_rotation)) {
            visited.add(event.affected_rotation)
            reached.push(event)
            changed = true
          }
        }
      }
      return { seed, events: reached }
    })
  }, [result])

  function updateRow(key: number, changes: Partial<Disruption>) {
    setRows(current => current.map(row => row.key === key ? { ...row, ...changes } : row))
    setResult(null)
    setError('')
  }

  function addRow() {
    if (rows.length >= 20) return
    const used = new Set(rows.map(row => row.rotation_id))
    const nextRotation = rotationOptions.find(id => !used.has(id)) ?? ''
    setRows(current => [...current, {
      key: nextKey, rotation_id: nextRotation, delay_minutes: 30,
    }])
    setNextKey(current => current + 1)
    setResult(null)
    setError('')
  }

  function removeRow(key: number) {
    setRows(current => current.filter(row => row.key !== key))
    setResult(null)
    setError('')
  }

  function reset() {
    setRows(DEFAULT_DISRUPTIONS.map(row => ({ ...row })))
    setResult(null)
    setError('')
    setExpandedChain(null)
  }

  async function runSimulation() {
    if (!canSubmit || running) return
    setRunning(true)
    setError('')
    setResult(null)
    setExpandedChain(null)
    try {
      const response = await fetch('/api/ripple/multi', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          disruptions: rows.map(({ rotation_id, delay_minutes }) => ({
            rotation_id, delay_minutes,
          })),
        }),
      })
      const data: unknown = await response.json()
      if (!response.ok) {
        const detail = (data && typeof data === 'object' && 'detail' in data)
          ? JSON.stringify((data as { detail: unknown }).detail)
          : `HTTP ${response.status}`
        throw new Error(`Simulation failed: ${detail}`)
      }
      if (!data || typeof data !== 'object' ||
          !('affected_rotations' in data) || !('propagation_events' in data)) {
        throw new Error('The API returned an unexpected simulation response.')
      }
      setResult(data as RippleResult)
      setRequestCount(count => count + 1)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not run simulation.')
    } finally {
      setRunning(false)
    }
  }

  const metrics = result ? [
    { label: 'DIRECT CONFLICTS', value: result.direct_conflict_count, colour: 'text-amber-300' },
    { label: 'AFFECTED ROTATIONS', value: result.affected_rotation_count, colour: 'text-cyan-300' },
    { label: 'DOWNSTREAM DELAY', value: formatMinutes(result.total_downstream_delay_minutes), colour: 'text-rose-300' },
    { label: 'REMAINING CONFLICTS', value: result.remaining_conflict_count, colour: result.remaining_conflict_count === 0 ? 'text-emerald-300' : 'text-rose-300' },
  ] : []

  return (
    <div className="min-w-0 p-5 lg:p-8">
      <div className="mb-7 flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="aeris-mono text-[11px] tracking-[0.18em] text-cyan-300">
            AERIS // DISRUPTION ANALYSIS
          </p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">
            Multi-Disruption Analysis
          </h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-400">
            Introduce independent delays to multiple aircraft rotations and simulate their
            combined effects on the shared airport schedule.
          </p>
        </div>
        <div className="aeris-mono border border-slate-700 px-3 py-2 text-[11px] tracking-wider text-slate-400">
          BASELINE / HOLD + POSTPONE
        </div>
      </div>

      {result && (
        <div className="mb-6 flex flex-col gap-4 border border-emerald-500/50 bg-emerald-950/30 p-5 md:flex-row md:items-center md:justify-between">
          <div>
            <div className="flex items-center gap-2 font-semibold text-emerald-200">
              <CheckCircle2 size={19} /> Disruption simulation complete
            </div>
            <p className="mt-2 text-sm text-slate-300">
              {result.disruptions.length} initiating disruption{result.disruptions.length === 1 ? '' : 's'} analysed · {formatMinutes(result.total_final_shift_minutes)} cumulative reservation shifts.
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Transfer original disruption inputs, not the propagated delay values.
            </p>
          </div>
          <button
            type="button"
            onClick={() => onContinueToRecovery?.(result.disruptions.map(({ rotation_id, delay_minutes }) => ({ rotation_id, delay_minutes })))}
            disabled={!onContinueToRecovery}
            className="inline-flex shrink-0 cursor-pointer items-center justify-center gap-2 border border-emerald-400 bg-emerald-500/20 px-5 py-3.5 font-semibold text-emerald-100 hover:bg-emerald-500/30 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Continue to Recovery <ArrowRight size={18} />
          </button>
        </div>
      )}

      <div className="grid gap-5 2xl:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <section className="min-w-0 border border-slate-800 bg-[#0d1828]">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-5 py-4">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <Layers3 size={17} className="text-cyan-300" />
              Disruption Scenario Builder
            </div>
            <span className="aeris-mono text-[11px] text-slate-500">{rows.length} / 20 DISRUPTIONS</span>
          </div>
          <div className="p-5">
            <div className="aeris-mono mb-3 grid grid-cols-[minmax(0,1fr)_130px_34px] gap-3 text-[10px] tracking-wider text-slate-500">
              <span>AIRCRAFT ROTATION</span><span>INITIAL DELAY</span><span />
            </div>
            <div className="space-y-3">
              {rows.map((row, index) => (
                <div key={row.key} className="grid grid-cols-[minmax(0,1fr)_130px_34px] items-center gap-3">
                  <div className="relative min-w-0">
                    <span className="aeris-mono absolute left-3 top-3 text-[10px] text-slate-500">{String(index + 1).padStart(2, '0')}</span>
                    <select
                      aria-label={`Rotation ${index + 1}`}
                      value={row.rotation_id}
                      onChange={event => updateRow(row.key, { rotation_id: event.target.value })}
                      className="aeris-mono w-full border border-slate-700 bg-[#091421] py-2.5 pl-10 pr-2 text-xs text-slate-200 outline-none focus:border-cyan-400"
                    >
                      {row.rotation_id && !rotationOptions.includes(row.rotation_id) && (
                        <option value={row.rotation_id}>{row.rotation_id}</option>
                      )}
                      <option value="">Select rotation</option>
                      {rotationOptions.map(id => <option value={id} key={id}>{id}</option>)}
                    </select>
                  </div>
                  <div className="relative">
                    <input
                      aria-label={`Initial delay in minutes for rotation ${index + 1}`}
                      type="number"
                      min={1}
                      max={240}
                      step={1}
                      value={row.delay_minutes}
                      onChange={event => updateRow(row.key, { delay_minutes: Number(event.target.value) })}
                      className="aeris-mono w-full border border-slate-700 bg-[#091421] px-3 py-2.5 pr-11 text-xs text-slate-200 outline-none focus:border-cyan-400"
                    />
                    <span className="aeris-mono pointer-events-none absolute right-3 top-3 text-[11px] text-slate-500">min</span>
                  </div>
                  <button
                    type="button"
                    aria-label={`Remove disruption ${index + 1}`}
                    title="Remove disruption"
                    disabled={rows.length === 1}
                    onClick={() => removeRow(row.key)}
                    className="flex h-9 w-9 cursor-pointer items-center justify-center border border-slate-700 text-slate-500 hover:border-rose-400 hover:text-rose-300 disabled:cursor-not-allowed disabled:opacity-30"
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
              ))}
            </div>
            <div className="mt-5 flex flex-wrap gap-3">
              <button
                type="button"
                onClick={addRow}
                disabled={rows.length >= 20 || loadingRotations || rotationOptions.length === 0}
                className="flex cursor-pointer items-center gap-2 border border-slate-700 px-4 py-2.5 text-sm text-slate-200 hover:border-cyan-500 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Plus size={16} /> Add disruption
              </button>
              <button
                type="button"
                onClick={reset}
                className="flex cursor-pointer items-center gap-2 px-3 py-2.5 text-sm text-slate-400 hover:text-white"
              >
                <RotateCcw size={15} /> Reset
              </button>
            </div>
            <div className="mt-6 border-t border-slate-800 pt-5">
              <button
                type="button"
                onClick={runSimulation}
                disabled={!canSubmit || running || loadingRotations || rotationOptions.length === 0}
                className="flex w-full cursor-pointer items-center justify-center gap-2 border border-cyan-500/60 bg-cyan-400/15 px-5 py-3.5 font-semibold text-cyan-200 hover:bg-cyan-400/25 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Zap size={17} /> {running ? 'Simulating combined disruptions…' : 'Run Combined Simulation'}
              </button>
              <p className="mt-3 text-xs leading-5 text-slate-500">
                All specified delays are applied together. Distinct rotation IDs and whole-number
                delays of 1–240 minutes are required.
              </p>
            </div>
          </div>
        </section>

        <section className="min-w-0 border border-slate-800 bg-[#0d1828]">
          <div className="flex items-center gap-2 border-b border-slate-800 px-5 py-4 text-sm font-semibold text-white">
            <Activity size={17} className="text-cyan-300" />
            Simulation Status
          </div>
          {result ? (
            <div className="p-5">
              <div className="flex items-center gap-3">
                {result.recovery_valid && result.remaining_conflict_count === 0 ? (
                  <CheckCircle2 className="text-emerald-300" size={22} />
                ) : (
                  <AlertTriangle className="text-amber-300" size={22} />
                )}
                <div>
                  <div className="font-semibold text-white">
                    {result.recovery_valid ? 'Baseline recovery completed' : 'Recovery needs review'}
                  </div>
                  <div className="aeris-mono mt-1 text-[10px] text-slate-500">
                    {result.scenario_id} · RUN {String(requestCount).padStart(3, '0')}
                  </div>
                </div>
              </div>
              <div className="mt-5 grid grid-cols-2 gap-3">
                {metrics.map(metric => (
                  <div key={metric.label} className="border border-slate-800 bg-[#091421] p-4">
                    <p className="aeris-mono text-[10px] leading-4 tracking-wider text-slate-500">{metric.label}</p>
                    <p className={`mt-3 text-2xl font-semibold ${metric.colour}`}>{metric.value}</p>
                  </div>
                ))}
              </div>
              <div className="mt-5 flex items-center justify-between border-t border-slate-800 pt-4 text-sm">
                <span className="text-slate-400">Total final schedule shifts</span>
                <span className="aeris-mono font-semibold text-white">{formatMinutes(result.total_final_shift_minutes)}</span>
              </div>
              <p className="mt-4 text-xs leading-5 text-slate-500">{result.note}</p>

            </div>
          ) : (
            <div className="flex min-h-64 flex-col items-center justify-center p-8 text-center">
              <Clock3 size={27} className="mb-4 text-slate-600" />
              <h3 className="text-base font-semibold text-slate-300">Ready for simulation</h3>
              <p className="mt-2 max-w-xs text-sm leading-6 text-slate-500">
                Configure one or more delays, then run the combined analysis to inspect the resulting schedule impact.
              </p>
            </div>
          )}
        </section>
      </div>

      {error && (
        <div role="alert" className="mt-5 flex items-start gap-3 border border-rose-500/40 bg-rose-950/30 p-4 text-sm text-rose-200">
          <AlertTriangle size={17} className="mt-0.5 shrink-0" /> {error}
        </div>
      )}
      {!canSubmit && !error && (
        <p className="mt-4 text-sm text-amber-300">
          Check for duplicate rotation IDs and make sure every delay is between 1 and 240 minutes.
        </p>
      )}

      {result && (
        <div className="mt-5 grid gap-5 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
          <section className="min-w-0 border border-slate-800 bg-[#0d1828]">
            <div className="border-b border-slate-800 px-5 py-4">
              <p className="aeris-mono text-[11px] tracking-wider text-cyan-300">CASCADE TRACE</p>
              <h2 className="mt-1 text-lg font-semibold text-white">Propagation Chains</h2>
              <p className="mt-1 text-xs text-slate-500">Click a chain to inspect its linked postponement events.</p>
            </div>
            <div className="space-y-3 p-5">
              {chains.map(chain => (
                <div key={chain.seed.rotation_id} className="border border-slate-700 bg-[#091421]">
                  <button
                    type="button"
                    onClick={() => setExpandedChain(expandedChain === chain.seed.rotation_id ? null : chain.seed.rotation_id)}
                    className="flex w-full cursor-pointer items-center justify-between gap-3 p-4 text-left hover:bg-white/5"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <div className="aeris-mono shrink-0 border border-cyan-600 bg-cyan-500/10 px-2 py-1.5 text-xs text-cyan-300">{chain.seed.rotation_id}</div>
                      <ArrowRight size={16} className="shrink-0 text-slate-600" />
                      <div className="text-sm text-slate-200">{chain.events.length} linked events</div>
                    </div>
                    <span className="aeris-mono shrink-0 text-xs text-amber-300">+{chain.seed.delay_minutes}m</span>
                  </button>
                  {expandedChain === chain.seed.rotation_id && (
                    <div className="max-h-80 space-y-2 overflow-auto border-t border-slate-800 p-4">
                      {chain.events.length === 0 ? (
                        <p className="text-sm text-slate-500">No downstream events traced from this rotation.</p>
                      ) : chain.events.map((event, index) => (
                        <div key={`${event.caused_by}-${event.affected_rotation}-${index}`} className="grid grid-cols-[auto_1fr_auto] items-center gap-3 border-b border-slate-800 py-2 text-xs">
                          <span className="aeris-mono text-slate-300">{event.caused_by} → {event.affected_rotation}</span>
                          <span className="truncate text-slate-500">{event.resource_type.toUpperCase()} {event.resource_id}</span>
                          <span className="aeris-mono text-amber-300">+{event.additional_shift_minutes}m</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))}
              <p className="text-xs leading-5 text-slate-500">
                Chains are traced using event relationships. If chains merge, a shared downstream
                event may appear in more than one trace; the API total counts each rotation once.
              </p>
            </div>
          </section>

          <section className="min-w-0 border border-slate-800 bg-[#0d1828]">
            <div className="border-b border-slate-800 px-5 py-4">
              <p className="aeris-mono text-[11px] tracking-wider text-cyan-300">IMMEDIATE IMPACT</p>
              <h2 className="mt-1 text-lg font-semibold text-white">Direct Resource Conflicts</h2>
            </div>
            <div className="max-h-[480px] overflow-auto p-5">
              {(result.direct_conflicts ?? []).length === 0 ? (
                <p className="text-sm text-slate-500">No direct resource overlaps detected.</p>
              ) : (
                <div className="space-y-3">
                  {result.direct_conflicts.map((conflict, index) => (
                    <div key={`${conflict.resource_type}-${conflict.resource_id}-${index}`} className="border-l-2 border-amber-400 bg-[#091421] p-4">
                      <div className="flex items-center justify-between gap-3">
                        <span className="aeris-mono text-xs font-semibold text-amber-300">
                          {conflict.resource_type.toUpperCase()} / {conflict.resource_id}
                        </span>
                        <span className="aeris-mono text-xs text-slate-400">{formatMinutes(conflict.overlap_minutes)}</span>
                      </div>
                      <p className="aeris-mono mt-3 text-xs text-slate-300">
                        {conflict.earlier_rotation} → {conflict.later_rotation}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        </div>
      )}

      <div className="mt-5 flex items-start gap-2 border-t border-slate-800 pt-4 text-xs leading-5 text-slate-500">
        <AlertTriangle size={15} className="mt-0.5 shrink-0" />
        <p>Research prototype using simulated resource schedules. Current recovery uses a fixed-order hold-and-postpone rule, not OR-Tools optimisation or live airport data.</p>
      </div>
    </div>
  )
}
