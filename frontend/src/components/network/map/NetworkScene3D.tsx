import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef } from 'react';
import type { NetworkTopologyEdge, NetworkTopologyNode } from '../../../api';
import { motionReduced } from '../../../lib/preferences';
import {
  STATUS_ORDER,
  TIER_HEIGHT,
  TIER_LABELS,
  TIER_ORDER,
  TYPE_LABELS,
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
 * machines and on locked-down office PCs.
 *
 * The look follows the Stitch "Orbital Network Topology" screen: each floor is
 * a ring around the gateways, each device a small 3D model with a name tag,
 * VPN tunnels arc over the floors and traffic dots move along the links. The
 * view turns slowly on its own once nobody is using it. "Pause orbit", the
 * reduce-motion setting and big networks stop all movement; the scene then
 * only redraws when something changes, so an idle map costs nothing.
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
  selectedId: string | null;
  onSelect: (node: NetworkTopologyNode | null) => void;
  onHover?: (node: NetworkTopologyNode | null) => void;
  /** Draw the "security tool watches this device" links. */
  showMonitoring?: boolean;
  /** Look straight down: the "2D orbital" view of the same scene. */
  topDown?: boolean;
  /** Turn slowly when idle and move traffic dots along the links. */
  animate?: boolean;
  /** Called once when this browser cannot draw the scene. */
  onUnsupported?: () => void;
}

/** Past this many systems the scene draws the ones that need attention first. */
export const MAX_SCENE_NODES = 1500;
export const MAX_SCENE_EDGES = 6000;
/** Up to this many systems each is a 3D model and the scene may move; above it, dots and no motion. */
const DETAIL_LIMIT = 400;
/** Most name tags drawn at once; overlapping ones are skipped anyway. */
const MAX_TAGS = 80;
const MAX_PACKETS = 150;
const NODE_SPACING = 38;
/** Space between the rings of two floors, and between lanes of one crowded floor. */
const RING_GAP = 64;
const LANE_GAP = 34;
const PITCH_MIN = 0.05;
const PITCH_MAX = 1.52;
const DEFAULT_YAW = 0.6;
const DEFAULT_PITCH = 0.55;
const TOP_PITCH = 1.5;
/** The orbit starts after this long without input, so the map never moves under the pointer. */
const ORBIT_IDLE_MS = 3000;
/** Radians per millisecond: one turn in about 70 seconds. */
const ORBIT_SPEED = 0.00009;
const TAU = Math.PI * 2;
/** Floors from the middle out; the internet floats outside the outer ring. */
const RING_TIERS: NetworkTier[] = ['edge', 'networks', 'systems', 'people', 'tools'];

/** The scene's own dark palette, from the Stitch screen; the same in light and dark mode. */
const SCENE: ThemeColors = {
  background: '#081425',
  text: '#D8E3FB',
  mutedText: '#8EA0B8',
  edge: '#3C4A42',
  emerald: '#4EDEA3',
  amber: '#FFB95F',
  red: '#F87171',
  isDark: true,
};
const BODY_TOP = '#243247';
const BODY_LEFT = '#111C2D';
const BODY_RIGHT = '#152031';
const CLOUD = '#CEBDFF';
const LABEL_FONT = '600 11px Inter, system-ui, sans-serif';
const MONO_FONT = '400 9.5px "Space Mono", ui-monospace, monospace';
const FLOOR_FONT = '700 10px "Space Mono", ui-monospace, monospace';

type Model = 'rack' | 'switch' | 'vault' | 'desk' | 'router' | 'cloud' | 'person';

function modelOf(node: Pick<NetworkTopologyNode, 'type'>): Model {
  switch (node.type) {
    case 'server':
    case 'connector':
      return 'rack';
    case 'database':
    case 'bucket':
      return 'vault';
    case 'workstation':
      return 'desk';
    case 'gateway':
    case 'vpn':
      return 'router';
    case 'internet':
      return 'cloud';
    case 'identity':
      return 'person';
    default:
      return 'switch';
  }
}

/** Half the footprint and the height of each model, in scene units (for picking and tags). */
const MODEL_SIZE: Record<Model, { half: number; height: number }> = {
  rack: { half: 8, height: 31 },
  switch: { half: 9, height: 9 },
  vault: { half: 8, height: 16 },
  desk: { half: 10, height: 13 },
  router: { half: 8, height: 15 },
  cloud: { half: 11, height: 15 },
  person: { half: 4, height: 15 },
};

const statusRank = (node: NetworkTopologyNode) => {
  const i = STATUS_ORDER.indexOf(node.status);
  return i === -1 ? STATUS_ORDER.length : i;
};

const clip = (text: string, max: number) => (text.length > max ? `${text.slice(0, max - 1)}…` : text);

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
 * Every node stays on its floor (internet on the roof, security tools at the
 * bottom), and each floor is a ring around the one above it: gateways in the
 * middle, then networks, devices, people and tools. A crowded floor adds
 * lanes outward. The internet floats outside the outer ring, so looking
 * straight down shows clean, separate orbits. No physics: the same data always
 * gives the same building, in one pass even for big networks.
 * shortcut: a new device on a floor shifts the slots after it; keep the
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
  const byZoneThenId = (a: NetworkTopologyNode, b: NetworkTopologyNode) =>
    ZONE_ORDER.indexOf(a.zone) - ZONE_ORDER.indexOf(b.zone) || a.id.localeCompare(b.id);

  const positions = new Map<string, Vec3>();
  let outer = -1; // radius of the outermost lane so far; -1 until something is placed
  RING_TIERS.forEach((tier, t) => {
    const floor = floors.get(tier);
    if (!floor) return;
    const sorted = floor.slice().sort(byZoneThenId);
    let r = outer < 0 ? (sorted.length === 1 ? 0 : RING_GAP) : outer + RING_GAP;
    for (let i = 0; i < sorted.length; ) {
      const lane = sorted.slice(i, i + (r === 0 ? 1 : Math.max(1, Math.floor((TAU * r) / NODE_SPACING))));
      // Floors start at different angles, so single nodes do not line up on one spoke.
      lane.forEach((node, k) => {
        const a = t * 0.9 + (k / lane.length) * TAU;
        positions.set(node.id, { x: Math.cos(a) * r, y: TIER_HEIGHT[tier], z: Math.sin(a) * r });
      });
      i += lane.length;
      outer = r;
      r += r === 0 ? RING_GAP : LANE_GAP;
    }
  });
  const sky = (floors.get('internet') || []).slice().sort(byZoneThenId);
  sky.forEach((node, k) => {
    positions.set(node.id, {
      x: (k - (sky.length - 1) / 2) * NODE_SPACING * 1.5,
      y: TIER_HEIGHT.internet,
      z: -(Math.max(outer, 0) + RING_GAP),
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

const nowMs = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

type Screen = { sx: number; sy: number; depth: number };

export const NetworkScene3D = forwardRef<SceneHandle, NetworkScene3DProps>(function NetworkScene3D(
  {
    nodes,
    edges,
    width,
    height,
    selectedId,
    onSelect,
    onHover,
    showMonitoring = false,
    topDown = false,
    animate = false,
    onUnsupported,
  },
  ref,
) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const readoutRef = useRef<HTMLSpanElement | null>(null);
  const picked = useMemo(() => pickSceneNodes(nodes), [nodes]);
  const positions = useMemo(() => layoutFloors(picked.nodes), [picked.nodes]);
  const sceneEdges = useMemo(() => {
    const kept = edges.filter(
      (e) => (showMonitoring || e.kind !== 'monitors') && positions.has(endId(e.source)) && positions.has(endId(e.target)),
    );
    return kept.length > MAX_SCENE_EDGES ? kept.slice(0, MAX_SCENE_EDGES) : kept;
  }, [edges, positions, showMonitoring]);
  const detail = picked.nodes.length <= DETAIL_LIMIT;
  const pitchGoal = topDown ? TOP_PITCH : DEFAULT_PITCH;

  const camRef = useRef<Camera>(fitCamera(positions.values(), width, height, DEFAULT_YAW, pitchGoal));
  const projectedRef = useRef<ProjectedNode[]>([]);
  const hoverRef = useRef<string | null>(null);
  const frameRef = useRef<number | null>(null);
  const failedRef = useRef(false);
  const lastInputRef = useRef(nowMs());
  const lastFrameRef = useRef(0);
  const draggingRef = useRef(false);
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

  /** Frame everything from the given angle, gliding there unless motion is off. */
  const fit = (animated: boolean, yaw = camRef.current.yaw, pitch = camRef.current.pitch) => {
    lastInputRef.current = nowMs();
    const goal = fitCamera(positions.values(), width, height, yaw, pitch);
    if (!animated || motionReduced() || typeof requestAnimationFrame !== 'function') {
      camRef.current = goal;
      requestDraw();
      return;
    }
    const start = { ...camRef.current, target: { ...camRef.current.target } };
    // Turn the short way round, however far the orbit has spun.
    let turnBy = (goal.yaw - start.yaw) % TAU;
    if (turnBy > Math.PI) turnBy -= TAU;
    if (turnBy < -Math.PI) turnBy += TAU;
    const began = nowMs();
    const step = (now: number) => {
      const t = Math.min((now - began) / 350, 1);
      const k = 1 - (1 - t) ** 3;
      const mix = (a: number, b: number) => a + (b - a) * k;
      camRef.current = {
        yaw: start.yaw + turnBy * k,
        pitch: mix(start.pitch, goal.pitch),
        dist: mix(start.dist, goal.dist),
        target: { x: mix(start.target.x, goal.target.x), y: mix(start.target.y, goal.target.y), z: mix(start.target.z, goal.target.z) },
      };
      drawRef.current();
      if (t < 1 && !failedRef.current) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };
  const resetView = () => fit(true, DEFAULT_YAW, pitchGoal);

  useImperativeHandle(ref, () => ({ fit: () => fit(true) }));

  // A different set of systems (new org, filters) gets re-framed; a live
  // refresh of the same systems keeps the camera where the user left it.
  // A new canvas size (first measure, full screen) re-frames too.
  const layoutKey = useMemo(() => Array.from(positions.keys()).sort().join('|'), [positions]);
  useEffect(() => {
    fit(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layoutKey, width, height]);

  // 2D orbital and 3D spatial are two angles on the same scene.
  const firstAngle = useRef(true);
  useEffect(() => {
    if (firstAngle.current) {
      firstAngle.current = false;
      return;
    }
    fit(true, camRef.current.yaw, pitchGoal);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topDown]);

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

      const now = nowMs();
      const moving = animate && detail && !motionReduced();
      const dt = lastFrameRef.current ? Math.min(now - lastFrameRef.current, 100) : 0;
      lastFrameRef.current = now;
      if (moving && !selectedId && !hoverRef.current && !draggingRef.current && now - lastInputRef.current > ORBIT_IDLE_MS) {
        camRef.current = { ...camRef.current, yaw: camRef.current.yaw + dt * ORBIT_SPEED };
      }
      const cam = camRef.current;
      const project = (p: Vec3) => projectPoint(p, cam, width, height);
      const ring = (r: number, y: number, cx = 0, cz = 0, steps = 48) => {
        const pts: Screen[] = [];
        for (let i = 0; i <= steps; i += 1) {
          const a = (i / steps) * TAU;
          const s = project({ x: cx + Math.cos(a) * r, y, z: cz + Math.sin(a) * r });
          if (s) pts.push(s);
        }
        return pts;
      };
      const trace = (pts: Array<{ sx: number; sy: number }>) => {
        ctx.beginPath();
        pts.forEach((s, i) => (i === 0 ? ctx.moveTo(s.sx, s.sy) : ctx.lineTo(s.sx, s.sy)));
        ctx.closePath();
      };
      /** A box standing on (x, y, z): far faces first, so near ones cover them. */
      const box = (x: number, y: number, z: number, w: number, d: number, h: number, top: string, left: string, right: string, edge: string | null) => {
        const hw = w / 2, hd = d / 2;
        const c = [
          project({ x: x - hw, y, z: z - hd }), project({ x: x + hw, y, z: z - hd }),
          project({ x: x + hw, y, z: z + hd }), project({ x: x - hw, y, z: z + hd }),
          project({ x: x - hw, y: y + h, z: z - hd }), project({ x: x + hw, y: y + h, z: z - hd }),
          project({ x: x + hw, y: y + h, z: z + hd }), project({ x: x - hw, y: y + h, z: z + hd }),
        ];
        if (c.some((s) => !s)) return;
        const pts = c as Screen[];
        const faces: Array<[number, number, number, number, string]> = [
          [0, 1, 5, 4, left], [1, 2, 6, 5, right], [2, 3, 7, 6, left], [3, 0, 4, 7, right], [4, 5, 6, 7, top],
        ];
        faces
          .map((f) => ({ f, depth: (pts[f[0]].depth + pts[f[2]].depth) / 2 }))
          .sort((a, b) => b.depth - a.depth)
          .forEach(({ f }) => {
            trace([pts[f[0]], pts[f[1]], pts[f[2]], pts[f[3]]]);
            ctx.fillStyle = f[4];
            ctx.fill();
            if (edge) {
              ctx.strokeStyle = edge;
              ctx.lineWidth = 1;
              ctx.stroke();
            }
          });
      };
      const drawModel = (node: NetworkTopologyNode, p: Vec3, accent: string, edge: string) => {
        const { x, y, z } = p;
        switch (modelOf(node)) {
          case 'rack': // a server cabinet with a lit top
            box(x, y, z, 16, 16, 28, BODY_TOP, BODY_LEFT, BODY_RIGHT, edge);
            box(x, y + 28, z, 11, 11, 3, accent, withAlpha(accent, 0.7), withAlpha(accent, 0.5), null);
            break;
          case 'switch': // a switch with its port strip lit
            box(x, y, z, 18, 11, 8, BODY_TOP, BODY_LEFT, BODY_RIGHT, edge);
            box(x, y + 8, z, 14, 7, 1, accent, accent, accent, null);
            break;
          case 'vault':
            box(x, y, z, 16, 16, 16, BODY_TOP, BODY_LEFT, BODY_RIGHT, edge);
            break;
          case 'desk': // desk and monitor
            box(x, y, z, 20, 12, 5, '#2D3A4F', '#182436', BODY_LEFT, edge);
            box(x, y + 5, z - 3, 12, 2, 8, accent, '#1F2A3C', BODY_RIGHT, null);
            break;
          case 'router': // a router and its two antennas
            box(x, y, z, 16, 11, 5, BODY_TOP, BODY_LEFT, BODY_RIGHT, edge);
            box(x - 5, y + 5, z - 3, 1.5, 1.5, 10, accent, accent, accent, null);
            box(x + 5, y + 5, z - 3, 1.5, 1.5, 10, accent, accent, accent, null);
            break;
          case 'cloud':
            box(x, y, z, 22, 14, 9, withAlpha(CLOUD, 0.42), withAlpha(CLOUD, 0.28), withAlpha('#40208D', 0.5), CLOUD);
            box(x - 4, y + 9, z, 12, 9, 6, withAlpha(CLOUD, 0.55), withAlpha(CLOUD, 0.35), withAlpha('#40208D', 0.55), CLOUD);
            break;
          default: // a person: body and head
            box(x, y, z, 8, 6, 10, accent, withAlpha(accent, 0.7), withAlpha(accent, 0.5), edge);
            box(x, y + 10, z, 5, 5, 5, SCENE.text, '#94A3B8', '#64748B', null);
        }
      };

      // Deep slate with a soft glow behind the middle.
      const glow = typeof ctx.createRadialGradient === 'function'
        ? ctx.createRadialGradient(width * 0.55, height * 0.45, 40, width * 0.55, height * 0.45, Math.max(width, height) * 0.75)
        : null;
      if (glow && typeof glow.addColorStop === 'function') {
        glow.addColorStop(0, '#0E2038');
        glow.addColorStop(0.55, SCENE.background);
        glow.addColorStop(1, '#040E1F');
        ctx.fillStyle = glow;
      } else {
        ctx.fillStyle = SCENE.background;
      }
      ctx.fillRect(0, 0, width, height);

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

      // Floors: a slab per ring in use, lowest first, with its orbit and name.
      const tierRadius = new Map<NetworkTier, number>();
      picked.nodes.forEach((node) => {
        const p = positions.get(node.id);
        const tier = nodeTier(node);
        if (!p || tier === 'internet') return;
        tierRadius.set(tier, Math.max(tierRadius.get(tier) ?? 0, Math.hypot(p.x, p.z)));
      });
      const core = RING_TIERS.find((tier) => tierRadius.has(tier));
      ctx.font = FLOOR_FONT;
      ctx.textBaseline = 'middle';
      ctx.textAlign = 'right';
      [...TIER_ORDER].reverse().forEach((tier) => {
        const radius = tierRadius.get(tier);
        if (radius === undefined) return;
        const isCore = tier === core;
        const y = TIER_HEIGHT[tier];
        trace(ring(radius + 28, y - 8));
        ctx.fillStyle = '#060E1B';
        ctx.fill();
        const rim = ring(radius + 28, y);
        trace(rim);
        ctx.fillStyle = isCore ? '#0D2920' : '#0B172A';
        ctx.fill();
        ctx.strokeStyle = isCore ? 'rgba(78, 222, 163, 0.5)' : 'rgba(123, 208, 255, 0.3)';
        ctx.lineWidth = 1.2;
        ctx.setLineDash(isCore ? [] : [5, 5]);
        ctx.stroke();
        ctx.setLineDash([]);
        if (radius > 0) {
          trace(ring(radius, y + 0.5));
          ctx.strokeStyle = 'rgba(78, 222, 163, 0.18)';
          ctx.lineWidth = 1;
          ctx.stroke();
        }
        // Name on the left edge; seen from above, the rings share that edge's height, so above each ring instead.
        const flat = cam.pitch > 1.2;
        const spot = rim.reduce<Screen | null>((best, s) => (!best || (flat ? s.sy < best.sy : s.sx < best.sx) ? s : best), null);
        if (spot) {
          ctx.fillStyle = isCore ? 'rgba(78, 222, 163, 0.75)' : 'rgba(123, 208, 255, 0.6)';
          ctx.textAlign = flat ? 'center' : 'right';
          ctx.fillText(TIER_LABELS[tier].toUpperCase(), flat ? spot.sx : Math.max(spot.sx - 8, 160), flat ? spot.sy - 8 : spot.sy);
        }
      });

      // Nodes projected once, at the middle of their model; links and picking reuse it.
      const projected: ProjectedNode[] = [];
      const screen = new Map<string, ProjectedNode>();
      picked.nodes.forEach((node) => {
        const p = positions.get(node.id);
        if (!p) return;
        const size = MODEL_SIZE[modelOf(node)];
        const s = project(detail ? { x: p.x, y: p.y + size.height / 2, z: p.z } : p);
        if (!s) return;
        const r = detail
          ? Math.min(Math.max(Math.max(size.half + 2, size.height * 0.6) * s.scale, 6), 40)
          : Math.min(Math.max(nodeRadius(node) * s.scale * 1.6, 2.5), 26);
        const entry = { node, sx: s.sx, sy: s.sy, r, depth: s.depth };
        projected.push(entry);
        screen.set(node.id, entry);
      });

      // Links, batched into one stroke per look; VPN tunnels arc over the floors.
      type Link = { a: ProjectedNode; b: ProjectedNode; c: Screen | null; color: string; bright: boolean };
      const links: Link[] = [];
      const batches = new Map<string, Link[]>();
      sceneEdges.forEach((e) => {
        const a = screen.get(endId(e.source));
        const b = screen.get(endId(e.target));
        if (!a || !b) return;
        const bright = !focus || a.node.id === focus || b.node.id === focus;
        const pa = positions.get(a.node.id)!;
        const pb = positions.get(b.node.id)!;
        const c = e.kind === 'vpn_tunnel'
          ? project({ x: (pa.x + pb.x) / 2, y: Math.max(pa.y, pb.y) + 70, z: (pa.z + pb.z) / 2 })
          : null;
        const link = { a, b, c, color: edgeColor(e, SCENE), bright };
        links.push(link);
        const key = [link.color, e.kind === 'exposed_to_internet' ? 1 : 0, e.kind === 'vpn_tunnel' ? 2.5 : 1.2, bright ? 1 : 0].join('|');
        const list = batches.get(key);
        if (list) list.push(link);
        else batches.set(key, [link]);
      });
      batches.forEach((list, key) => {
        const [color, dashed, lineWidth, bright] = key.split('|');
        ctx.beginPath();
        list.forEach(({ a, b, c }) => {
          ctx.moveTo(a.sx, a.sy);
          if (c) ctx.quadraticCurveTo(c.sx, c.sy, b.sx, b.sy);
          else ctx.lineTo(b.sx, b.sy);
        });
        ctx.strokeStyle = color;
        ctx.globalAlpha = bright === '1' ? (focus ? 0.95 : 0.6) : 0.12;
        ctx.lineWidth = Number(lineWidth) * (bright === '1' && focus ? 1.5 : 1);
        ctx.setLineDash(dashed === '1' ? [5, 4] : []);
        ctx.stroke();
      });
      ctx.setLineDash([]);
      ctx.globalAlpha = 1;

      // Traffic dots: decoration only, they say nothing about real traffic.
      if (moving) {
        links
          .filter((l) => l.bright)
          .slice(0, MAX_PACKETS)
          .forEach(({ a, b, c, color }, i) => {
            const t = (now * 0.00045 + i * 0.23) % 1;
            const u = 1 - t;
            const x = c ? u * u * a.sx + 2 * u * t * c.sx + t * t * b.sx : a.sx + (b.sx - a.sx) * t;
            const y = c ? u * u * a.sy + 2 * u * t * c.sy + t * t * b.sy : a.sy + (b.sy - a.sy) * t;
            ctx.beginPath();
            ctx.arc(x, y, 4.5, 0, TAU);
            ctx.fillStyle = withAlpha(color, 0.27);
            ctx.fill();
            ctx.beginPath();
            ctx.arc(x, y, 2.2, 0, TAU);
            ctx.fillStyle = '#FFFFFF';
            ctx.fill();
          });
      }

      // Nodes, far to near, so closer ones cover the ones behind.
      projected.sort((a, b) => b.depth - a.depth);
      projected.forEach(({ node, sx, sy, r }) => {
        const p = positions.get(node.id)!;
        const accent = ZONE_COLORS[node.zone] || SCENE.mutedText;
        const status = statusColor(node.status, SCENE);
        ctx.globalAlpha = lit(node.id) ? 1 : 0.22;
        if (node.id === selectedId) {
          const half = detail ? MODEL_SIZE[modelOf(node)].half : 6;
          trace(ring(half + 8 + (moving ? Math.sin(now * 0.004) * 2 : 0), p.y + 0.5, p.x, p.z, 24));
          ctx.strokeStyle = SCENE.emerald;
          ctx.lineWidth = 2;
          ctx.stroke();
        }
        if (detail) {
          drawModel(node, p, accent, status);
          // Status light on top, so status never depends on the outline alone.
          const top = project({ x: p.x, y: p.y + MODEL_SIZE[modelOf(node)].height + 2, z: p.z });
          if (top) {
            ctx.beginPath();
            ctx.arc(top.sx, top.sy, 2.5, 0, TAU);
            ctx.fillStyle = status;
            ctx.fill();
          }
        } else {
          ctx.beginPath();
          ctx.arc(sx, sy, r, 0, TAU);
          ctx.fillStyle = accent;
          ctx.fill();
          ctx.lineWidth = Math.max(1.5, r * 0.3);
          ctx.strokeStyle = status;
          ctx.stroke();
        }
      });
      ctx.globalAlpha = 1;

      // Name tags: focus first, then what needs attention, then front to
      // back. A tag that would overlap one already drawn is skipped.
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      const priority = (n: NetworkTopologyNode) => (n.id === focus ? 0 : n.status === 'attention' || n.status === 'error' ? 1 : 2);
      const candidates = projected
        .filter((p) => lit(p.node.id))
        .sort((a, b) => priority(a.node) - priority(b.node) || a.depth - b.depth);
      const taken: Array<[number, number, number, number]> = [];
      for (const { node } of candidates) {
        if (taken.length >= MAX_TAGS) break;
        const p = positions.get(node.id)!;
        const anchor = project({ x: p.x, y: p.y + (detail ? MODEL_SIZE[modelOf(node)].height + 6 : 8), z: p.z });
        if (!anchor) continue;
        const name = clip(node.label, 24);
        const sub = clip(node.sublabel || TYPE_LABELS[node.type] || node.type, 28);
        ctx.font = LABEL_FONT;
        const nameW = ctx.measureText(name).width;
        ctx.font = MONO_FONT;
        const subW = ctx.measureText(sub).width;
        const w = Math.max(nameW, subW, 48) + 16;
        const tag: [number, number, number, number] = [anchor.sx - w / 2, anchor.sy - 32, w, 28];
        if (taken.some(([x, y, bw, bh]) => tag[0] < x + bw && x < tag[0] + tag[2] && tag[1] < y + bh && y < tag[1] + tag[3])) continue;
        taken.push(tag);
        const isSelected = node.id === selectedId;
        const status = node.status === 'unknown' ? SCENE.mutedText : statusColor(node.status, SCENE);
        ctx.beginPath();
        if (typeof ctx.roundRect === 'function') ctx.roundRect(tag[0], tag[1], w, 28, 6);
        else ctx.rect(tag[0], tag[1], w, 28);
        ctx.fillStyle = isSelected ? 'rgba(17, 28, 45, 0.96)' : 'rgba(17, 28, 45, 0.86)';
        ctx.fill();
        ctx.lineWidth = isSelected ? 1.5 : 1;
        ctx.strokeStyle = isSelected ? SCENE.emerald : node.status === 'healthy' || node.status === 'unknown' ? SCENE.edge : status;
        ctx.stroke();
        ctx.font = LABEL_FONT;
        ctx.fillStyle = SCENE.text;
        ctx.fillText(name, anchor.sx, tag[1] + 10);
        ctx.font = MONO_FONT;
        ctx.fillStyle = status;
        ctx.fillText(sub, anchor.sx, tag[1] + 21);
      }

      if (readoutRef.current) {
        const deg = (rad: number) => ((Math.round((rad * 180) / Math.PI) % 360) + 360) % 360;
        readoutRef.current.textContent = cam.pitch > 1.35 ? '2D ORBITAL · TOP' : `3D SPATIAL · ${deg(cam.yaw)}° / ${deg(cam.pitch)}°`;
      }

      projectedRef.current = projected;
      if (moving) requestDraw();
    } catch (err) {
      fail(err);
    }
  };

  // Redraw whenever anything the picture depends on changes.
  useEffect(() => {
    requestDraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [width, height, selectedId, sceneEdges, positions, animate, topDown]);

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
    lastInputRef.current = nowMs();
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
      lastInputRef.current = nowMs();
      canvas.focus({ preventScroll: true });
      drag = { x: e.clientX, y: e.clientY, moved: false };
      draggingRef.current = true;
      try {
        canvas.setPointerCapture(e.pointerId);
      } catch {
        // Synthetic events have no capturable pointer.
      }
    };
    const onMove = (e: PointerEvent) => {
      lastInputRef.current = nowMs();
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
      draggingRef.current = false;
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
        '0': () => resetView(),
        Escape: () => callbacks.current.onSelect(null),
      };
      const action = actions[e.key];
      if (!action) return;
      lastInputRef.current = nowMs();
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
  }, [positions, pitchGoal]);

  const control =
    'h-8 rounded-lg border border-white/10 bg-[#111C2D]/90 px-2 text-xs font-bold text-[#D8E3FB] hover:border-[#4EDEA3] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#4EDEA3]';

  return (
    <div className="relative h-full w-full">
      <canvas
        ref={canvasRef}
        data-testid="network-map-scene"
        tabIndex={0}
        role="img"
        aria-label={`3D map of ${picked.nodes.length} systems in rings: gateways in the middle, then networks, devices, people and the security tools watching them. Drag or use the arrow keys to turn it, plus and minus to zoom, 0 to reset. The list view shows the same systems as text.`}
        className="block touch-none outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ready-emerald"
        style={{ width, height, cursor: 'grab' }}
      />
      <div className="absolute bottom-3 right-3 flex flex-col items-end gap-2">
        <p className="pointer-events-none hidden rounded-full border border-white/10 bg-[#111C2D]/90 px-3 py-1 text-[11px] text-[#BBCABF] md:block">
          <span ref={readoutRef} className="font-mono text-[#4EDEA3]" />
          <span className="hidden xl:inline"> · Drag to turn · click the map, then scroll to zoom · click anything to open it</span>
        </p>
        <div className="flex items-center gap-1">
          <button type="button" onClick={() => zoomBy(1 / 1.25)} aria-label="Zoom in" className={`${control} w-8`}>
            +
          </button>
          <button type="button" onClick={() => zoomBy(1.25)} aria-label="Zoom out" className={`${control} w-8`}>
            −
          </button>
          <button type="button" onClick={resetView} className={control}>
            Reset view
          </button>
        </div>
      </div>
      {nodes.length === 0 && (
        <p className="absolute inset-0 flex items-center justify-center text-sm text-[#BBCABF]">
          No systems match these filters.
        </p>
      )}
      {picked.hidden > 0 && (
        <p
          data-testid="network-map-scene-note"
          className="absolute left-3 top-12 max-w-xs rounded-md bg-[#111C2D]/90 px-2 py-1 text-[11px] text-[#BBCABF]"
        >
          Showing {picked.nodes.length.toLocaleString()} of {nodes.length.toLocaleString()} systems, the ones that need
          attention first. Filter by zone or status, or use the list, to see the rest.
        </p>
      )}
    </div>
  );
});

export default NetworkScene3D;
