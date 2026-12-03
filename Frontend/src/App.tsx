import { useEffect, useMemo, useState } from 'react'
import {
  Activity, AlertTriangle, ArrowDownRight, ArrowUpRight, Clock3,
  Database, GitBranch, LayoutDashboard, Plane, RefreshCw,
  Search, Server, ShieldAlert, SlidersHorizontal, Users,
} from 'lucide-react'
import FlightChainView from './FlightChainView'
import RippleDetectionView from './RippleDetectionView'
import RecoveryEngineView from './RecoveryEngineView'
import DecisionIntelligenceView, { type DecisionSnapshot } from './DecisionIntelligenceView'

type Flight = {
  scenario_id: string
  rotation_id: string
  flight_id: string
  movement_type: string
  origin: string
  destination: string
  scheduled_start: string
  scheduled_end: string
  aircraft_registration: string
  aircraft_type: string
  gate_id: string
  ground_team_id: string
  schedule_source: string
}
type Filter = 'all' | 'arrival' | 'departure'
type View = 'overview' | 'flightchain' | 'ripple' | 'recovery' | 'decision'
type DisruptionInput = { rotation_id: string; delay_minutes: number }
type RecoveryHandoff = { id: number; disruptions: DisruptionInput[]; clock_minutes: number }

const menu = [
  { name: 'Mission Overview', icon: LayoutDashboard, view: 'overview' },
  { name: 'FlightChain', icon: GitBranch, view: 'flightchain' },
  { name: 'Ripple Detection', icon: ShieldAlert, view: 'ripple' },
  { name: 'Recovery Engine', icon: SlidersHorizontal, view: 'recovery' },
  { name: 'Decision Intelligence', icon: Activity, view: 'decision' },
] as const

function formatTime(value: string) {
  if (!value) return '—'
  const match = value.match(/(?:T|\s)(\d{2}:\d{2})/)
  return match ? match[1] : value
}

function uniqueCount(values: string[]) {
  return new Set(values.filter(Boolean)).size
}

export default function App() {
  const [activeView, setActiveView] = useState<View>('overview')
  const [recoveryHandoff, setRecoveryHandoff] = useState<RecoveryHandoff | null>(null)
  const [decisionSnapshot, setDecisionSnapshot] = useState<DecisionSnapshot | null>(null)

  function continueToRecovery(disruptions: DisruptionInput[]) {
    setRecoveryHandoff({
      id: Date.now(),
      disruptions: disruptions.map(item => ({ ...item })),
      clock_minutes: 0,
    })
    setActiveView('recovery')
  }
  const [flights, setFlights] = useState<Flight[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    async function loadFlights() {
      setLoading(true)
      setError('')
      try {
        const response = await fetch('/api/flights?limit=300', {
          signal: controller.signal,
        })
        if (!response.ok) throw new Error(`API returned HTTP ${response.status}`)
        const result: unknown = await response.json()
        if (!Array.isArray(result)) throw new Error('Unexpected API response format')
        setFlights(result as Flight[])
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Unable to load flights')
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    loadFlights()
    return () => controller.abort()
  }, [refreshKey])

  const statistics = useMemo(() => ({
    movements: flights.length,
    rotations: uniqueCount(flights.map(f => f.rotation_id)),
    gates: uniqueCount(flights.map(f => f.gate_id)),
    teams: uniqueCount(flights.map(f => f.ground_team_id)),
    arrivals: flights.filter(f => f.movement_type === 'arrival').length,
    departures: flights.filter(f => f.movement_type === 'departure').length,
  }), [flights])

  const filteredFlights = useMemo(() => {
    const query = search.toLowerCase().trim()
    return flights.filter(f => {
      const matchesType = filter === 'all' || f.movement_type === filter
      const matchesSearch = [
        f.flight_id, f.rotation_id, f.origin, f.destination,
        f.gate_id, f.ground_team_id, f.aircraft_registration, f.aircraft_type,
      ].some(value => String(value ?? '').toLowerCase().includes(query))
      return matchesType && matchesSearch
    })
  }, [flights, search, filter])

  const resourceUsage = useMemo(() => {
    function top(field: 'gate_id' | 'ground_team_id') {
      const counts = new Map<string, number>()
      flights.forEach(f => counts.set(f[field], (counts.get(f[field]) ?? 0) + 1))
      return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5)
    }
    return { gates: top('gate_id'), teams: top('ground_team_id') }
  }, [flights])

  const scenarioName = flights[0]?.scenario_id ?? 'heathrow_300_v1'
  const kpis = [
    { label: 'MOVEMENTS', value: statistics.movements, icon: Plane, tone: 'text-cyan-300' },
    { label: 'ROTATIONS', value: statistics.rotations, icon: RefreshCw, tone: 'text-emerald-300' },
    { label: 'GATES', value: statistics.gates, icon: Database, tone: 'text-violet-300' },
    { label: 'GROUND TEAMS', value: statistics.teams, icon: Users, tone: 'text-amber-300' },
  ]

  return (
    <div className="min-h-screen bg-[#08111b] text-slate-100">
      <div className="grid min-h-screen grid-cols-1 xl:grid-cols-[240px_minmax(0,1fr)]">
        {/* Left navigation */}
        <aside className="panel-deep border-r border-slate-800">
          <div className="border-b border-slate-800 px-6 py-6">
            <div className="flex items-center gap-3">
              <div className="flex h-11 w-11 items-center justify-center border border-cyan-500/40 bg-cyan-500/10 text-cyan-300">
                <Plane size={22} />
              </div>
              <div>
                <div className="text-2xl font-bold tracking-[0.18em]">AERIS</div>
                <div className="aeris-mono text-[11px] uppercase tracking-[0.18em] text-slate-500">Mission Control</div>
              </div>
            </div>
          </div>
          <div className="px-4 py-4">
            <div className="aeris-mono mb-3 text-[11px] uppercase tracking-[0.18em] text-slate-500">Control Modules</div>
            <nav className="space-y-1">
              {menu.map(item => {
                const Icon = item.icon
                const available = item.view !== null
                const selected = available && activeView === item.view
                return (
                  <button
                    key={item.name}
                    type="button"
                    disabled={!available}
                    onClick={() => { if (item.view !== null) setActiveView(item.view) }}
                    className={`flex w-full items-center gap-3 px-3 py-3 text-left text-sm transition-colors ${
                      selected ? 'border-l-2 border-cyan-400 bg-cyan-400/10 text-white' : 'text-slate-400'
                    } ${available ? 'cursor-pointer hover:bg-white/5' : 'cursor-not-allowed opacity-60'}`}
                  >
                    <Icon size={17} />
                    <span>{item.name}</span>
                    {!available && <span className="aeris-mono ml-auto text-[10px] text-slate-600">NEXT</span>}
                  </button>
                )
              })}
            </nav>
          </div>
          <div className="mt-8 px-4">
            <div className="panel-soft panel-border p-4">
              <div className="aeris-mono flex items-center gap-2 text-[11px] uppercase tracking-[0.16em] text-cyan-300">
                <span className="status-dot bg-cyan-400" />
                Simulation Environment
              </div>
              <p className="mt-3 text-sm leading-6 text-slate-400">
                Secondary-data-informed airport operations prototype. No live airport systems connected.
              </p>
            </div>
          </div>
          <div className="px-5 py-6">
            <p className="aeris-mono text-[10px] tracking-wider text-slate-600">AERIS RESEARCH PROTOTYPE · V0.3</p>
          </div>
        </aside>

        {/* Active workspace */}
        <main className="mission-grid min-w-0">
          {activeView === 'flightchain' ? (
            <FlightChainView />
          ) : activeView === 'ripple' || activeView === 'recovery' || activeView === 'decision' ? (
            <>
              <div className={activeView === 'ripple' ? '' : 'hidden'}>
                <RippleDetectionView onContinueToRecovery={continueToRecovery} />
              </div>
              <div className={activeView === 'recovery' ? '' : 'hidden'}>
                <RecoveryEngineView
                  handoff={recoveryHandoff}
                  onPlanReady={(snapshot) => setDecisionSnapshot(snapshot)}
                  onOpenDecision={() => setActiveView('decision')}
                  onBackToRipple={() => setActiveView('ripple')}
                />
              </div>
              {activeView === 'decision' && (
                <DecisionIntelligenceView snapshot={decisionSnapshot} onOpenRecovery={() => setActiveView('recovery')} onOpenRipple={() => setActiveView('ripple')}/>
              )}
            </>
          ) : (
            <>
              <header className="border-b border-slate-800 bg-[#0a1320]/85 px-6 py-5">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <div className="aeris-mono text-[11px] uppercase tracking-[0.22em] text-cyan-300">AERIS // OPS CONTROL</div>
                    <h1 className="mt-2 text-3xl font-bold tracking-tight text-white">Aviation Mission Control</h1>
                    <p className="mt-2 text-sm text-slate-400">Flight schedules, resource assignments and operational dependencies.</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <div className="panel-soft panel-border px-4 py-3">
                      <div className="aeris-mono text-[10px] uppercase tracking-wider text-slate-500">Scenario</div>
                      <div className="mt-1 text-sm font-semibold text-white">{scenarioName}</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setRefreshKey(k => k + 1)}
                      disabled={loading}
                      className="flex cursor-pointer items-center gap-2 border border-slate-700 bg-slate-900 px-4 py-3 text-sm hover:bg-slate-800 disabled:opacity-50"
                    >
                      <RefreshCw size={16} className={loading ? 'animate-spin' : ''} /> Refresh Feed
                    </button>
                  </div>
                </div>
              </header>

              <div className="grid gap-5 p-6 xl:grid-cols-[minmax(0,1.65fr)_320px]">
                <section className="min-w-0 space-y-5">
                  {error && (
                    <div className="flex items-start gap-3 border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-200">
                      <AlertTriangle size={18} />
                      <div>
                        <strong>Backend connection problem</strong>
                        <p className="mt-1">{error}</p>
                        <p>Make sure FastAPI is running on port 8000.</p>
                      </div>
                    </div>
                  )}
                  <div className="grid gap-3 sm:grid-cols-2 2xl:grid-cols-4">
                    {kpis.map(item => {
                      const Icon = item.icon
                      return (
                        <div key={item.label} className="panel-soft panel-border p-4">
                          <div className="flex items-center justify-between">
                            <span className="aeris-mono text-[10px] tracking-[0.12em] text-slate-500">{item.label}</span>
                            <Icon size={16} className={item.tone} />
                          </div>
                          <div className="mt-4 text-3xl font-semibold text-white">{loading ? '...' : item.value}</div>
                        </div>
                      )
                    })}
                  </div>

                  <div className="grid gap-4 lg:grid-cols-2">
                    <div className="panel-soft panel-border p-5">
                      <div className="aeris-mono text-[11px] uppercase tracking-wider text-slate-500">Traffic Composition</div>
                      <div className="mt-5 flex justify-between gap-6">
                        <div>
                          <div className="flex items-center gap-2 text-cyan-300"><ArrowDownRight size={17} /><span className="text-sm">Arrivals</span></div>
                          <div className="mt-2 text-3xl font-semibold">{statistics.arrivals}</div>
                        </div>
                        <div>
                          <div className="flex items-center gap-2 text-emerald-300"><ArrowUpRight size={17} /><span className="text-sm">Departures</span></div>
                          <div className="mt-2 text-3xl font-semibold">{statistics.departures}</div>
                        </div>
                      </div>
                      <div className="mt-5 flex h-2 overflow-hidden bg-slate-800">
                        <div className="bg-cyan-400" style={{ width: `${statistics.movements ? statistics.arrivals / statistics.movements * 100 : 0}%` }} />
                        <div className="flex-1 bg-emerald-400" />
                      </div>
                    </div>
                    <div className="panel-soft panel-border p-5">
                      <div className="aeris-mono text-[11px] uppercase tracking-wider text-slate-500">Data Connection</div>
                      <div className="mt-5 flex items-center gap-3">
                        <Server size={21} className="text-cyan-300" />
                        <div>
                          <div className="font-semibold text-white">{loading ? 'Connecting...' : error ? 'Connection issue' : 'FastAPI / SQLite linked'}</div>
                          <div className="mt-1 text-sm text-slate-400">Simulated aviation scenario</div>
                        </div>
                      </div>
                      <div className="aeris-mono mt-5 text-[11px] text-slate-500">GET /api/flights</div>
                    </div>
                  </div>

                  <div className="panel-soft panel-border overflow-hidden">
                    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 px-5 py-4">
                      <div>
                        <div className="aeris-mono text-[11px] tracking-wider text-cyan-300">OPERATIONAL FEED</div>
                        <h2 className="mt-2 text-xl font-semibold text-white">Flight Movement Schedule</h2>
                      </div>
                      <div className="relative w-full sm:w-72">
                        <Search size={16} className="absolute left-3 top-3 text-slate-500" />
                        <input
                          value={search}
                          onChange={e => setSearch(e.target.value)}
                          placeholder="Search flight, gate, aircraft..."
                          className="w-full border border-slate-700 bg-[#0b1522] py-2.5 pl-10 pr-3 text-sm text-white outline-none placeholder:text-slate-500 focus:border-cyan-500"
                        />
                      </div>
                    </div>
                    <div className="flex gap-2 border-b border-slate-800 px-5 py-3">
                      {(['all', 'arrival', 'departure'] as const).map(option => (
                        <button
                          key={option}
                          type="button"
                          onClick={() => setFilter(option)}
                          className={`cursor-pointer px-4 py-2 text-xs font-semibold uppercase tracking-wider ${filter === option ? 'bg-cyan-500/10 text-cyan-300' : 'text-slate-400 hover:bg-white/5'}`}
                        >{option === 'all' ? 'All' : option}</button>
                      ))}
                    </div>
                    <div className="max-h-[590px] overflow-auto">
                      <table className="w-full min-w-[940px] text-left text-sm">
                        <thead className="sticky top-0 bg-[#0c1624]">
                          <tr className="aeris-mono text-[11px] uppercase tracking-wider text-slate-400">
                            {['Flight', 'Type', 'Route', 'Start', 'End', 'Aircraft', 'Gate', 'Team'].map(column => (
                              <th key={column} className="border-b border-slate-800 px-5 py-3 font-medium">{column}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {filteredFlights.map((flight, index) => (
                            <tr key={`${flight.rotation_id}-${flight.flight_id}-${index}`} className="border-b border-slate-800/60 hover:bg-white/5">
                              <td className="px-5 py-3"><div className="font-semibold text-white">{flight.flight_id}</div><div className="aeris-mono mt-1 text-[11px] text-slate-500">{flight.rotation_id}</div></td>
                              <td className="px-5 py-3"><span className={`text-xs font-semibold uppercase ${flight.movement_type === 'arrival' ? 'text-cyan-300' : 'text-emerald-300'}`}>{flight.movement_type}</span></td>
                              <td className="aeris-mono px-5 py-3 text-xs text-slate-300">{flight.origin} → {flight.destination}</td>
                              <td className="aeris-mono px-5 py-3 text-xs">{formatTime(flight.scheduled_start)}</td>
                              <td className="aeris-mono px-5 py-3 text-xs">{formatTime(flight.scheduled_end)}</td>
                              <td className="px-5 py-3"><div>{flight.aircraft_registration}</div><div className="aeris-mono mt-1 text-[11px] text-slate-500">{flight.aircraft_type}</div></td>
                              <td className="aeris-mono px-5 py-3 text-xs font-semibold text-cyan-300">{flight.gate_id}</td>
                              <td className="aeris-mono px-5 py-3 text-xs text-amber-300">{flight.ground_team_id}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {loading && <div className="p-8 text-center text-sm text-slate-400">Loading operational data...</div>}
                      {!loading && filteredFlights.length === 0 && <div className="p-8 text-center text-sm text-slate-400">No matching flight records.</div>}
                    </div>
                    <div className="aeris-mono border-t border-slate-800 px-5 py-3 text-[11px] tracking-wider text-slate-500">SHOWING {filteredFlights.length} OF {flights.length} MOVEMENTS</div>
                  </div>
                </section>

                <aside className="space-y-5">
                  <div className="panel-soft panel-border p-5">
                    <div className="aeris-mono text-[11px] tracking-wider text-cyan-300">MISSION FEED</div>
                    <div className="mt-5 space-y-5">
                      <div className="border-l border-cyan-500/50 pl-3">
                        <div className="aeris-mono text-[10px] text-slate-500">STATUS</div>
                        <div className="mt-2 text-sm text-white">{loading ? 'Loading operational data' : error ? 'Backend connection issue' : 'Operational data loaded'}</div>
                      </div>
                      <div className="border-l border-slate-700 pl-3">
                        <div className="aeris-mono text-[10px] text-slate-500">SOURCE</div>
                        <div className="mt-2 text-sm text-slate-300">Secondary-data-informed simulation</div>
                      </div>
                      <div className="border-l border-slate-700 pl-3">
                        <div className="aeris-mono text-[10px] text-slate-500">FLIGHTCHAIN</div>
                        <button type="button" onClick={() => setActiveView('flightchain')} className="mt-2 flex cursor-pointer items-center gap-2 text-sm text-cyan-300 hover:text-cyan-200"><GitBranch size={15} /> Open dependency network</button>
                      </div>
                      <div className="border-l border-slate-700 pl-3">
                        <div className="aeris-mono text-[10px] text-slate-500">RIPPLE DETECTION</div>
                        <button type="button" onClick={() => setActiveView('ripple')} className="mt-2 flex cursor-pointer items-center gap-2 text-sm text-cyan-300 hover:text-cyan-200"><ShieldAlert size={15} /> Build disruption scenario</button>
                      </div>
                    </div>
                  </div>
                  <div className="panel-soft panel-border p-5">
                    <div className="aeris-mono text-[11px] tracking-wider text-cyan-300">RESOURCE ASSIGNMENTS</div>
                    <div className="mt-5">
                      <div className="aeris-mono mb-3 text-[10px] text-slate-500">GATES — MOVEMENT COUNTS</div>
                      <div className="space-y-2">
                        {resourceUsage.gates.map(([gate, count]) => (
                          <div key={gate} className="flex justify-between border-b border-slate-800 pb-2 text-sm"><span className="aeris-mono text-cyan-300">{gate}</span><span className="text-slate-300">{count} movements</span></div>
                        ))}
                      </div>
                    </div>
                    <div className="mt-6">
                      <div className="aeris-mono mb-3 text-[10px] text-slate-500">GROUND TEAMS — MOVEMENT COUNTS</div>
                      <div className="space-y-2">
                        {resourceUsage.teams.map(([team, count]) => (
                          <div key={team} className="flex justify-between border-b border-slate-800 pb-2 text-sm"><span className="aeris-mono text-amber-300">{team}</span><span className="text-slate-300">{count} movements</span></div>
                        ))}
                      </div>
                    </div>
                  </div>
                  <div className="panel-soft panel-border p-5">
                    <div className="aeris-mono flex items-center gap-2 text-[11px] tracking-wider text-cyan-300"><Clock3 size={15} /> RESEARCH ENVIRONMENT</div>
                    <p className="mt-4 text-sm leading-6 text-slate-400">This interface displays simulated operational schedules derived from public aviation reference data. It does not represent live Heathrow operations.</p>
                  </div>
                </aside>
              </div>
            </>
          )}
        </main>
      </div>
    </div>
  )
}
