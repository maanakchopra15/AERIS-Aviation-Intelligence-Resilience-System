import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle, ArrowLeft, CheckCircle2, ChevronDown, ChevronUp,
  Clock3, Pause, Play, RotateCcw, ShieldCheck, SlidersHorizontal,
} from 'lucide-react'

export type DecisionSnapshot = {
  result: {
    baseline: { total_final_shift_minutes: number; gate_changes: number; team_changes: number }
    recovery: { total_final_shift_minutes: number; gate_changes: number; team_changes: number }
    reduction_percent: number
    cascading_shift_reduction_minutes: number
    full_schedule: { rotation_id: string; shift_minutes: number; gate: string; team: string }[]
    validated: boolean
    optimality_proven: boolean
    elapsed_seconds: number
    unavoidable_initial_shift_minutes: number
  }
  rotations: {
    rotation_id: string
    aircraft_registration: string
    reservation_start: string
    reservation_end: string
    gate_id: string
    ground_team_id: string
    status: 'completed' | 'in_progress' | 'upcoming'
  }[]
  clock_minutes: number
  disruptions: { rotation_id: string; delay_minutes: number }[]
  search_mode: string
}

type Approval = 'pending' | 'confirmed' | 'unavailable'
type InformationItem = {
  rotation_id: string
  original_gate: string
  proposed_gate: string
  original_team: string
  proposed_team: string
  gate_change: boolean
  team_change: boolean
  latest_decision_minute: number
  minutes_remaining: number
  effective_status: Approval | 'too_late'
  priority_band?: 'critical' | 'near' | 'normal'
  impact_minutes?: number
  impact_proven?: boolean
  impact_solver_status?: string
  priority_rank?: number
}
type PlanAction = {
  rotation_id: string
  aircraft_registration: string
  original_start_minute: number
  proposed_start_minute: number
  original_gate: string
  assigned_gate: string
  original_team: string
  assigned_team: string
  shift_minutes: number
  gate_changed: boolean
  team_changed: boolean
  locked_at_plan_start: boolean
  affected: boolean
}
type DecisionAnalysis = {
  information_queue: InformationItem[]
  decision: 'fallback' | 'await_confirmation' | 'recovery'
  reason: string
  pending_count: number
  failed_count: number
  selected_plan: 'fallback' | 'recovery'
  selected_plan_metrics: { total_final_shift_minutes: number; gate_changes: number; team_changes: number }
  selected_schedule: PlanAction[]
  selected_affected_count: number
  selected_schedule_validated: boolean
  saved_if_confirmed_minutes: number
  impact_note?: string
}
type Props = { snapshot: DecisionSnapshot | null; onOpenRecovery: () => void; onOpenRipple: () => void }
const panel = 'border border-slate-800 bg-[#0d1928]'
const display = (value: number) => Number(value).toLocaleString('en-GB', { maximumFractionDigits: 1 })

function displayClock(snapshot: DecisionSnapshot, minute: number) {
  const first = snapshot.rotations
    .map(r => new Date(r.reservation_start).getTime())
    .filter(Number.isFinite)
    .sort((a, b) => a - b)[0]
  if (first === undefined) return `+${minute}m`
  return new Date(first + minute * 60_000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
}

export default function DecisionIntelligenceView({ snapshot, onOpenRecovery, onOpenRipple }: Props) {
  const [clock, setClock] = useState(snapshot?.clock_minutes ?? 0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [gateLead, setGateLead] = useState(10)
  const [teamLead, setTeamLead] = useState(15)
  const [approvals, setApprovals] = useState<Record<string, Approval>>({})
  const [approvedAt, setApprovedAt] = useState<Record<string, number>>({})
  const [analysis, setAnalysis] = useState<DecisionAnalysis | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [showAll, setShowAll] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)

  const runKey = useMemo(() => snapshot ? JSON.stringify({
    clock: snapshot.clock_minutes,
    disruptions: snapshot.disruptions,
    schedule: snapshot.result.full_schedule,
  }) : '', [snapshot])

  useEffect(() => {
    setClock(snapshot?.clock_minutes ?? 0)
    setApprovals({})
    setApprovedAt({})
    setAnalysis(null)
    setPlaying(false)
    setShowAll(false)
  }, [runKey]) // A new recovery run starts a new simulated decision session.

  useEffect(() => {
    if (!playing || !snapshot) return
    // 1x = one simulated minute per real second; selectable faster replay.
    const timer = window.setInterval(() => {
      setClock(current => {
        const next = Math.min(1440, current + speed)
        return next
      })
    }, 1000)
    return () => window.clearInterval(timer)
  }, [playing, speed, snapshot])

  useEffect(() => {
    if (clock >= 1440 && playing) setPlaying(false)
  }, [clock, playing])

  useEffect(() => {
    if (!snapshot) return
    const controller = new AbortController()
    setLoading(true)
    async function analyse() {
      try {
        const response = await fetch('/api/decision/analyse', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: controller.signal,
          body: JSON.stringify({
            disruptions: snapshot!.disruptions,
            clock_minutes: snapshot!.clock_minutes,
            decision_clock_minutes: clock,
            full_schedule: snapshot!.result.full_schedule,
            gate_lead_minutes: gateLead,
            team_lead_minutes: teamLead,
            confirmations: approvals,
            confirmation_minutes: approvedAt,
          }),
        })
        const data: unknown = await response.json()
        if (!response.ok) {
          const detail = data && typeof data === 'object' && 'detail' in data
            ? (data as { detail: unknown }).detail : `HTTP ${response.status}`
          throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
        }
        if (!data || typeof data !== 'object' || !('selected_schedule' in data) ||
            !Array.isArray((data as DecisionAnalysis).selected_schedule)) {
          throw new Error('Unexpected decision response')
        }
        if (!controller.signal.aborted) {
          setAnalysis(data as DecisionAnalysis)
          setError('')
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Decision analysis failed')
          setAnalysis(null)
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    void analyse()
    return () => controller.abort()
  }, [snapshot, runKey, clock, gateLead, teamLead, approvals, approvedAt])

  function choose(id: string, choice: Approval, deadline: number) {
    if (choice === 'confirmed' && clock > deadline) return
    setApprovals(previous => ({ ...previous, [id]: choice }))
    setApprovedAt(previous => {
      const next = { ...previous }
      if (choice === 'confirmed') next[id] = clock
      else delete next[id]
      return next
    })
  }

  function jumpTo(value: number) {
    setPlaying(false)
    if (value < clock) {
      // Reset historical approvals rather than allowing approval from the future.
      setApprovals({})
      setApprovedAt({})
    }
    setClock(value)
  }

  if (!snapshot) return (
    <div className="p-6 text-slate-100 lg:p-8">
      <p className="aeris-mono text-xs text-cyan-300">AERIS // DECISION INTELLIGENCE</p>
      <h1 className="mt-2 text-3xl font-semibold">Decision Intelligence</h1>
      <div className={`${panel} mt-6 p-7`}>
        <p className="text-sm text-slate-300">Generate a recovery plan to view decisions, deadlines and the final schedule.</p>
        <button onClick={onOpenRecovery} className="mt-5 border border-cyan-400 px-4 py-2 text-sm text-cyan-200 hover:bg-cyan-500/10">Open Recovery Engine</button>
      </div>
    </div>
  )

  const actions = analysis?.selected_schedule ?? []
  const visible = showAll ? actions : actions.filter(a => a.affected)
  const queue = analysis?.information_queue ?? []
  const awaiting = queue.filter(q => q.effective_status === 'pending')
  const next = [...awaiting].sort((a, b) => a.latest_decision_minute - b.latest_decision_minute)[0]
  const selected = analysis?.selected_plan_metrics
  const ready = analysis?.selected_plan === 'recovery'

  return (
    <div className="min-w-0 p-5 text-slate-100 lg:p-8">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="aeris-mono text-[11px] tracking-[0.2em] text-cyan-300">AERIS // DECISION INTELLIGENCE</p>
          <h1 className="mt-2 text-3xl font-semibold">Operational Decisions</h1>
          <p className="mt-2 text-sm text-slate-400">Priority · Deadlines · Final recovery schedule</p>
        </div>
        <div className="flex gap-2">
          <button onClick={onOpenRipple} className="flex items-center gap-2 border border-slate-700 px-3 py-2 text-sm text-slate-300 hover:bg-white/5"><ArrowLeft size={15}/> Ripple</button>
          <button onClick={onOpenRecovery} className="border border-cyan-500/40 px-3 py-2 text-sm text-cyan-200 hover:bg-cyan-500/10">Recovery Engine</button>
        </div>
      </header>

      <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border border-slate-800 bg-[#0b1725] px-4 py-3 text-xs text-slate-300">
        <span className="aeris-mono text-cyan-300">SCENARIO</span>
        {snapshot.disruptions.map(d => <span key={d.rotation_id}>{d.rotation_id} +{d.delay_minutes}m</span>)}
        <span className="text-emerald-300">Recovery schedule validated</span>
        {loading && <span className="text-cyan-300">Updating decisions…</span>}
      </div>

      <section className={`${panel} mt-5 p-5`}>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs text-cyan-300"><Clock3 size={17}/> SIMULATION CLOCK</div>
            <div className="mt-2 flex items-baseline gap-3">
              <span className="aeris-mono text-3xl font-semibold text-white">{displayClock(snapshot, clock)}</span>
              <span className="aeris-mono text-xs text-slate-400">minute +{clock}</span>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => setPlaying(p => !p)} disabled={clock >= 1440}
              className="flex items-center gap-2 border border-cyan-500/70 bg-cyan-400/10 px-4 py-2 text-sm text-cyan-200 disabled:opacity-30">
              {playing ? <Pause size={16}/> : <Play size={16}/>} {playing ? 'Pause' : 'Play'}</button>
            <select aria-label="Replay speed" value={speed} onChange={e => setSpeed(Number(e.target.value))}
              className="border border-slate-700 bg-[#081421] px-3 py-2 text-sm text-slate-200">
              <option value={1}>1 min/sec</option><option value={5}>5 min/sec</option><option value={15}>15 min/sec</option>
            </select>
            <button type="button" onClick={() => jumpTo(snapshot.clock_minutes)}
              className="flex items-center gap-1 border border-slate-700 px-3 py-2 text-sm text-slate-300"><RotateCcw size={15}/> Reset</button>
          </div>
        </div>
        <input type="range" className="mt-5 w-full accent-cyan-400" aria-label="Simulation minute"
          min={snapshot.clock_minutes} max={1440} step={1} value={clock}
          onChange={e => jumpTo(Number(e.target.value))}/>
        <div className="mt-1 flex justify-between text-[11px] text-slate-500"><span>Plan created · +{snapshot.clock_minutes}m</span><span>+1440m</span></div>
        <p className="mt-3 text-xs text-slate-500">Replay advances simulated decision time, not actual aircraft operations. Existing schedules are not rerun or modified.</p>
      </section>

      {error && <div role="alert" className="mt-4 flex items-center gap-2 border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-300"><AlertTriangle size={17}/>{error}</div>}
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <Kpi label="CURRENT PLAN" value={selected ? `${display(selected.total_final_shift_minutes)} min` : '—'} />
        <Kpi label="POTENTIAL SAVINGS" value={`${display(analysis?.saved_if_confirmed_minutes ?? 0)} min`} accent />
        <Kpi label="NEXT DECISION" value={next ? `+${next.latest_decision_minute}m` : queue.length ? 'Resolved' : 'None'} />
      </div>

      <div className="mt-5 grid gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(300px,0.75fr)]">
        <section className={`${panel} p-5`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">1. Priority approvals</h2>
            <span className="text-xs text-slate-400">{queue.length - (analysis?.pending_count ?? 0) - (analysis?.failed_count ?? 0)} / {queue.length} approved</span>
          </div>
          <div className="mt-4 max-h-[440px] space-y-3 overflow-y-auto pr-1">
            {queue.map((item, index) => (
              <div key={item.rotation_id} className="border border-slate-700 bg-[#081421] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="aeris-mono text-sm text-white">{index + 1}. {item.rotation_id}</span>
                  <span className={`text-xs font-semibold ${item.effective_status === 'confirmed' ? 'text-emerald-300' : item.effective_status === 'too_late' || item.effective_status === 'unavailable' ? 'text-rose-300' : 'text-amber-300'}`}>
                    {item.effective_status === 'too_late' ? 'Deadline missed' : item.effective_status === 'unavailable' ? 'Not approved' : item.effective_status === 'confirmed' ? 'Confirmed' : 'Pending'}
                  </span>
                </div>
                <p className="mt-2 text-sm text-slate-300">
                  {item.gate_change && `Gate ${item.original_gate} → ${item.proposed_gate}`}
                  {item.gate_change && item.team_change && ' · '}
                  {item.team_change && `Team ${item.original_team} → ${item.proposed_team}`}
                </p>
                <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                  <span className={`border px-2 py-1 ${item.priority_band === 'critical' ? 'border-rose-500/40 text-rose-300' : item.priority_band === 'near' ? 'border-amber-500/40 text-amber-300' : 'border-slate-700 text-slate-400'}`}>
                    {item.priority_band === 'critical' ? 'Urgent' : item.priority_band === 'near' ? 'Due soon' : 'Scheduled'}
                  </span>
                  {typeof item.impact_minutes === 'number' && <span className="border border-cyan-500/30 px-2 py-1 text-cyan-300" title={`Alternative schedule with this approval excluded. Solver: ${item.impact_solver_status ?? 'unknown'}. ${item.impact_proven ? 'Proved optimal within the model.' : 'Bounded search estimate, not proved optimal.'}`}>
                    {display(item.impact_minutes)} min impact{item.impact_proven ? '' : ' (est.)'}
                  </span>}
                  <span className="border border-slate-700 px-2 py-1 text-slate-400">{Number(item.gate_change) + Number(item.team_change)} resource {Number(item.gate_change) + Number(item.team_change) === 1 ? 'change' : 'changes'}</span>
                </div>
                <p className="mt-2 text-xs text-slate-400">Confirm by <span className="text-cyan-300">{displayClock(snapshot, item.latest_decision_minute)} (+{item.latest_decision_minute}m)</span></p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {(['pending', 'confirmed', 'unavailable'] as Approval[]).map(option => (
                    <button key={option} type="button" disabled={option === 'confirmed' && clock > item.latest_decision_minute}
                      onClick={() => choose(item.rotation_id, option, item.latest_decision_minute)}
                      className={`border px-3 py-2 text-xs font-medium ${item.effective_status === option ? 'border-cyan-400 bg-cyan-400/10 text-cyan-200' : 'border-slate-700 text-slate-400 hover:bg-slate-700/30'} disabled:cursor-not-allowed disabled:opacity-30`}>
                      {option === 'unavailable' ? 'Not approved' : option === 'confirmed' ? 'Confirm' : 'Pending'}
                    </button>
                  ))}
                </div>
              </div>
            ))}
            {analysis && queue.length === 0 && <p className="text-sm text-emerald-300">No approvals needed for this schedule.</p>}
            {queue.length > 0 && <p className="text-[11px] text-slate-500">Ordered by deadline urgency, then modelled impact. Estimated impact uses bounded solver comparisons.</p>}
          </div>
        </section>

        <div className="space-y-5">
          <section className={`${panel} p-5`}>
            <h2 className="text-lg font-semibold">2. Decision deadline</h2>
            <div className="mt-4 border border-slate-700 bg-[#081421] p-4">
              <p className="aeris-mono text-xs text-slate-500">NEXT CONFIRMATION</p>
              <p className="mt-2 text-xl font-semibold">{next ? `${next.rotation_id} · ${displayClock(snapshot, next.latest_decision_minute)}` : 'No pending decisions'}</p>
              {next && <p className="mt-2 text-sm text-amber-300">{next.minutes_remaining} simulated minutes remaining</p>}
            </div>
            <button type="button" onClick={() => setSettingsOpen(v => !v)}
              className="mt-4 flex items-center gap-2 text-xs text-slate-400 hover:text-cyan-300"><SlidersHorizontal size={15}/> Preparation assumptions {settingsOpen ? <ChevronUp size={14}/> : <ChevronDown size={14}/>}</button>
            {settingsOpen && <div className="mt-3 grid grid-cols-2 gap-3">
              <label className="text-xs text-slate-300">Gate prep (min)<input type="number" min={0} max={120} value={gateLead}
                onChange={e => setGateLead(Math.min(120, Math.max(0, Number(e.target.value))))}
                className="mt-2 w-full border border-slate-700 bg-[#081421] p-2 text-sm"/></label>
              <label className="text-xs text-slate-300">Team prep (min)<input type="number" min={0} max={120} value={teamLead}
                onChange={e => setTeamLead(Math.min(120, Math.max(0, Number(e.target.value))))}
                className="mt-2 w-full border border-slate-700 bg-[#081421] p-2 text-sm"/></label>
            </div>}
          </section>
          <section className={`${panel} p-5`}>
            <h2 className="text-lg font-semibold">3. Recommended plan</h2>
            <div className={`mt-4 border p-4 ${ready ? 'border-emerald-500/40 bg-emerald-500/5' : 'border-amber-500/40 bg-amber-500/5'}`}>
              <div className="flex items-center gap-2 text-sm font-semibold">{ready ? <CheckCircle2 size={18} className="text-emerald-300"/> : <ShieldCheck size={18} className="text-amber-300"/>}
                {ready ? 'Optimised recovery ready' : analysis?.failed_count ? 'Verified fallback selected' : 'Fallback active · approvals pending'}</div>
              <p className="mt-3 text-2xl font-semibold">{selected ? `${display(selected.total_final_shift_minutes)} min` : '—'}</p>
              <p className="mt-1 text-xs text-slate-400">Cumulative modelled schedule shifts</p>
              <p className="mt-3 text-xs text-slate-300">{analysis?.reason ?? 'Checking plan…'}</p>
              <p className="mt-3 text-xs text-emerald-300">{analysis?.selected_schedule_validated ? 'Full schedule validated against model constraints' : 'Checking schedule constraints'}</p>
            </div>
          </section>
        </div>
      </div>

      <section className={`${panel} mt-5 min-w-0 p-5`}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">Final recovery schedule</h2>
            <p className="mt-1 text-xs text-slate-400">{analysis ? `${analysis.selected_affected_count} affected rotations · ${actions.length} total` : 'Loading schedule…'}</p>
          </div>
          <button type="button" onClick={() => setShowAll(value => !value)}
            className="border border-slate-700 px-3 py-2 text-xs text-cyan-200 hover:border-cyan-500/60">{showAll ? 'Show affected only' : 'Show all rotations'}</button>
        </div>
        <div className="mt-4 max-h-[470px] overflow-auto border border-slate-800">
          <table className="w-full min-w-[780px] text-left text-sm">
            <thead className="sticky top-0 bg-[#0b1725] text-xs uppercase tracking-wider text-slate-400">
              <tr>{['Rotation', 'Planned start', 'Shift', 'Gate', 'Ground team', 'Operation'].map(t => <th key={t} className="border-b border-slate-700 px-4 py-3 font-medium">{t}</th>)}</tr>
            </thead>
            <tbody>
              {visible.map(a => (
                <tr key={a.rotation_id} className="border-b border-slate-800/70 hover:bg-white/5">
                  <td className="aeris-mono px-4 py-3 font-semibold text-white">{a.rotation_id}</td>
                  <td className="aeris-mono px-4 py-3 text-slate-300">{displayClock(snapshot, a.proposed_start_minute)}</td>
                  <td className={`aeris-mono px-4 py-3 ${a.shift_minutes ? 'text-amber-300' : 'text-slate-400'}`}>+{a.shift_minutes}m</td>
                  <td className={`aeris-mono px-4 py-3 ${a.gate_changed ? 'text-cyan-300' : 'text-slate-300'}`}>{a.gate_changed ? `${a.original_gate} → ${a.assigned_gate}` : a.assigned_gate}</td>
                  <td className={`aeris-mono px-4 py-3 ${a.team_changed ? 'text-cyan-300' : 'text-slate-300'}`}>{a.team_changed ? `${a.original_team} → ${a.assigned_team}` : a.assigned_team}</td>
                  <td className="px-4 py-3 text-xs text-slate-400">{a.locked_at_plan_start ? 'Locked at snapshot' : a.gate_changed || a.team_changed ? 'Reassigned' : a.shift_minutes ? 'Rescheduled' : 'Unchanged'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {analysis && visible.length === 0 && <p className="p-5 text-sm text-slate-400">No changes are required in the selected plan.</p>}
        </div>
        <p className="mt-3 text-[11px] text-slate-500">Schedule is a validated planning snapshot. The clock changes approval availability, not aircraft positions or the existing optimisation. No database changes are made.</p>
      </section>
    </div>
  )
}

function Kpi({ label, value, accent = false }: { label: string; value: string; accent?: boolean }) {
  return <div className="border border-slate-800 bg-[#0d1928] p-4"><p className="aeris-mono text-[10px] tracking-wider text-slate-500">{label}</p><p className={`mt-3 text-2xl font-semibold ${accent ? 'text-emerald-300' : 'text-white'}`}>{value}</p></div>
}
