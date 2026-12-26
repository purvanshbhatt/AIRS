import { describe, expect, it } from 'vitest';
import type { NetworkTopologyNode } from '../api';
import {
  MAX_SCENE_NODES,
  fitCamera,
  layoutFloors,
  pickNode,
  pickSceneNodes,
  projectPoint,
} from '../components/network/map/NetworkScene3D';
import { TIER_HEIGHT } from '../components/network/map/palette';

const node = (id: string, type: NetworkTopologyNode['type'], zone: NetworkTopologyNode['zone'], status: NetworkTopologyNode['status'] = 'healthy'): NetworkTopologyNode => ({
  id, type, label: id, sublabel: null, status, zone, meta: { issues: [], seen_by: [], last_seen: null },
});

const sample: NetworkTopologyNode[] = [
  node('internet', 'internet', 'internet', 'unknown'),
  node('vpn-1', 'vpn', 'network'),
  node('net-1', 'network', 'network'),
  ...Array.from({ length: 40 }, (_, i) => node(`pc-${i}`, 'workstation', 'workstations', i % 7 === 0 ? 'warning' : 'healthy')),
  node('srv-1', 'server', 'servers', 'attention'),
  node('alice', 'identity', 'identity'),
  node('m365', 'connector', 'security'),
];

describe('layoutFloors', () => {
  it('puts each node on its floor at a finite, repeatable position', () => {
    const a = layoutFloors(sample);
    const b = layoutFloors([...sample].reverse());
    expect(a.size).toBe(sample.length);
    sample.forEach((n) => {
      const p = a.get(n.id)!;
      expect([p.x, p.y, p.z].every(Number.isFinite)).toBe(true);
      expect(b.get(n.id)).toEqual(p); // input order does not matter
    });
    expect(a.get('internet')!.y).toBe(TIER_HEIGHT.internet);
    expect(a.get('vpn-1')!.y).toBe(TIER_HEIGHT.edge);
    expect(a.get('srv-1')!.y).toBe(TIER_HEIGHT.systems);
    expect(a.get('alice')!.y).toBe(TIER_HEIGHT.people);
    expect(a.get('m365')!.y).toBe(TIER_HEIGHT.tools);
  });

  it('keeps nodes on one floor apart', () => {
    const positions = layoutFloors(sample);
    const floor = sample.filter((n) => n.type === 'workstation' || n.type === 'server').map((n) => positions.get(n.id)!);
    let closest = Infinity;
    for (let i = 0; i < floor.length; i += 1) {
      for (let j = i + 1; j < floor.length; j += 1) {
        closest = Math.min(closest, Math.hypot(floor[i].x - floor[j].x, floor[i].z - floor[j].z));
      }
    }
    expect(closest).toBeGreaterThan(15);
  });

  it('puts each floor on its own ring around the one above, so a top-down view keeps floors apart', () => {
    const positions = layoutFloors(sample);
    const radius = (id: string) => Math.hypot(positions.get(id)!.x, positions.get(id)!.z);
    const devices = sample.filter((n) => n.type === 'workstation' || n.type === 'server').map((n) => radius(n.id));
    expect(radius('vpn-1')).toBe(0); // the only gateway sits in the middle
    expect(radius('net-1')).toBeGreaterThan(0);
    expect(Math.min(...devices)).toBeGreaterThan(radius('net-1'));
    expect(radius('alice')).toBeGreaterThan(Math.max(...devices));
    expect(radius('m365')).toBeGreaterThan(radius('alice'));
    expect(radius('internet')).toBeGreaterThan(radius('m365')); // floats outside the outer ring
  });

  it('handles an empty map', () => {
    expect(layoutFloors([]).size).toBe(0);
    const cam = fitCamera([]);
    expect(Number.isFinite(cam.dist)).toBe(true);
  });
});

describe('camera and picking', () => {
  it('frames every node inside the canvas', () => {
    const positions = layoutFloors(sample);
    const cam = fitCamera(positions.values(), 800, 560);
    for (const p of positions.values()) {
      const s = projectPoint(p, cam, 800, 560)!;
      expect(s).not.toBeNull();
      expect(s.sx).toBeGreaterThanOrEqual(0);
      expect(s.sx).toBeLessThanOrEqual(800);
      expect(s.sy).toBeGreaterThanOrEqual(0);
      expect(s.sy).toBeLessThanOrEqual(560);
    }
  });

  it('draws the roof above the ground floor and hides points behind the camera', () => {
    const cam = { yaw: 0, pitch: 0.5, dist: 300, target: { x: 0, y: 0, z: 0 } };
    const roof = projectPoint({ x: 0, y: 100, z: 0 }, cam, 800, 600)!;
    const ground = projectPoint({ x: 0, y: -100, z: 0 }, cam, 800, 600)!;
    expect(roof.sy).toBeLessThan(ground.sy);
    expect(projectPoint({ x: 0, y: 0, z: -400 }, { ...cam, pitch: 0 }, 800, 600)).toBeNull();
  });

  it('picks the nearest node in front, and nothing on empty space', () => {
    const back = node('back', 'server', 'servers');
    const front = node('front', 'server', 'servers');
    const projected = [
      { node: back, sx: 100, sy: 100, r: 8, depth: 500 },
      { node: front, sx: 102, sy: 101, r: 8, depth: 200 },
    ];
    expect(pickNode(projected, 101, 100)?.id).toBe('front');
    expect(pickNode(projected, 300, 300)).toBeNull();
  });
});

describe('pickSceneNodes', () => {
  it('keeps small maps whole', () => {
    expect(pickSceneNodes(sample)).toEqual({ nodes: sample, hidden: 0 });
  });

  it('caps big maps and keeps what needs attention', () => {
    const big = Array.from({ length: MAX_SCENE_NODES + 500 }, (_, i) =>
      node(`n-${i}`, 'workstation', 'workstations', i >= MAX_SCENE_NODES + 490 ? 'attention' : 'healthy'),
    );
    const { nodes, hidden } = pickSceneNodes(big);
    expect(nodes).toHaveLength(MAX_SCENE_NODES);
    expect(hidden).toBe(500);
    expect(nodes.filter((n) => n.status === 'attention')).toHaveLength(10);
  });
});
