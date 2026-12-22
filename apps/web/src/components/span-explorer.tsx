"use client";
import { useMemo, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { buildSpanTree, flattenTree, visibleTreeNodes, type Span } from "@/lib/explorer";
import { duration, utc, tokens } from "@/lib/format";
import { Status } from "./status";
export function SpanExplorer({
  spans,
  rootStart,
  rootDuration,
  traceId,
}: {
  spans: Span[];
  rootStart: string;
  rootDuration: number;
  traceId: string;
}) {
  const pathname = usePathname(),
    params = useSearchParams();
  // Selection lives in the URL (?span=) so links work before hydration and survive reloads.
  const selected = params.get("span");
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const tree = useMemo(() => buildSpanTree(spans), [spans]);
  const all = flattenTree(tree);
  const visible = visibleTreeNodes(tree, closed);
  const spanHref = (id: string) => {
    const p = new URLSearchParams(params.toString());
    p.set("span", id);
    return `${pathname}?${p.toString()}`;
  };
  const span = all.find((n) => n.span.span_id === selected)?.span;
  return (
    <div className="explorer">
      <section className="waterfall-panel">
        <div className="panel-title">
          <div>
            <h2>Span timeline</h2>
            <p>Each operation has its own row; siblings may overlap.</p>
          </div>
          <div className="scale-label">
            ROOT DURATION <b>{duration(rootDuration)}</b>
          </div>
        </div>
        <div className="timeline-axis">
          <span>0 ms</span>
          <span>{duration(rootDuration / 2)}</span>
          <span>{duration(rootDuration)}</span>
        </div>
        {visible.map((n) => {
          const offset = Math.max(
              0,
              new Date(n.span.started_at).getTime() - new Date(rootStart).getTime(),
            ),
            left = rootDuration ? Math.min(100, (offset / rootDuration) * 100) : 0,
            width = rootDuration ? Math.max((n.span.duration_ms / rootDuration) * 100, 0.8) : 0.8;
          return (
            <div
              key={n.span.span_id}
              className={`span-row ${selected === n.span.span_id ? "selected" : ""}`}
            >
              <div className="span-row-name" style={{ paddingLeft: `${n.depth * 20}px` }}>
                {n.children.length > 0 && (
                  <button
                    className="tree-toggle"
                    aria-label={`${closed.has(n.span.span_id) ? "Expand" : "Collapse"} ${n.span.name}`}
                    aria-expanded={!closed.has(n.span.span_id)}
                    onClick={() =>
                      setClosed((prev) => {
                        const next = new Set(prev);
                        if (next.has(n.span.span_id)) next.delete(n.span.span_id);
                        else next.add(n.span.span_id);
                        return next;
                      })
                    }
                  >
                    {closed.has(n.span.span_id) ? "+" : "−"}
                  </button>
                )}
                <Link
                  className="span-name-button"
                  role="button"
                  aria-pressed={selected === n.span.span_id}
                  href={spanHref(n.span.span_id)}
                  replace
                  scroll={false}
                >
                  {n.span.name}
                </Link>
              </div>
              <Link
                aria-label={`${n.span.name}, ${duration(n.span.duration_ms)}`}
                className={`timeline-track ${selected === n.span.span_id ? "track-selected" : ""}`}
                href={spanHref(n.span.span_id)}
                replace
                scroll={false}
              >
                <span
                  className={`timeline-bar ${n.span.status === "error" ? "bar-error" : ""}`}
                  style={{ left: `${left}%`, width: `${width}%` }}
                  title={duration(n.span.duration_ms)}
                />
              </Link>
              <span className="row-duration">{duration(n.span.duration_ms)}</span>
            </div>
          );
        })}
        <div className="timeline-foot">
          <span>
            Showing {visible.length} of {spans.length} spans
          </span>
          <a href={`/api/tp/v1/traces/${traceId}`} download={`${traceId}.json`}>
            Download JSON ↓
          </a>
        </div>
      </section>
      <aside className="span-detail">
        <div className="detail-eyebrow">SELECTED SPAN</div>
        {span ? (
          <>
            <div className="detail-heading">
              <div className="span-kind-icon">
                {span.kind === "llm" ? "✦" : span.kind === "tool" ? "⌘" : "◇"}
              </div>
              <div>
                <h2>{span.name}</h2>
                <p>{span.kind} operation</p>
              </div>
            </div>
            <div className="detail-status">
              <Status value={span.status} />
            </div>
            <dl className="detail-list">
              <dt>Duration</dt>
              <dd>{duration(span.duration_ms)}</dd>
              <dt>Offset from root</dt>
              <dd>
                {duration(new Date(span.started_at).getTime() - new Date(rootStart).getTime())}
              </dd>
              <dt>Started</dt>
              <dd>{utc(span.started_at)}</dd>
              <dt>Ended</dt>
              <dd>{utc(span.ended_at)}</dd>
              <dt>Parent</dt>
              <dd>
                {span.parent_span_id ? (
                  <Link
                    className="parent-link"
                    href={spanHref(span.parent_span_id!)}
                    replace
                    scroll={false}
                  >
                    {all.find((n) => n.span.span_id === span.parent_span_id)?.span.name ??
                      span.parent_span_id}
                  </Link>
                ) : (
                  "Root span"
                )}
              </dd>
              <dt>Model</dt>
              <dd>{span.model ?? "—"}</dd>
              <dt>Input tokens</dt>
              <dd>{tokens(span.input_tokens)}</dd>
              <dt>Output tokens</dt>
              <dd>{tokens(span.output_tokens)}</dd>
              {span.error_type && (
                <>
                  <dt>Safe error type</dt>
                  <dd className="error-text">{span.error_type}</dd>
                </>
              )}
            </dl>
          </>
        ) : (
          <div className="detail-empty">Select a span to inspect its timing and metadata.</div>
        )}
      </aside>
    </div>
  );
}
