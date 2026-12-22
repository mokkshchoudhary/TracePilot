"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import type { Notification, Page } from "@/lib/incidents";
import { csrfHeader } from "@/lib/csrf";

export function NotificationBell() {
  const [items, setItems] = useState<Notification[]>([]);
  const [count, setCount] = useState<number | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  async function refresh() {
    setLoading(true);
    try {
      const response = await fetch("/api/tp/v1/notifications?limit=8", { cache: "no-store" });
      if (!response.ok) throw new Error("Notifications unavailable");
      const data = (await response.json()) as Page<Notification> & { unread_count: number };
      setItems(data.items);
      setCount(data.unread_count);
      setError("");
    } catch {
      setError("Notifications are unavailable.");
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    const initial = window.setTimeout(() => void refresh(), 0);
    const timer = window.setInterval(() => void refresh(), 30_000);
    return () => {
      clearTimeout(initial);
      clearInterval(timer);
    };
  }, []);
  async function markRead(item: Notification) {
    const response = await fetch(`/api/tp/v1/notifications/${item.id}/read`, {
      method: "POST",
      headers: csrfHeader(document.cookie),
    });
    if (response.ok) await refresh();
    else setError("Could not mark notification as read. Retry.");
  }
  return (
    <div className="notification-wrap">
      <button
        className="notification-trigger"
        aria-label={count === null ? "Notifications" : `Notifications, ${count} unread`}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        ♧
        {count !== null && count > 0 && (
          <span className="notification-count">{count > 99 ? "99+" : count}</span>
        )}
      </button>
      {open && (
        <section className="notification-menu" aria-label="Notifications">
          <header>
            <strong>Notifications</strong>
            <button className="text-button" onClick={() => void refresh()}>
              Refresh
            </button>
          </header>
          {error && (
            <p role="alert">
              {error}{" "}
              <button className="text-button" onClick={() => void refresh()}>
                Retry
              </button>
            </p>
          )}
          {loading && (
            <p className="muted" role="status">
              Loading notifications…
            </p>
          )}
          {!loading && !error && items.length === 0 && (
            <p className="muted">No notifications yet.</p>
          )}
          {items.map((item) => (
            <div
              className={item.read_at ? "notification-item" : "notification-item unread"}
              key={item.id}
            >
              <Link href={`/incidents/${item.incident_id}`} onClick={() => setOpen(false)}>
                {item.event} · {new Date(item.created_at).toLocaleString()}
              </Link>
              {!item.read_at && (
                <button className="text-button" onClick={() => void markRead(item)}>
                  Mark read
                </button>
              )}
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
