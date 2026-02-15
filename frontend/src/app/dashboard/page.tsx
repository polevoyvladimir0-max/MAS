"use client";

import { useEffect, useState, useCallback } from "react";
import Link from "next/link";
import StatusBadge from "./components/StatusBadge";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
const POLL_MS = 10_000;

interface Encounter {
  id: string;
  clinic_id: string;
  patient_id: string | null;
  doctor_id: string | null;
  status: string;
  qr_token: string;
  created_at: string;
}

interface EncounterList {
  items: Encounter[];
  total: number;
}

/* ── Helpers ──────────────────────────────────────────────────────────── */

function formatDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

function formatTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleTimeString("ru-RU", {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function needsAttention(status: string): boolean {
  return status === "draft_ready";
}

/* ── Component ────────────────────────────────────────────────────────── */

export default function DashboardPage() {
  const [encounters, setEncounters] = useState<Encounter[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchEncounters = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/encounters/`);
      if (!res.ok) {
        setError("Не удалось загрузить визиты");
        return;
      }
      const data: EncounterList = await res.json();
      setEncounters(data.items);
      setTotal(data.total);
      setError(null);
    } catch {
      setError("Нет связи с сервером");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchEncounters();
    const interval = setInterval(fetchEncounters, POLL_MS);
    return () => clearInterval(interval);
  }, [fetchEncounters]);

  /* Group encounters by date */
  const grouped: Record<string, Encounter[]> = {};
  for (const enc of encounters) {
    const dateKey = formatDate(enc.created_at);
    if (!grouped[dateKey]) grouped[dateKey] = [];
    grouped[dateKey].push(enc);
  }

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-gray-800">Визиты</h1>
        <span className="text-sm text-gray-500">
          Всего: {total}
        </span>
      </div>

      {loading && (
        <div className="text-center py-12 text-gray-400">
          <div className="animate-pulse text-lg">Загрузка...</div>
        </div>
      )}

      {error && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-4 text-red-700 text-sm">
          {error}
        </div>
      )}

      {!loading && !error && encounters.length === 0 && (
        <div className="text-center py-12 text-gray-400">
          Визитов пока нет
        </div>
      )}

      {Object.entries(grouped).map(([date, items]) => (
        <div key={date} className="mb-6">
          <h2 className="text-sm font-semibold text-gray-500 uppercase tracking-wider mb-2">
            {date}
          </h2>
          <div className="space-y-2">
            {items.map((enc) => (
              <Link
                key={enc.id}
                href={`/dashboard/encounter/${enc.id}`}
                className={`
                  block bg-white rounded-lg border p-4 transition-all hover:shadow-md
                  ${needsAttention(enc.status) ? "border-emerald-300 bg-emerald-50/30" : "border-gray-200"}
                `}
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-3">
                    <span className="text-sm text-gray-500 font-mono">
                      {formatTime(enc.created_at)}
                    </span>
                    <span className="text-sm font-medium text-gray-800">
                      ID: {enc.id.slice(0, 8)}...
                    </span>
                    {enc.patient_id && (
                      <span className="text-xs text-gray-400">
                        Пациент: {enc.patient_id.slice(0, 8)}...
                      </span>
                    )}
                  </div>
                  <StatusBadge status={enc.status} />
                </div>
              </Link>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
