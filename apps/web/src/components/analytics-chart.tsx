"use client";
import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import { useRouter } from "next/navigation";
import Link from "next/link";
import type { TimeSeriesData } from "@/lib/server/api";
import { barOption, bucketTraceUrl, chartTableRows, timeSeriesOption } from "@/lib/analytics";
import type { CostGroup } from "@/lib/server/api";

export function TimeChart({ title, data }: { title: string; data: TimeSeriesData[] }) {
  const host = useRef<HTMLDivElement>(null);
  const router = useRouter();
  useEffect(() => {
    if (!host.current || !data.length) return;
    const chart = echarts.init(host.current);
    chart.setOption(timeSeriesOption(data));
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(host.current);
    chart.on("click", (event) => {
      const point = data[0]?.items[Number(event.dataIndex)];
      if (point)
        router.push(
          bucketTraceUrl(
            point.at,
            data[0].bucket,
            event.seriesName === "errors" ? "error" : undefined,
          ),
        );
    });
    return () => {
      resize.disconnect();
      chart.dispose();
    };
  }, [data, router]);
  const rows = chartTableRows(data);
  const partialBuckets = data[0]?.items.filter((item) => item.partial).length ?? 0;
  return (
    <section className="chart-card">
      <h2>{title}</h2>
      <p className="chart-summary">
        {rows.length
          ? `${rows.length} ${data[0]?.bucket} buckets. Select a point to inspect matching traces.`
          : "No buckets in this time range."}
        {partialBuckets > 0 && ` ${partialBuckets} partial: some spans have no price.`}
      </p>
      <div
        ref={host}
        className="chart-canvas"
        role="img"
        aria-label={`${title} line chart. Accessible values are in the table below.`}
      />
      <details className="chart-data">
        <summary>View chart data table</summary>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Bucket UTC</th>
                {data.map((s) => (
                  <th key={s.metric}>{s.metric}</th>
                ))}
                <th>Matching traces</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.at}>
                  <td>{r.at}</td>
                  {r.values.map((v) => (
                    <td key={v.metric}>{v.value ?? "—"}</td>
                  ))}
                  <td>
                    {data.map((s) => (
                      <Link
                        key={s.metric}
                        className="analytics-link bucket-link"
                        href={bucketTraceUrl(
                          r.at,
                          s.bucket,
                          s.metric === "errors" ? "error" : undefined,
                        )}
                      >
                        {s.metric} ↗
                      </Link>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

export function GroupChart({
  title,
  groups,
  metricName = "Priced spans",
}: {
  title: string;
  groups: CostGroup[];
  metricName?: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const router = useRouter();
  useEffect(() => {
    if (!host.current || !groups.length) return;
    const chart = echarts.init(host.current);
    chart.setOption(barOption(groups, metricName));
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(host.current);
    chart.on("click", (event) => {
      const group = groups[Number(event.dataIndex)];
      if (group) router.push(`/traces?${new URLSearchParams(group.trace_filter)}`);
    });
    return () => {
      resize.disconnect();
      chart.dispose();
    };
  }, [groups, metricName, router]);
  return (
    <section className="chart-card">
      <h2>{title}</h2>
      <p className="chart-summary">
        Bars show {metricName.toLowerCase()}. Use the group table for cost coverage and unknown
        counts.
      </p>
      <div
        ref={host}
        className="chart-canvas"
        role="img"
        aria-label={`${title} bar chart. Accessible values are in the table below.`}
      />
      <details className="chart-data">
        <summary>View chart data table</summary>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Group</th>
                <th>{metricName}</th>
                <th>Unknown spans</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <tr key={g.key}>
                  <td>{g.key}</td>
                  <td>{g.chart_value ?? g.cost.priced_span_count}</td>
                  <td>{g.cost.unpriced_span_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
