import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, ArrowRight, CheckCircle2, ChevronDown, Clock3, GitCompareArrows, LoaderCircle, Plus, ShieldCheck, SlidersHorizontal, Trash2 } from 'lucide-react'
import type { DecisionSnapshot } from './DecisionIntelligenceView'

type Rotation = {
  rotation_id: string
  aircraft_registration: string
  reservation_start: string
  reservation_end: string
  gate_id: string
  ground_team_id: string
  status: 'completed' | 'in_progress' | 'upcoming'
  eligible: boolean
}
type Context = {
  scenario_id: string
  scenario_start: string
  simulation_datetime: string
  clock_minutes: number
  rotations: Rotation[]
  status_counts: { completed: number; in_progress: number; upcoming: number }
}
type Disruption = { rotation_id: string; delay_minutes: number }
type Metrics = { total_final_shift_minutes: number; gate_changes: number; team_changes: number }
type ScheduleEntry = { rotation_id: string; shift_minutes: number; gate: string; team: string }
type Result = {
  baseline: Metrics
  recovery: Metrics
  reduction_percent: number
  cascading_shift_reduction_minutes: number
  additional_shift_beyond_initial_minutes: number
  propagated_shift_minutes: number
  baseline_propagated_shift_minutes: number
  unavoidable_initial_shift_minutes: number
  operational_status_counts: Context['status_counts']
  full_schedule: ScheduleEntry[]
  validated: boolean
  optimality_proven: boolean
  elapsed_seconds: number
  simulated: boolean
  modelled_metric: string
}
const panel = 'border border-slate-800 bg-[#0d1928]'
const inputStyle = 'w-full border border-slate-700 bg-[#081421] px-3 py-2.5 text-sm text-slate-100 outline-none focus:border-cyan-400'
const fmt = (n: number) => Math.round(n).toLocaleString('en-GB')
const time = (date: string) => { const s = date.match(/(?:T|\s)(\d{2}:\d{2})/); return s?.[1] ?? date }
const messageFrom = async (r: Response) => {
  try { const body = await r.json(); return typeof body.detail === 'string' ? body.detail : `HTTP ${r.status}` }
  catch { return `HTTP ${r.status}` }
}

type RecoveryHandoff = {
  id: number
  disruptions: Disruption[]
  clock_minutes: number
}

type RecoveryEngineProps = {
  handoff?: RecoveryHandoff | null
  onBackToRipple?: () => void
  onPlanReady?: (snapshot: DecisionSnapshot) => void
  onOpenDecision?: () => void
}

export default function RecoveryEngineView({ handoff, onBackToRipple, onPlanReady, onOpenDecision }: RecoveryEngineProps) {
  const [clock, setClock] = useState(0)
  const [context, setContext] = useState<Context | null>(null)
  const [contextError, setContextError] = useState('')
  const [contextLoading, setContextLoading] = useState(false)
  const [disruptions, setDisruptions] = useState<Disruption[]>([
    { rotation_id: 'R001', delay_minutes: 15 },
    { rotation_id: 'R030', delay_minutes: 60 },
    { rotation_id: 'R075', delay_minutes: 30 },
  ])
  const [searchMode, setSearchMode] = useState<'quick' | 'standard' | 'deep'>('standard')
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<Result | null>(null)
  const [showAll, setShowAll] = useState(false)
  const [selectedPlan, setSelectedPlan] = useState<'optimised' | 'baseline'>('optimised')

  useEffect(() => {
    if (!handoff) return
    setClock(handoff.clock_minutes)
    setDisruptions(handoff.disruptions.map(item => ({ ...item })))
    setResult(null)
    setError('')
    setShowAll(false)
  }, [handoff])

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      setContextLoading(true)
      setContextError('')
      setResult(null)
      try {
        const r = await fetch(`/api/recovery/context?clock_minutes=${clock}`, { signal: controller.signal })
        if (!r.ok) throw new Error(await messageFrom(r))
        setContext(await r.json() as Context)
      } catch (e) {
        if (!controller.signal.aborted) { setContextError(e instanceof Error ? e.message : 'Could not load scenario'); setContext(null) }
      } finally { if (!controller.signal.aborted) setContextLoading(false) }
    }
    void load()
    return () => controller.abort()
  }, [clock])

  const byId = useMemo(() => new Map(context?.rotations.map(r => [r.rotation_id, r]) ?? []), [context])
  const invalidItems = disruptions.filter(d => !byId.get(d.rotation_id)?.eligible)
  const duplicateIds = new Set(disruptions.map(d => d.rotation_id)).size !== disruptions.length
  const canRun = Boolean(context && !contextLoading && !running && disruptions.length && !invalidItems.length && !duplicateIds && disruptions.every(d => d.delay_minutes >= 1 && d.delay_minutes <= 240))

  function update(index: number, patch: Partial<Disruption>) {
    setResult(null)
    setDisruptions(old => old.map((item, i) => i === index ? { ...item, ...patch } : item))
  }
  async function generate() {
    if (!canRun) return
    setRunning(true)
    setError('')
    setResult(null)
    try {
      const r = await fetch('/api/recovery/optimise', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ disruptions, clock_minutes: clock, search_mode: searchMode }),
      })
      if (!r.ok) throw new Error(await messageFrom(r))
      const data = await r.json() as Result
      if (!data.validated) throw new Error('Solver returned a plan without validation')
      setResult(data)
      if (context) onPlanReady?.({
        result: data,
        rotations: context.rotations,
        clock_minutes: clock,
        disruptions: disruptions.map(d => ({ ...d })),
        search_mode: searchMode,
      })
      setSelectedPlan('optimised')
    } catch (e) { setError(e instanceof Error ? e.message : 'Recovery request failed') }
    finally { setRunning(false) }
  }

  const rows = useMemo(() => {
    if (!result) return []
    const records = result.full_schedule.map(s => {
      const original = byId.get(s.rotation_id)
      return { ...s, original, gateChange: Boolean(original && s.gate !== original.gate_id), teamChange: Boolean(original && s.team !== original.ground_team_id) }
    })
    return records.filter(r => r.shift_minutes > 0 || r.gateChange || r.teamChange)
      .sort((a, b) => b.shift_minutes - a.shift_minutes || a.rotation_id.localeCompare(b.rotation_id))
  }, [result, byId])
  const displayedRows = showAll ? rows : rows.slice(0, 20)
  const chosen = result ? (selectedPlan === 'baseline' ? result.baseline : result.recovery) : null

  return (
    <div className="min-h-screen text-slate-100">
      <header className="border-b border-slate-800 bg-[#0a1320]/85 px-6 py-5">
        <div className="aeris-mono text-[11px] uppercase tracking-[0.22em] text-cyan-300">AERIS // RECOVERY OPERATIONS</div>
        <h1 className="mt-2 text-3xl font-bold tracking-tight">Recovery Engine</h1>
        <p className="mt-2 max-w-3xl text-sm text-slate-400">Simulate disruptions, respect operational locks and preview OR-Tools recovery recommendations. No live systems are changed.</p>
        {handoff && (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <span className="border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
              Imported {handoff.disruptions.length} initiating disruption{handoff.disruptions.length === 1 ? '' : 's'} from Ripple Detection
            </span>
            {onBackToRipple && (
              <button type="button" onClick={onBackToRipple} className="border border-slate-700 px-3 py-2 text-xs text-cyan-300 hover:bg-white/5">
                ← Back to Ripple Analysis
              </button>
            )}
          </div>
        )}
      </header>
      <div className="grid gap-5 p-6 2xl:grid-cols-[minmax(350px,420px)_minmax(0,1fr)]">
        <section className="space-y-5">
          <div className={`${panel} p-5`}>
            <div className="flex items-center gap-2 text-cyan-300"><Clock3 size={17} /><h2 className="text-sm font-semibold uppercase tracking-wider">Simulation clock</h2></div>
            <p className="mt-2 text-xs leading-5 text-slate-400">Minutes from the first reservation in the simulated schedule. Started operations are locked.</p>
            <label htmlFor="clock-input" className="mt-5 block text-xs text-slate-400">Simulation minute</label>
            <input id="clock-input" type="number" min={0} max={1440} step={15} value={clock}
              onChange={e => setClock(Math.max(0, Math.min(1440, Number(e.target.value) || 0)))} className={`mt-2 ${inputStyle}`} disabled={running} />
            <div className="mt-3 flex items-center justify-between text-xs"><span className="text-slate-500">Simulated time</span><span className="aeris-mono text-slate-200">{context ? context.simulation_datetime.replace('T', ' ') : '—'}</span></div>
            {context && <div className="mt-4 grid grid-cols-3 gap-2">
              {(['completed', 'in_progress', 'upcoming'] as const).map(s => <div key={s} className="border border-slate-800 bg-[#081421] p-2 text-center"><div className="text-xl font-semibold">{context.status_counts[s]}</div><div className="mt-1 text-[10px] uppercase tracking-wider text-slate-500">{s.replace('_', ' ')}</div></div>)}
            </div>}
            {contextLoading && <p className="mt-3 text-xs text-slate-500">Updating operation statuses...</p>}
            {contextError && <p role="alert" className="mt-3 text-xs text-red-300">{contextError}</p>}
          </div>
          <div className={`${panel} p-5`}>
            <div className="flex items-center justify-between"><div className="flex items-center gap-2 text-cyan-300"><SlidersHorizontal size={17} /><h2 className="text-sm font-semibold uppercase tracking-wider">Disruption builder</h2></div><span className="aeris-mono text-xs text-slate-500">{disruptions.length} / 20</span></div>
            <p className="mt-2 text-xs text-slate-400">Select upcoming rotations and their initial delay in minutes.</p>
            <div className="mt-4 space-y-3">
              {disruptions.map((d, i) => <div key={i} className="grid grid-cols-[minmax(0,1fr)_84px_32px] items-end gap-2">
                <div><label className="mb-1 block text-[11px] text-slate-500">Rotation</label><select aria-label={`Disrupted rotation ${i+1}`} value={d.rotation_id} onChange={e => update(i, { rotation_id: e.target.value })} disabled={running} className={inputStyle}>
                  {!byId.has(d.rotation_id) && <option value={d.rotation_id}>{d.rotation_id} · unavailable</option>}
                  {context?.rotations.map(r => <option key={r.rotation_id} value={r.rotation_id} disabled={!r.eligible}>{r.rotation_id} · {time(r.reservation_start)} {r.eligible ? '' : '· LOCKED'}</option>)}
                </select></div>
                <div><label className="mb-1 block text-[11px] text-slate-500">Delay (min)</label><input aria-label={`Delay minutes ${i+1}`} type="number" min={1} max={240} value={d.delay_minutes} onChange={e => update(i, { delay_minutes: Number(e.target.value) })} disabled={running} className={inputStyle}/></div>
                <button aria-label="Remove disruption" title="Remove disruption" disabled={disruptions.length === 1 || running} onClick={() => { setDisruptions(old => old.filter((_,j) => j !== i)); setResult(null) }} className="flex h-[41px] items-center justify-center border border-slate-700 text-slate-400 hover:border-red-500 hover:text-red-300 disabled:opacity-30"><Trash2 size={15}/></button>
              </div>)}
            </div>
            {invalidItems.length > 0 && context && <p role="alert" className="mt-3 text-xs text-amber-300">{invalidItems.map(d => d.rotation_id).join(', ')} is locked or unavailable at this clock. Choose an upcoming rotation.</p>}
            {duplicateIds && <p className="mt-2 text-xs text-amber-300">Each rotation may appear only once.</p>}
            <button onClick={() => { const next = context?.rotations.find(r => r.eligible && !disruptions.some(d => d.rotation_id === r.rotation_id)); if (next) { setDisruptions(old => [...old, { rotation_id: next.rotation_id, delay_minutes: 30 }]); setResult(null) } }} disabled={disruptions.length >= 20 || running || !context?.rotations.some(r => r.eligible && !disruptions.some(d => d.rotation_id === r.rotation_id))} className="mt-4 flex items-center gap-2 text-xs text-cyan-300 hover:text-cyan-200 disabled:opacity-40"><Plus size={15}/> Add disruption</button>
            <div className="mt-6"><label className="mb-2 block text-xs text-slate-400">Search intensity</label><select value={searchMode} onChange={e => setSearchMode(e.target.value as 'quick'|'standard'|'deep')} disabled={running} className={inputStyle}>
              <option value="quick">Quick preview · 3 rounds</option><option value="standard">Standard · 7 rounds</option><option value="deep">Deep research · 15 rounds</option>
            </select><p className="mt-2 text-xs leading-5 text-slate-500">More rounds may improve the result, but take longer. An optimal solution is not guaranteed.</p></div>
            <button onClick={() => void generate()} disabled={!canRun} className="mt-5 flex w-full items-center justify-center gap-2 bg-cyan-400 px-4 py-3 font-semibold text-[#06111b] hover:bg-cyan-300 disabled:cursor-not-allowed disabled:opacity-40">{running ? <><LoaderCircle size={17} className="animate-spin"/> Optimising schedule…</> : <><SlidersHorizontal size={17}/> Generate recovery plan</>}</button>
            {error && <div role="alert" className="mt-4 flex items-start gap-2 border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-200"><AlertTriangle size={18} className="shrink-0"/>{error}</div>}
          </div>
        </section>
        <section className="min-w-0 space-y-5">
          {!result ? <div className={`${panel} flex min-h-[300px] flex-col items-center justify-center p-8 text-center`}><GitCompareArrows size={32} className="text-cyan-300"/><h2 className="mt-5 text-lg font-semibold">Recovery preview</h2><p className="mt-2 max-w-md text-sm leading-6 text-slate-400">Choose a simulation time, enter disruption delays and run OR-Tools. Your original schedule remains unchanged.</p></div> : <>
            <div className={`${panel} p-5`}><div className="flex flex-wrap items-center justify-between gap-3"><div><div className="aeris-mono text-[11px] uppercase tracking-wider text-cyan-300">Recovery analysis</div><h2 className="mt-1 text-xl font-semibold">Plan comparison</h2></div><span className="inline-flex items-center gap-2 text-xs text-emerald-300"><ShieldCheck size={16}/> {result.validated ? 'Validated in model' : 'Not validated'}</span></div>
              <div className="mt-5 grid gap-3 sm:grid-cols-3"><Stat label="BASELINE SHIFT" value={`${fmt(result.baseline.total_final_shift_minutes)}m`}/><Stat label="OPTIMISED SHIFT" value={`${fmt(result.recovery.total_final_shift_minutes)}m`}/><Stat label="SHIFT SAVED" value={`${fmt(result.cascading_shift_reduction_minutes)}m`} good/></div>
              <div className="mt-4 grid gap-3 sm:grid-cols-3"><Stat label="REDUCTION" value={`${result.reduction_percent.toFixed(2)}%`} good/><Stat label="GATE CHANGES" value={fmt(result.recovery.gate_changes)}/><Stat label="TEAM CHANGES" value={fmt(result.recovery.team_changes)}/></div>
              <div className="mt-5 border-t border-slate-800 pt-4 text-xs leading-6 text-slate-400"><span className="text-slate-200">Initiating delay floor:</span> {fmt(result.unavoidable_initial_shift_minutes)} minutes · <span className="text-slate-200">Additional shift after recovery:</span> {fmt(result.additional_shift_beyond_initial_minutes)} minutes · <span className="text-slate-200">Elapsed:</span> {result.elapsed_seconds.toFixed(1)}s</div>
            </div>
            {onOpenDecision && <button type="button" onClick={onOpenDecision} className="flex w-full items-center justify-between border border-emerald-500/40 bg-emerald-500/10 px-5 py-4 text-left text-sm font-semibold text-emerald-200 hover:bg-emerald-500/20"><span>Open Decision Intelligence <span className="ml-2 text-xs font-normal text-emerald-300/70">Compare recovery trade-offs and review operational priorities</span></span><ArrowRight size={18}/></button>}
            <div className={`${panel} p-5`}><div className="flex flex-wrap items-center justify-between gap-3"><h2 className="font-semibold">Schedule option</h2><div className="flex border border-slate-700 bg-[#081421]"><button onClick={() => setSelectedPlan('baseline')} className={`px-3 py-2 text-xs ${selectedPlan === 'baseline' ? 'bg-slate-700 text-white' : 'text-slate-400'}`}>Baseline</button><button onClick={() => setSelectedPlan('optimised')} className={`px-3 py-2 text-xs ${selectedPlan === 'optimised' ? 'bg-cyan-500/20 text-cyan-300' : 'text-slate-400'}`}>OR-Tools recovery</button></div></div>
              <div className="mt-4 grid gap-3 sm:grid-cols-3"><Stat label="TOTAL SHIFT" value={`${fmt(chosen?.total_final_shift_minutes ?? 0)}m`}/><Stat label="GATE REASSIGNMENTS" value={fmt(chosen?.gate_changes ?? 0)}/><Stat label="TEAM REASSIGNMENTS" value={fmt(chosen?.team_changes ?? 0)}/></div>
              <p className="mt-3 text-xs leading-5 text-slate-500">{selectedPlan === 'baseline' ? 'Hold-and-postpone: original resource assignments, additional scheduling shifts.' : 'Recommended: best feasible CP-SAT candidate found during this search.'} This is a read-only preview.</p>
            </div>
            {selectedPlan === 'optimised' && <div className={`${panel} overflow-hidden`}><div className="flex items-center justify-between border-b border-slate-800 px-5 py-4"><h2 className="font-semibold">Proposed rotation actions <span className="text-xs font-normal text-slate-500">({rows.length})</span></h2><ChevronDown size={16} className="text-slate-500"/></div><div className="max-h-[480px] overflow-auto"><table className="w-full min-w-[640px] text-left text-xs"><thead className="sticky top-0 bg-[#0a1725] text-slate-500"><tr>{['Rotation','Operational status','Shift','Gate','Ground team'].map(h=><th key={h} className="px-4 py-3 font-medium uppercase tracking-wider">{h}</th>)}</tr></thead><tbody>{displayedRows.map(r => <tr key={r.rotation_id} className="border-t border-slate-800 text-slate-300"><td className="px-4 py-3 font-semibold text-white">{r.rotation_id}</td><td className="px-4 py-3 capitalize">{r.original?.status.replace('_', ' ') ?? '—'}</td><td className="px-4 py-3 text-amber-300">+{r.shift_minutes}m</td><td className="px-4 py-3">{r.original?.gate_id ?? '—'} {r.gateChange ? '→' : '='} <span className={r.gateChange ? 'text-cyan-300' : ''}>{r.gate}</span></td><td className="px-4 py-3">{r.original?.ground_team_id ?? '—'} {r.teamChange ? '→' : '='} <span className={r.teamChange ? 'text-cyan-300' : ''}>{r.team}</span></td></tr>)}</tbody></table></div>{rows.length > 20 && <button onClick={() => setShowAll(s => !s)} className="w-full border-t border-slate-800 px-4 py-3 text-xs text-cyan-300 hover:bg-slate-800/50">{showAll ? 'Show first 20' : `Show all ${rows.length} affected rotations`}</button>}</div>}
            <div className="flex gap-3 border border-cyan-500/20 bg-cyan-500/5 p-4 text-xs leading-6 text-slate-300"><CheckCircle2 size={18} className="mt-1 shrink-0 text-cyan-300"/><div>Completed and in-progress operations are locked. The model validates gate and team availability, but does not include crew legality, actual turnaround task dependencies or passenger connection effects. Cumulative reservation shifts are <strong>not</strong> measured flight departure delays. {result.optimality_proven ? 'Global optimality certified.' : 'The best returned plan is feasible, but global optimality is not proven.'}</div></div>
          </>}
        </section>
      </div>
    </div>
  )
}
function Stat({label,value,good=false}: {label:string;value:string;good?:boolean}) { return <div className="border border-slate-800 bg-[#081421] p-3"><div className="aeris-mono text-[10px] tracking-wider text-slate-500">{label}</div><div className={`mt-3 text-2xl font-semibold ${good ? 'text-emerald-300' : 'text-white'}`}>{value}</div></div> }
