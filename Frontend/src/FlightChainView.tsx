
import { useEffect, useMemo, useState } from 'react'
import {
  ReactFlow,
  Background,
  Controls,
  type Node,
  type Edge,
} from '@xyflow/react'
import {
  Activity,
  AlertCircle,
  GitBranch,
  Search,
} from 'lucide-react'

type FlightChainNode = {
  id: string
  type: string
  label: string
  selected: boolean
  start?: string
  end?: string
}

type FlightChainEdge = {
  source: string
  target: string
  type: string
}

type FlightChainResponse = {
  scenario_id: string
  selected_rotation: string
  resource_count: number
  related_rotation_count: number
  nodes: FlightChainNode[]
  edges: FlightChainEdge[]
}

const colours: Record<string, string> = {
  rotation: '#38bdf8',
  aircraft: '#a78bfa',
  gate: '#34d399',
  team: '#fbbf24',
}

function getLayout(
  data: FlightChainResponse
): { nodes: Node[]; edges: Edge[] } {
  const related = data.nodes.filter(
    n => n.type === 'rotation' &&
      n.id !== data.selected_rotation
  )

  const resources = data.nodes.filter(
    n => n.type !== 'rotation'
  )

  const positions = new Map<string, { x: number; y: number }>()

  positions.set(data.selected_rotation, { x: 20, y: 300 })

  resources.forEach((resource, index) => {
    positions.set(resource.id, {
      x: 320,
      y: 120 + index * 180,
    })
  })

  related.forEach((rotation, index) => {
    const column = Math.floor(index / 6)
    const row = index % 6

    positions.set(rotation.id, {
      x: 650 + column * 230,
      y: 35 + row * 108,
    })
  })

  const nodes: Node[] = data.nodes.map(item => {
    const colour = colours[item.type] ?? '#94a3b8'
    const selected = item.id === data.selected_rotation

    return {
      id: item.id,
      type: 'default',
      position: positions.get(item.id) ?? { x: 0, y: 0 },
      data: {
        label: item.label,
      },
      style: {
        background: selected ? '#133348' : '#111c2d',
        color: '#e2e8f0',
        border: `1px solid ${colour}`,
        borderLeft: `4px solid ${colour}`,
        borderRadius: 3,
        padding: '10px 14px',
        width: item.type === 'rotation' ? 155 : 170,
        fontFamily: '"IBM Plex Mono", monospace',
        fontSize: 12,
        fontWeight: selected ? 700 : 500,
        boxShadow: selected
          ? '0 0 25px rgba(56,189,248,0.18)'
          : 'none',
      },
    }
  })

  const edges: Edge[] = data.edges.map((item, index) => ({
    id: `edge-${index}`,
    source: item.source,
    target: item.target,
    type: 'smoothstep',
    style: {
      stroke: '#41536a',
      strokeWidth: 1.4,
    },
    animated: false,
  }))

  return { nodes, edges }
}

function formatDate(value?: string) {
  return value ? value.replace('T', ' ') : '—'
}

export default function FlightChainView() {
  const [rotationInput, setRotationInput] = useState('R001')
  const [rotationId, setRotationId] = useState('R001')
  const [data, setData] = useState<FlightChainResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [inspectedId, setInspectedId] = useState('R001')

  useEffect(() => {
    const controller = new AbortController()

    async function loadGraph() {
      setLoading(true)
      setError('')
      setData(null)

      try {
        const response = await fetch(
          `/api/flightchain/${encodeURIComponent(rotationId)}`,
          { signal: controller.signal }
        )

        if (!response.ok) {
          throw new Error(
            response.status === 404
              ? `Rotation ${rotationId} was not found.`
              : `FlightChain API returned HTTP ${response.status}`
          )
        }

        const result = await response.json() as FlightChainResponse

        if (!Array.isArray(result.nodes) ||
            !Array.isArray(result.edges)) {
          throw new Error('Invalid FlightChain response.')
        }

        setData(result)
        setInspectedId(result.selected_rotation)
      } catch (err) {
        if (controller.signal.aborted) return

        setError(
          err instanceof Error
            ? err.message
            : 'Unable to load FlightChain.'
        )
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      }
    }

    loadGraph()

    return () => controller.abort()
  }, [rotationId])

  const layout = useMemo(
    () => data ? getLayout(data) : { nodes: [], edges: [] },
    [data]
  )

  const inspected = data?.nodes.find(
    item => item.id === inspectedId
  )

  const connections = data?.edges.filter(
    edge =>
      edge.source === inspectedId ||
      edge.target === inspectedId
  ) ?? []

  function searchRotation(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()

    const value = rotationInput.trim().toUpperCase()

    if (!/^R\d{3}$/.test(value)) {
      setError('Enter a rotation ID such as R001 or R014.')
      return
    }

    setError('')
    setRotationId(value)
  }

  return (
    <div className="p-5 lg:p-8">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="aeris-mono text-xs tracking-[0.2em] text-cyan-400">
            AERIS / NETWORK ANALYSIS
          </div>

          <h1 className="mt-2 text-3xl font-semibold text-white">
            Temporal FlightChain
          </h1>

          <p className="mt-2 max-w-2xl text-sm text-slate-400">
            Explore shared aircraft and resource relationships
            within the simulated airport schedule.
          </p>
        </div>

        <form
          onSubmit={searchRotation}
          className="flex gap-2"
        >
          <input
            value={rotationInput}
            onChange={event => setRotationInput(event.target.value)}
            aria-label="Aircraft rotation ID"
            placeholder="R001"
            className="aeris-mono w-32 border border-slate-700 bg-[#0e1827] px-3 py-2 text-sm text-white outline-none focus:border-cyan-400"
          />

          <button
            type="submit"
            className="flex cursor-pointer items-center gap-2 border border-cyan-600 bg-cyan-500/10 px-4 py-2 text-sm font-medium text-cyan-300 hover:bg-cyan-500/20"
          >
            <Search size={15} />
            Load
          </button>
        </form>
      </div>

      {error && (
        <div className="mb-5 flex items-start gap-2 border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">
          <AlertCircle size={17} />
          {error}
        </div>
      )}

      <div className="mb-5 grid gap-3 sm:grid-cols-3">
        {[
          ['SELECTED ROTATION', data?.selected_rotation ?? '—'],
          ['SHARED RESOURCES', data?.resource_count ?? '—'],
          ['RELATED ROTATIONS', data?.related_rotation_count ?? '—'],
        ].map(([label, value]) => (
          <div
            key={label}
            className="border border-slate-800 bg-[#0d1828] px-5 py-4"
          >
            <div className="aeris-mono text-[11px] tracking-[0.14em] text-slate-500">
              {label}
            </div>
            <div className="mt-3 text-2xl font-semibold text-white">
              {value}
            </div>
          </div>
        ))}
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <section className="overflow-hidden border border-slate-800 bg-[#091421]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-5 py-4">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <GitBranch size={17} className="text-cyan-400" />
              Resource Dependency Network
            </div>

            <span className="aeris-mono text-[10px] tracking-wider text-slate-500">
              DRAG TO PAN · SCROLL TO ZOOM
            </span>
          </div>

          <div className="h-[590px] w-full">
            {loading ? (
              <div className="flex h-full items-center justify-center text-sm text-slate-400">
                Loading FlightChain network...
              </div>
            ) : data ? (
              <ReactFlow
                key={data.selected_rotation}
                nodes={layout.nodes}
                edges={layout.edges}
                fitView
                fitViewOptions={{ padding: 0.14 }}
                minZoom={0.2}
                maxZoom={2}
                nodesDraggable={false}
                nodesConnectable={false}
                edgesReconnectable={false}
                onNodeClick={(_, node) => setInspectedId(node.id)}
              >
                <Background
                  gap={24}
                  size={1}
                  color="#1d3045"
                />
                <Controls showInteractive={false} />
              </ReactFlow>
            ) : (
              <div className="flex h-full items-center justify-center text-sm text-slate-400">
                No graph available.
              </div>
            )}
          </div>
        </section>

        <aside className="space-y-4">
          <div className="border border-slate-800 bg-[#0d1828] p-5">
            <div className="aeris-mono text-[11px] tracking-[0.15em] text-cyan-400">
              NODE INSPECTOR
            </div>

            <h2 className="mt-4 text-xl font-semibold text-white">
              {inspected?.label ?? 'Select a node'}
            </h2>

            <p className="mt-2 text-sm capitalize text-slate-400">
              {inspected?.type ?? 'No selection'}
            </p>

            {inspected?.type === 'rotation' && (
              <div className="mt-5 space-y-3 border-t border-slate-800 pt-4">
                <div className="aeris-mono text-[10px] text-slate-500">
                  RESERVATION START
                </div>
                <div className="aeris-mono text-xs text-slate-200">
                  {formatDate(inspected.start)}
                </div>

                <div className="aeris-mono text-[10px] text-slate-500">
                  RESERVATION END
                </div>
                <div className="aeris-mono text-xs text-slate-200">
                  {formatDate(inspected.end)}
                </div>
              </div>
            )}

            {inspected && (
              <div className="mt-5 border-t border-slate-800 pt-4">
                <div className="aeris-mono text-[10px] text-slate-500">
                  VISIBLE CONNECTIONS
                </div>
                <p className="mt-2 text-xl font-semibold text-white">
                  {connections.length}
                </p>

                <div className="mt-3 max-h-48 space-y-2 overflow-auto">
                  {connections.map((connection, index) => (
                    <div
                      key={index}
                      className="aeris-mono text-xs text-slate-400"
                    >
                      {connection.source === inspectedId
                        ? connection.target
                        : connection.source}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="border border-slate-800 bg-[#0d1828] p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <Activity size={16} className="text-cyan-400" />
              Network Legend
            </div>

            <div className="mt-4 space-y-3">
              {[
                ['Rotation', '#38bdf8'],
                ['Aircraft', '#a78bfa'],
                ['Gate', '#34d399'],
                ['Ground Team', '#fbbf24'],
              ].map(([label, colour]) => (
                <div
                  key={label}
                  className="flex items-center gap-3 text-sm text-slate-300"
                >
                  <span
                    className="h-2.5 w-2.5"
                    style={{ backgroundColor: colour }}
                  />
                  {label}
                </div>
              ))}
            </div>
          </div>

          <p className="px-1 text-xs leading-5 text-slate-500">
            Connections indicate shared resource assignments.
            They do not automatically imply overlapping schedules
            or cascading delays.
          </p>
        </aside>
      </div>
    </div>
  )
}
