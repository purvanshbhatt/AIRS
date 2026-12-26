import type { NetworkTopologyNode } from '../../../api';
import { STATUS_DOT_CLASS, STATUS_LABELS, STATUS_ORDER, TYPE_LABELS, ZONE_COLORS, ZONE_LABELS, ZONE_ORDER } from './palette';

/** Rows past this point are left out; search and filters still reach them. */
export const MAX_LIST_ROWS = 600;

export interface NetworkListProps {
  nodes: NetworkTopologyNode[];
  selectedId: string | null;
  onSelect: (node: NetworkTopologyNode) => void;
}

/**
 * The same systems as the 3D map, as a plain list grouped by zone: works on
 * any browser, with a keyboard and with a screen reader. Things that need
 * attention come first in each group.
 */
export function NetworkList({ nodes, selectedId, onSelect }: NetworkListProps) {
  const rank = (n: NetworkTopologyNode) => STATUS_ORDER.indexOf(n.status);
  const shown = nodes.length > MAX_LIST_ROWS ? [...nodes].sort((a, b) => rank(a) - rank(b)).slice(0, MAX_LIST_ROWS) : nodes;
  const groups = ZONE_ORDER.map((zone) => ({
    zone,
    rows: shown.filter((n) => n.zone === zone).sort((a, b) => rank(a) - rank(b) || a.label.localeCompare(b.label)),
  })).filter((g) => g.rows.length > 0);

  if (nodes.length === 0) {
    return (
      <p data-testid="network-map-list" className="p-6 text-center text-sm text-on-surface-variant">
        No systems match these filters.
      </p>
    );
  }

  return (
    <div data-testid="network-map-list" className="h-full overflow-y-auto px-3 pb-3 pt-11">
      {groups.map(({ zone, rows }) => (
        <section key={zone} aria-labelledby={`network-list-${zone}`} className="mb-3">
          <h3
            id={`network-list-${zone}`}
            className="mb-1 flex items-center gap-1.5 px-1 text-[11px] font-bold uppercase tracking-wide text-on-surface-variant"
          >
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: ZONE_COLORS[zone] }} aria-hidden />
            {ZONE_LABELS[zone]} <span className="font-semibold">({rows.length})</span>
          </h3>
          <ul className="divide-y divide-outline-variant rounded-xl border border-outline-variant">
            {rows.map((node) => (
              <li key={node.id}>
                <button
                  type="button"
                  onClick={() => onSelect(node)}
                  aria-pressed={node.id === selectedId}
                  className={`flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-surface-container-high focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ready-emerald ${
                    node.id === selectedId ? 'bg-surface-container-high' : ''
                  }`}
                >
                  <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${STATUS_DOT_CLASS[node.status]}`} aria-hidden />
                  <span className="min-w-0 flex-1 truncate font-semibold text-on-surface">{node.label}</span>
                  <span className="hidden shrink-0 text-xs text-on-surface-variant sm:inline">{TYPE_LABELS[node.type] || node.type}</span>
                  <span className="w-28 shrink-0 text-right text-xs text-on-surface-variant">{STATUS_LABELS[node.status]}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {nodes.length > MAX_LIST_ROWS && (
        <p className="px-1 text-xs text-on-surface-variant">
          Showing {MAX_LIST_ROWS.toLocaleString()} of {nodes.length.toLocaleString()} systems, the ones that need
          attention first. Use the search or the filters to find the rest.
        </p>
      )}
    </div>
  );
}

export default NetworkList;
