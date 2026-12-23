import type { GEdge, GNode } from "./api";

/** Rangement en cercles : l'entité la plus reliée au centre, ses voisines autour, par secteurs. Groupes séparés côte à côte. */
export function tidy(nodes: GNode[], edges: GEdge[]): Map<string, { x: number; y: number }> {
  const near = new Map<string, Set<string>>(nodes.map((n) => [n.id, new Set()]));
  for (const e of edges) if (near.has(e.source) && near.has(e.target) && e.source !== e.target) { near.get(e.source)!.add(e.target); near.get(e.target)!.add(e.source); }
  const pos = new Map<string, { x: number; y: number }>();
  const seen = new Set<string>();
  const byDegree = [...nodes].sort((a, b) => near.get(b.id)!.size - near.get(a.id)!.size);
  const alone = byDegree.filter((n) => near.get(n.id)!.size === 0);
  let left = 0;
  for (const root of byDegree) {
    if (seen.has(root.id) || near.get(root.id)!.size === 0) continue;
    const kids = new Map<string, string[]>(), depth = new Map([[root.id, 0]]), order = [root.id];
    seen.add(root.id);
    for (let i = 0; i < order.length; i++) {
      const next = [...near.get(order[i])!].filter((k) => !seen.has(k));
      next.forEach((k) => { seen.add(k); depth.set(k, depth.get(order[i])! + 1); order.push(k); });
      kids.set(order[i], next);
    }
    const leaves = new Map<string, number>();
    for (const id of [...order].reverse()) leaves.set(id, kids.get(id)!.reduce((s, k) => s + leaves.get(k)!, 0) || 1);
    // rayon assez grand pour que les étiquettes (240 px) d'un même cercle ne se recouvrent pas
    const levels: number[] = [];
    order.forEach((id) => { levels[depth.get(id)!] = (levels[depth.get(id)!] ?? 0) + 1; });
    const radius = [0];
    for (let d = 1; d < levels.length; d++) radius[d] = Math.max(radius[d - 1] + 280, (levels[d] * 290) / (2 * Math.PI));
    const R = radius[radius.length - 1];
    const angle = new Map([[root.id, [0, 2 * Math.PI] as [number, number]]]);
    for (const id of order) {
      const [a, b] = angle.get(id)!, r = radius[depth.get(id)!];
      pos.set(id, { x: left + R + r * Math.cos((a + b) / 2), y: r * Math.sin((a + b) / 2) });
      let at = a;
      for (const k of kids.get(id)!) { const w = ((b - a) * leaves.get(k)!) / leaves.get(id)!; angle.set(k, [at, at + w]); at += w; }
    }
    left += 2 * R + 400;
  }
  const cols = Math.max(1, Math.ceil(Math.sqrt(alone.length)));
  alone.forEach((n, k) => pos.set(n.id, { x: left + 270 * (k % cols), y: 110 * Math.floor(k / cols) - 55 * cols }));
  return pos;
}
