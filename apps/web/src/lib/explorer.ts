import type { components } from "./api-types";
export type Span = components["schemas"]["SpanOut"];
export type SpanNode = { span: Span; children: SpanNode[]; depth: number };
export function buildSpanTree(spans: Span[]): SpanNode[] {
  const map = new Map<string, SpanNode>();
  for (const span of spans) map.set(span.span_id, { span, children: [], depth: 0 });
  const roots: SpanNode[] = [];
  for (const node of map.values()) {
    const parent = node.span.parent_span_id ? map.get(node.span.parent_span_id) : undefined;
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  const walk = (node: SpanNode, depth: number) => {
    node.depth = depth;
    node.children.sort((a, b) => a.span.started_at.localeCompare(b.span.started_at));
    node.children.forEach((child) => walk(child, depth + 1));
  };
  roots.forEach((root) => walk(root, 0));
  return roots.sort((a, b) => a.span.started_at.localeCompare(b.span.started_at));
}
export function flattenTree(nodes: SpanNode[]): SpanNode[] {
  return nodes.flatMap((node) => [node, ...flattenTree(node.children)]);
}
export function visibleTreeNodes(nodes: SpanNode[], closed: Set<string>) {
  const all = flattenTree(nodes);
  return all.filter((node) => {
    let parent = node.span.parent_span_id;
    while (parent) {
      if (closed.has(parent)) return false;
      parent = all.find((item) => item.span.span_id === parent)?.span.parent_span_id ?? null;
    }
    return true;
  });
}
export function spanDepth(spans: Span[], spanId: string) {
  const byId = new Map(spans.map((span) => [span.span_id, span]));
  let depth = 0,
    parent = byId.get(spanId)?.parent_span_id;
  while (parent && byId.has(parent)) {
    depth++;
    parent = byId.get(parent)?.parent_span_id ?? null;
  }
  return depth;
}
export function waterfallLayout(spans: Span[], rootStart: string, rootDuration: number) {
  return spans.map((span) => {
    const offset = Math.max(0, new Date(span.started_at).getTime() - new Date(rootStart).getTime());
    return {
      span_id: span.span_id,
      offset_ms: offset,
      left_pct: rootDuration ? Math.min(100, (offset / rootDuration) * 100) : 0,
      width_pct: rootDuration ? Math.max((span.duration_ms / rootDuration) * 100, 0.8) : 0.8,
      duration_ms: span.duration_ms,
    };
  });
}
