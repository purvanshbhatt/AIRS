import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef } from 'react';
import type { NetworkTopologyEdge, NetworkTopologyNode } from '../../../api';
import { motionReduced } from '../../../lib/preferences';
import {
  STATUS_ORDER,
  TIER_HEIGHT,
  TIER_LABELS,
  TIER_ORDER,
  ZONE_COLORS,
  ZONE_ORDER,
  edgeColor,
  nodeRadius,
  nodeTier,
  statusColor,
  type NetworkTier,
  type ThemeColors,
} from './palette';

/**
 * The network map's one renderer: a real 3D scene (orbit camera, perspective,
 * depth order) drawn on a plain 2D canvas. It needs no WebGL and no three.js,
 * so it runs the same in Chrome with graphics acceleration off, in virtual
 * machines and on locked-down office PCs. It only redraws when something
 * changes, so an idle map costs nothing.
 *
 * If the browser cannot give a 2D canvas, or drawing throws, it calls
 * `onUnsupported` and the page shows the list view instead.
 */

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

export interface Camera {
  yaw: number;
  pitch: number;
  dist: number;
  target: Vec3;
}

export interface ProjectedNode {
  node: NetworkTopologyNode;
  sx: number;
  sy: number;
  r: number;
  depth: number;
}

export interface SceneHandle {
  fit: () => void;
}

export interface NetworkScene3DProps {
  nodes: NetworkTopologyNode[];
  edges: NetworkTopologyEdge[];
  width: number;
  height: number;
  theme: ThemeColors;
  selectedId: string | null;
  onSelect: (node: NetworkTopologyNode | null) => void;
  onHover?: (node: NetworkTopologyNode | null) => void;
  /** Draw the "security tool watches this device" links. */
  showMonitoring?: boolean;
  /** Called once when this browser cannot draw the scene. */
  onUnsupported?: () => void;
}

/** Past this many systems the scene draws the ones that need attention first. */
export const MAX_SCENE_NODES = 1500;
export const MAX_SCENE_EDGES = 6000;
/** Most name tags drawn at once; overlapping ones are skipped anyway. */
const MAX_TAGS = 80;
const NODE_SPACING = 38;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const PITCH_MIN = 0.05;
const PITCH_MAX = 1.45;
const DEFAULT_YAW = 0.6;
const DEFAULT_PITCH = 0.4;

const statusRank = (node: NetworkTopologyNode) => {
  const i = STATUS_ORDER.indexOf(node.status);
  return i === -1 ? STATUS_ORDER.length : i;
};

/** Keep at most `max` nodes, the ones that need attention first. */
export function pickSceneNodes(nodes: NetworkTopologyNode[], max = MAX_SCENE_NODES) {
  if (nodes.length <= max) return { nodes, hidden: 0 };
  const kept = nodes
    .map((node, i) => ({ node, i }))
    .sort((a, b) => statusRank(a.node) - statusRank(b.node) || a.i - b.i)
    .slice(0, max)
    .map((entry) => entry.node);
  return { nodes: kept, hidden: nodes.length - max };
}

/**
 * Put every node on its floor (internet on the roof, people near the ground)
 * and spread each floor as a sunflower spiral. No physics: the same data
 * always gives the same building, and it costs one pass even for big networks.
 * shortcut: a new device on a floor shifts the spiral slots after it; keep the
 * previous positions if live refreshes ever make that jumpy.
 */
export function layoutFloors(nodes: NetworkTopologyNode[]): Map<string, Vec3> {
  const floors = new Map<NetworkTier, NetworkTopologyNode[]>();
  nodes.forEach((node) => {
    const tier = nodeTier(node);
    const floor = floors.get(tier);
    if (floor) floor.push(node);
    else floors.set(tier, [node]);
  });
  const positions = new Map<string, Vec3>();
  floors.forEach((floor, tier) => {
    floor
      .slice()
      .sort((a, b) => ZONE_ORDER.indexOf(a.zone) - ZONE_ORDER.indexOf(b.zone) || a.id.localeCompare(b.id))
      .forEach((node, i) => {
        const r = NODE_SPACING * Math.sqrt(i);
        const angle = i * GOLDEN_ANGLE;
        positions.set(node.id, { x: Math.cos(angle) * r, y: TIER_HEIGHT[tier], z: Math.sin(angle) * r });
      });
  });
  return positions;
}

/**
 * A camera that frames every position on a `width` × `height` canvas, keeping
 * the current viewing angle: start from the bounding sphere, then move in or
 * out until the projected picture fills about 85% of the canvas.
 */
export function fitCamera(
  positions: Iterable<Vec3>,
  width = 800,
  height = 560,
  yaw = DEFAULT_YAW,
  pitch = DEFAULT_PITCH,
): Camera {
  const points = Array.from(positions);
  let minX = Infinity, minY = Infinity, minZ = Infinity, maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
  for (const p of points) {
    minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x);
    minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y);
    minZ = Math.min(minZ, p.z); maxZ = Math.max(maxZ, p.z);
  }
  if (!Number.isFinite(minX)) return { yaw, pitch, dist: 400, target: { x: 0, y: 0, z: 0 } };
  const target = { x: (minX + maxX) / 2, y: (minY + maxY) / 2, z: (minZ + maxZ) / 2 };
  const radius = Math.max(Math.hypot(maxX - minX, maxY - minY, maxZ - minZ) / 2, 60);
  // The focal length below shows about 0.55 × depth across half the short side.
  const cam: Camera = { yaw, pitch, dist: radius * 2.9 + 40, target };
  for (let round = 0; round < 3; round += 1) {
    let spread = 0;
    for (const p of points) {
      const s = projectPoint(p, cam, width, height);
      if (!s) {
        spread = Infinity;
        break;
      }
      spread = Math.max(spread, Math.abs(s.sx - width / 2) / (width * 0.425), Math.abs(s.sy - height / 2) / (height * 0.425));
    }
    if (spread === 0) break;
    cam.dist = Math.min(Math.max(cam.dist * (Number.isFinite(spread) ? Math.max(spread, 0.25) : 1.5), radius + 20), 20000);
  }
  return cam;
}

/** Screen position of a scene point, or null when it is behind the camera. */
export function projectPoint(p: Vec3, cam: Camera, width: number, height: number) {
  const x = p.x - cam.target.x;
  const y = p.y - cam.target.y;
  const z = p.z - cam.target.z;
  const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
  const x1 = x * cy - z * sy;
  const z1 = x * sy + z * cy;
  const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
  // Camera raised by `pitch`: far points rise on screen, high points come closer.
  const y2 = y * cp + z1 * sp;
  const z2 = z1 * cp - y * sp;
  const depth = cam.dist + z2;
  if (depth < 1) return null;
  const scale = (Math.min(width, height) * 0.9) / depth;
  const sx = width / 2 + x1 * scale;
  const syScreen = height / 2 - y2 * scale;
  if (!Number.isFinite(sx) || !Number.isFinite(syScreen)) return null;
  return { sx, sy: syScreen, scale, depth };
}

/** The node under the pointer: the nearest one in front, with a little slack. */
export function pickNode(projected: ProjectedNode[], x: number, y: number): NetworkTopologyNode | null {
  let best: ProjectedNode | null = null;
  for (const p of projected) {
    const reach = p.r + 4;
    if (Math.abs(p.sx - x) > reach || Math.abs(p.sy - y) > reach) continue;
    if (Math.hypot(p.sx - x, p.sy - y) > reach) continue;
    if (!best || p.depth < best.depth) best = p;
  }
  return best ? best.node : null;
}

function withAlpha(hex: string, alpha: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return hex;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

const endId = (end: unknown) =>
  typeof end === 'object' && end !== null ? String((end as { id?: string }).id ?? '') : String(end);

export const NetworkScene3D = forwardRef<SceneHandle, NetworkScene3DProps>(function NetworkScene3D(
  { nodes, edges, width, height, theme, selectedId, onSelect, onHover, showMonitoring = false, onUnsupported },
  ref,
) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const picked = useMemo(() => pickSceneNodes(nodes), [nodes]);
  const positions = useMemo(() => layoutFloors(picked.nodes), [picked.nodes]);
  const sceneEdges = useMemo(() => {
    const kept = edges.filter(
      (e) => (showMonitoring || e.kind !== 'monitors') && positions.has(endId(e.source)) && positions.has(endId(e.target)),
    );
    return kept.length > MAX_SCENE_EDGES ? kept.slice(0, MAX_SCENE_EDGES) : kept;
  }, [edges, positions, showMonitoring]);

  const camRef = useRef<Camera>(fitCamera(positions.values(), width, height));
  const projectedRef = useRef<ProjectedNode[]>([]);
  const hoverRef = useRef<string | null>(null);
  const frameRef = useRef<number | null>(null);
  const failedRef = useRef(false);
  const drawRef = useRef<() => void>(() => undefined);
  const callbacks = useRef({ onSelect, onHover, onUnsupported });
  callbacks.current = { onSelect, onHover, onUnsupported };

  const fail = (err?: unknown) => {
    if (failedRef.current) return;
    failedRef.current = true;
    if (err) console.error('Network map could not draw the 3D view', err);
    callbacks.current.onUnsupported?.();
  };

  const requestDraw = () => {
    if (frameRef.current !== null || failedRef.current) return;
    const run = () => {
      frameRef.current = null;
      drawRef.current();
    };
    frameRef.current = typeof requestAnimationFrame === 'function' ? requestAnimationFrame(run) : (setTimeout(run, 16) as unknown as number);
  };

  const fit = (animate: boolean) => {
    const goal = fitCamera(positions.values(), width, height, camRef.current.yaw, camRef.current.pitch);
    if (!animate || motionReduced() || typeof requestAnimationFrame !== 'function') {
      camRef.current = goal;
      requestDraw();
      return;
    }
    const start = { ...camRef.current, target: { ...camRef.current.target } };
    const began = performance.now();
    const step = (now: number) => {
      const t = Math.min((now - began) / 350, 1);
      const k = 1 - (1 - t) ** 3;
      const mix = (a: number, b: number) => a + (b - a) * k;
      camRef.current = {
        ...camRef.current,
        dist: mix(start.dist, goal.dist),
        target: { x: mix(start.target.x, goal.target.x), y: mix(start.target.y, goal.target.y), z: mix(start.target.z, goal.target.z) },
      };
      drawRef.current();
      if (t < 1 && !failedRef.current) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  useImperativeHandle(ref, () => ({ fit: () => fit(true) }));

  // A different set of systems (new org, filters) gets re-framed; a live
  // refresh of the same systems keeps the camera where the user left it.
  // A new canvas size (first measure, full screen) re-frames too.
  const layoutKey = useMemo(() => Array.from(positions.keys()).sort().join('|'), [positions]);
  useEffect(() => {
    fit(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layoutKey, width, height]);

  // Drawing reads the latest props through this closure.
  drawRef.current = () => {
    const canvas = canvasRef.current;
    if (!canvas || failedRef.current) return;
    try {
      const ctx = canvas.getContext('2d');
      if (!ctx) {
        fail();
        return;
      }
      const dpr = Math.min(typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1, 2);
      const pxW = Math.round(width * dpr);
      const pxH = Math.round(height * dpr);
      if (canvas.width !== pxW || canvas.height !== pxH) {
        canvas.width = pxW;
        canvas.height = pxH;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      const cam = camRef.current;

      // Focus: the selected (or hovered) node and its direct links stay bright.
      const focus = selectedId || hoverRef.current;
      const near = new Set<string>();
      if (focus) {
        near.add(focus);
        sceneEdges.forEach((e) => {
          const a = endId(e.source), b = endId(e.target);
          if (a === focus) near.add(b);
          if (b === focus) near.add(a);
        });
      }
      const lit = (id: string) => !focus || near.has(id);

      // Floors: a faint disc per floor in use, with its name on the left edge.
      const floorRadius = new Map<NetworkTier, number>();
      picked.nodes.forEach((node) => {
        const p = positions.get(node.id);
        if (!p) return;
        const tier = nodeTier(node);
        floorRadius.set(tier, Math.max(floorRadius.get(tier) ?? 0, Math.hypot(p.x, p.z)));
      });
      ctx.font = '600 11px system-ui, sans-serif';
      ctx.textBaseline = 'middle';
      TIER_ORDER.forEach((tier) => {
        const radius = floorRadius.get(tier);
        if (radius === undefined) return;
        const r = radius + NODE_SPACING;
        let left: { sx: number; sy: number } | null = null;
        ctx.beginPath();
        let started = false;
        for (let i = 0; i <= 48; i += 1) {
          const a = (i / 48) * Math.PI * 2;
          const s = projectPoint({ x: Math.cos(a) * r, y: TIER_HEIGHT[tier], z: Math.sin(a) * r }, cam, width, height);
          if (!s) continue;
          if (!started) ctx.moveTo(s.sx, s.sy);
          else ctx.lineTo(s.sx, s.sy);
          started = true;
          if (!left || s.sx < left.sx) left = s;
        }
        ctx.fillStyle = withAlpha(theme.mutedText.startsWith('#') ? theme.mutedText : '#64748b', theme.isDark ? 0.06 : 0.05);
        ctx.strokeStyle = theme.edge;
        ctx.lineWidth = 1;
        ctx.fill();
        ctx.stroke();
        if (left) {
          ctx.fillStyle = theme.mutedText;
          ctx.textAlign = 'right';
          ctx.fillText(TIER_LABELS[tier], Math.max(left.sx - 8, 90), left.sy);
        }
      });

      // Nodes projected once; edges and picking reuse the result.
      const projected: ProjectedNode[] = [];
      const screen = new Map<string, ProjectedNode>();
      picked.nodes.forEach((node) => {
        const p = positions.get(node.id);
        const s = p && projectPoint(p, cam, width, height);
        if (!s) return;
        const r = Math.min(Math.max(nodeRadius(node) * s.scale * 1.6, 2.5), 26);
        const entry = { node, sx: s.sx, sy: s.sy, r, depth: s.depth };
        projected.push(entry);
        screen.set(node.id, entry);
      });

      // Edges, batched into one stroke per look (colour, dash, width, brightness).
      const batches = new Map<string, Array<[ProjectedNode, ProjectedNode]>>();
      sceneEdges.forEach((e) => {
        const a = screen.get(endId(e.source));
        const b = screen.get(endId(e.target));
        if (!a || !b) return;
        const bright = !focus || a.node.id === focus || b.node.id === focus;
        const key = [edgeColor(e, theme), e.kind === 'exposed_to_internet' ? 1 : 0, e.kind === 'vpn_tunnel' ? 2.5 : 1.2, bright ? 1 : 0].join('|');
        const list = batches.get(key);
        if (list) list.push([a, b]);
        else batches.set(key, [[a, b]]);
      });
      batches.forEach((pairs, key) => {
        const [color, dashed, lineWidth, bright] = key.split('|');
        ctx.beginPath();
        pairs.forEach(([a, b]) => {
          ctx.moveTo(a.sx, a.sy);
          ctx.lineTo(b.sx, b.sy);
        });
        ctx.strokeStyle = color;
        ctx.globalAlpha = bright === '1' ? (focus ? 0.95 : 0.55) : 0.12;
        ctx.lineWidth = Number(lineWidth) * (bright === '1' && focus ? 1.5 : 1);
        ctx.setLineDash(dashed === '1' ? [5, 4] : []);
        ctx.stroke();
      });
      ctx.setLineDash([]);
      ctx.globalAlpha = 1;

      // Nodes, far to near, so closer ones cover the ones behind.
      projected.sort((a, b) => b.depth - a.depth);
      projected.forEach(({ node, sx, sy, r }) => {
        ctx.globalAlpha = lit(node.id) ? 1 : 0.2;
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fillStyle = ZONE_COLORS[node.zone] || theme.mutedText;
        ctx.fill();
        ctx.lineWidth = Math.max(1.5, r * 0.3);
        ctx.strokeStyle = statusColor(node.status, theme);
        ctx.stroke();
        if (node.id === selectedId) {
          ctx.beginPath();
          ctx.arc(sx, sy, r + 5, 0, Math.PI * 2);
          ctx.lineWidth = 2;
          ctx.strokeStyle = theme.text;
          ctx.stroke();
        }
      });
      ctx.globalAlpha = 1;

      // Name tags: focus first, then what needs attention, then front to
      // back. A tag that would overlap one already drawn is skipped.
      ctx.font = '600 11px system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      ctx.lineJoin = 'round';
      const priority = (n: NetworkTopologyNode) => (n.id === focus ? 0 : n.status === 'attention' || n.status === 'error' ? 1 : 2);
      const candidates = projected
        .filter((p) => lit(p.node.id))
        .sort((a, b) => priority(a.node) - priority(b.node) || a.depth - b.depth);
      const taken: Array<[number, number, number, number]> = [];
      for (const { node, sx, sy, r } of candidates) {
        if (taken.length >= MAX_TAGS) break;
        const text = node.label.length > 24 ? `${node.label.slice(0, 23)}…` : node.label;
        const w = ctx.measureText(text).width + 4;
        const box: [number, number, number, number] = [sx - w / 2, sy + r + 2, w, 14];
        if (taken.some(([x, y, bw, bh]) => box[0] < x + bw && x < box[0] + box[2] && box[1] < y + bh && y < box[1] + box[3])) continue;
        taken.push(box);
        ctx.lineWidth = 3;
        ctx.strokeStyle = theme.background;
        ctx.strokeText(text, sx, sy + r + 3);
        ctx.fillStyle = theme.text;
        ctx.fillText(text, sx, sy + r + 3);
      }

      projectedRef.current = projected;
    } catch (err) {
      fail(err);
    }
  };

  // Redraw whenever anything the picture depends on changes.
  useEffect(() => {
    requestDraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [width, height, theme, selectedId, sceneEdges, positions]);

  // Check once that this browser can draw at all.
  useEffect(() => {
    const canvas = canvasRef.current;
    let ok = false;
    try {
      ok = Boolean(canvas?.getContext('2d'));
    } catch {
      ok = false;
    }
    if (!ok) fail();
    return () => {
      if (frameRef.current !== null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const zoomBy = (factor: number) => {
    const cam = camRef.current;
    camRef.current = { ...cam, dist: Math.min(Math.max(cam.dist * factor, 40), 20000) };
    requestDraw();
  };

  // Pointer, wheel and keyboard. Wheel zooms only once the map has focus, so
  // scrolling past the map still scrolls the page.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let drag: { x: number; y: number; moved: boolean } | null = null;

    const local = (e: { clientX: number; clientY: number }) => {
      const rect = canvas.getBoundingClientRect();
      return { x: e.clientX - rect.left, y: e.clientY - rect.top };
    };
    const setHover = (node: NetworkTopologyNode | null) => {
      const id = node ? node.id : null;
      if (id === hoverRef.current) return;
      hoverRef.current = id;
      canvas.style.cursor = node ? 'pointer' : 'grab';
      callbacks.current.onHover?.(node);
      requestDraw();
    };
    const turn = (dYaw: number, dPitch: number) => {
      const cam = camRef.current;
      camRef.current = { ...cam, yaw: cam.yaw + dYaw, pitch: Math.min(Math.max(cam.pitch + dPitch, PITCH_MIN), PITCH_MAX) };
      requestDraw();
    };

    const onDown = (e: PointerEvent) => {
      canvas.focus({ preventScroll: true });
      drag = { x: e.clientX, y: e.clientY, moved: false };
      try {
        canvas.setPointerCapture(e.pointerId);
      } catch {
        // Synthetic events have no capturable pointer.
      }
    };
    const onMove = (e: PointerEvent) => {
      if (drag) {
        const dx = e.clientX - drag.x;
        const dy = e.clientY - drag.y;
        if (!drag.moved && Math.hypot(dx, dy) < 4) return;
        drag.moved = true;
        drag.x = e.clientX;
        drag.y = e.clientY;
        canvas.style.cursor = 'grabbing';
        turn(dx * 0.008, dy * 0.006);
        return;
      }
      const { x, y } = local(e);
      setHover(pickNode(projectedRef.current, x, y));
    };
    const onUp = (e: PointerEvent) => {
      const wasClick = drag && !drag.moved;
      drag = null;
      canvas.style.cursor = hoverRef.current ? 'pointer' : 'grab';
      if (!wasClick || e.type === 'pointercancel') return;
      const { x, y } = local(e);
      callbacks.current.onSelect(pickNode(projectedRef.current, x, y));
    };
    const onLeave = () => {
      if (!drag) setHover(null);
    };
    const onWheel = (e: WheelEvent) => {
      if (document.activeElement !== canvas) return;
      e.preventDefault();
      zoomBy(e.deltaY > 0 ? 1.1 : 1 / 1.1);
    };
    const onKey = (e: KeyboardEvent) => {
      const actions: Record<string, () => void> = {
        ArrowLeft: () => turn(-0.15, 0),
        ArrowRight: () => turn(0.15, 0),
        ArrowUp: () => turn(0, -0.1),
        ArrowDown: () => turn(0, 0.1),
        '+': () => zoomBy(1 / 1.2),
        '=': () => zoomBy(1 / 1.2),
        '-': () => zoomBy(1.2),
        '0': () => fit(true),
        Escape: () => callbacks.current.onSelect(null),
      };
      const action = actions[e.key];
      if (!action) return;
      e.preventDefault();
      action();
    };

    canvas.addEventListener('pointerdown', onDown);
    canvas.addEventListener('pointermove', onMove);
    canvas.addEventListener('pointerup', onUp);
    canvas.addEventListener('pointercancel', onUp);
    canvas.addEventListener('pointerleave', onLeave);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    canvas.addEventListener('keydown', onKey);
    return () => {
      canvas.removeEventListener('pointerdown', onDown);
      canvas.removeEventListener('pointermove', onMove);
      canvas.removeEventListener('pointerup', onUp);
      canvas.removeEventListener('pointercancel', onUp);
      canvas.removeEventListener('pointerleave', onLeave);
      canvas.removeEventListener('wheel', onWheel);
      canvas.removeEventListener('keydown', onKey);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [positions]);

  const zoomButton =
    'h-8 w-8 rounded-lg border border-outline-variant bg-surface-container-low/90 text-sm font-bold text-on-surface hover:bg-surface-container-high';

  return (
    <div className="relative h-full w-full">
      <canvas
        ref={canvasRef}
        data-testid="network-map-scene"
        tabIndex={0}
        role="img"
        aria-label={`3D map of ${picked.nodes.length} systems. Drag or use the arrow keys to turn it, plus and minus to zoom, 0 to fit. The list view shows the same systems as text.`}
        className="block touch-none outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ready-emerald"
        style={{ width, height, cursor: 'grab' }}
      />
      <div className="absolute right-3 top-1/2 flex -translate-y-1/2 flex-col gap-1">
        <button type="button" onClick={() => zoomBy(1 / 1.25)} aria-label="Zoom in" className={zoomButton}>
          +
        </button>
        <button type="button" onClick={() => zoomBy(1.25)} aria-label="Zoom out" className={zoomButton}>
          −
        </button>
      </div>
      {nodes.length === 0 && (
        <p className="absolute inset-0 flex items-center justify-center text-sm text-on-surface-variant">
          No systems match these filters.
        </p>
      )}
      {picked.hidden > 0 && (
        <p
          data-testid="network-map-scene-note"
          className="absolute left-3 top-12 max-w-xs rounded-md bg-surface-container-low/90 px-2 py-1 text-[11px] text-on-surface-variant"
        >
          Showing {picked.nodes.length.toLocaleString()} of {nodes.length.toLocaleString()} systems, the ones that need
          attention first. Filter by zone or status, or use the list, to see the rest.
        </p>
      )}
    </div>
  );
});

export default NetworkScene3D;
