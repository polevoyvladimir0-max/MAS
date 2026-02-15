"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/* ── Types ─────────────────────────────────────────────────────────────────── */

interface EncounterData {
  id: string;
  clinic_id: string;
  patient_id: string | null;
  doctor_id: string | null;
  status: string;
  qr_token: string;
  created_at: string;
}

type PageStatus =
  | "loading"
  | "ready"       // scheduled, agent connected
  | "no_agent"    // scheduled but agent offline
  | "recording"
  | "processing"
  | "error"
  | "offline";

/* ── Config ────────────────────────────────────────────────────────────────── */

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
const AGENT_POLL_MS = 5_000;

/* ── Helpers ───────────────────────────────────────────────────────────────── */

function formatTimer(seconds: number): string {
  const m = Math.floor(seconds / 60)
    .toString()
    .padStart(2, "0");
  const s = (seconds % 60).toString().padStart(2, "0");
  return `${m}:${s}`;
}

function statusLabel(s: PageStatus): string {
  switch (s) {
    case "loading":    return "Загрузка...";
    case "ready":      return "Готов к записи";
    case "no_agent":   return "Агент не подключён";
    case "recording":  return "Идёт запись";
    case "processing": return "Обработка...";
    case "error":      return "Ошибка";
    case "offline":    return "Нет связи с сервером";
  }
}

function statusDot(s: PageStatus): string {
  switch (s) {
    case "ready":      return "bg-emerald-500";
    case "recording":  return "bg-red-500 animate-pulse";
    case "processing": return "bg-amber-500 animate-pulse";
    case "no_agent":   return "bg-gray-400";
    default:           return "bg-gray-400";
  }
}

/* ── Component ─────────────────────────────────────────────────────────────── */

export default function RemotePage({
  params,
}: {
  params: { token: string };
}) {
  const { token } = params;

  const [encounter, setEncounter] = useState<EncounterData | null>(null);
  const [pageStatus, setPageStatus] = useState<PageStatus>("loading");
  const [agentConnected, setAgentConnected] = useState(false);
  const [timerSec, setTimerSec] = useState(0);
  const [toast, setToast] = useState<string | null>(null);

  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  /* Show toast for N seconds */
  const showToast = useCallback((msg: string, durationMs = 4000) => {
    setToast(msg);
    setTimeout(() => setToast(null), durationMs);
  }, []);

  /* Fetch encounter on mount */
  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const res = await fetch(`${API_BASE}/encounters/${token}`);
        if (!res.ok) {
          setPageStatus("error");
          showToast("Не удалось загрузить данные приёма");
          return;
        }
        const data: EncounterData = await res.json();
        if (!cancelled) {
          setEncounter(data);
          // Derive initial page status from encounter.status
          if (data.status === "recording") {
            setPageStatus("recording");
          } else if (data.status === "processing" || data.status === "draft_ready" || data.status === "approved") {
            setPageStatus("processing");
          } else {
            setPageStatus("ready");
          }
        }
      } catch {
        if (!cancelled) {
          setPageStatus("offline");
          showToast("Нет связи с сервером");
        }
      }
    }

    load();
    return () => { cancelled = true; };
  }, [token, showToast]);

  /* Poll agent-status */
  useEffect(() => {
    const interval = setInterval(async () => {
      try {
        const res = await fetch(`${API_BASE}/encounters/${token}/agent-status`);
        if (res.ok) {
          const { connected } = await res.json();
          setAgentConnected(connected);
          setPageStatus((prev) => {
            if (prev === "offline") return connected ? "ready" : "no_agent";
            if (prev === "ready" && !connected) return "no_agent";
            if (prev === "no_agent" && connected) return "ready";
            return prev;
          });
        }
      } catch {
        setPageStatus("offline");
      }
    }, AGENT_POLL_MS);
    return () => clearInterval(interval);
  }, [token]);

  /* Recording timer */
  useEffect(() => {
    if (pageStatus === "recording") {
      setTimerSec(0);
      timerRef.current = setInterval(() => {
        setTimerSec((t) => t + 1);
      }, 1000);
    } else {
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [pageStatus]);

  /* ── Actions ──────────────────────────────────────────────────────────────── */

  async function handleStart() {
    try {
      const res = await fetch(
        `${API_BASE}/encounters/${token}/record/start`,
        { method: "POST" }
      );
      if (res.ok) {
        const data: EncounterData = await res.json();
        setEncounter(data);
        setPageStatus("recording");
      } else if (res.status === 503) {
        showToast("Агент записи не подключён. Проверьте мини-ПК.");
        setPageStatus("no_agent");
      } else if (res.status === 409) {
        const err = await res.json();
        showToast(err.detail ?? "Невозможно начать запись");
      } else {
        showToast("Ошибка при начале записи");
      }
    } catch {
      setPageStatus("offline");
      showToast("Нет связи с сервером");
    }
  }

  async function handleStop() {
    try {
      const res = await fetch(
        `${API_BASE}/encounters/${token}/record/stop`,
        { method: "POST" }
      );
      if (res.ok) {
        const data: EncounterData = await res.json();
        setEncounter(data);
        setPageStatus("processing");
        showToast("Запись отправлена на обработку");
      } else if (res.status === 503) {
        showToast("Не удалось отправить команду агенту");
      } else {
        showToast("Ошибка при остановке записи");
      }
    } catch {
      setPageStatus("offline");
      showToast("Нет связи с сервером");
    }
  }

  /* ── Render ───────────────────────────────────────────────────────────────── */

  const isRecording = pageStatus === "recording";
  const canStart = pageStatus === "ready" && agentConnected;
  const canStop = pageStatus === "recording";
  const isDone = pageStatus === "processing";

  return (
    <div className="min-h-screen bg-gradient-to-b from-teal-50 to-white flex items-center justify-center p-4">
      <div className="w-full max-w-sm bg-white rounded-2xl shadow-lg border border-teal-100 overflow-hidden">
        {/* Header */}
        <div className="bg-gradient-to-r from-teal-600 to-teal-500 px-6 py-4 text-white">
          <h1 className="text-lg font-semibold flex items-center gap-2">
            <span className="text-xl">&#x1F9B7;</span> Dental Voice Remote
          </h1>
        </div>

        {/* Content */}
        <div className="px-6 py-5 space-y-4">
          {/* Encounter info */}
          {encounter && (
            <div className="text-sm space-y-1 text-gray-600">
              <p>
                <span className="text-gray-400">ID:</span>{" "}
                <span className="font-mono text-xs">{encounter.id.slice(0, 8)}...</span>
              </p>
              <p>
                <span className="text-gray-400">QR:</span>{" "}
                <span className="font-mono text-xs">{encounter.qr_token}</span>
              </p>
            </div>
          )}

          {/* Status line */}
          <div className="flex items-center gap-2 text-sm font-medium">
            <span className={`inline-block w-2.5 h-2.5 rounded-full ${statusDot(pageStatus)}`} />
            <span>{statusLabel(pageStatus)}</span>
            {isRecording && (
              <span className="ml-auto font-mono text-red-600 text-base">
                {formatTimer(timerSec)}
              </span>
            )}
          </div>

          {/* Main action button */}
          {!isDone && (
            <button
              onClick={isRecording ? handleStop : handleStart}
              disabled={!canStart && !canStop}
              className={`
                w-full py-4 rounded-xl text-lg font-semibold transition-all
                flex items-center justify-center gap-2
                disabled:opacity-40 disabled:cursor-not-allowed
                ${
                  isRecording
                    ? "bg-red-500 hover:bg-red-600 text-white shadow-red-200 shadow-lg"
                    : "bg-teal-600 hover:bg-teal-700 text-white shadow-teal-200 shadow-lg"
                }
              `}
            >
              {isRecording ? (
                <>
                  <span className="text-2xl">&#x23F9;&#xFE0F;</span> ОСТАНОВИТЬ
                </>
              ) : (
                <>
                  <span className="text-2xl">&#x1F399;&#xFE0F;</span> НАЧАТЬ ЗАПИСЬ
                </>
              )}
            </button>
          )}

          {isDone && (
            <div className="w-full py-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-700 text-center font-medium">
              &#x2705; Запись отправлена на обработку
            </div>
          )}

          {/* Agent indicator */}
          <div className="flex items-center gap-2 text-xs text-gray-500 pt-2 border-t border-gray-100">
            <span
              className={`inline-block w-2 h-2 rounded-full ${
                agentConnected ? "bg-emerald-500" : "bg-gray-300"
              }`}
            />
            Агент: {agentConnected ? "Подключён" : "Отключён"}
          </div>
        </div>
      </div>

      {/* Toast */}
      {toast && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 bg-gray-900 text-white px-5 py-3 rounded-xl shadow-lg text-sm max-w-xs text-center animate-fade-in z-50">
          {toast}
        </div>
      )}
    </div>
  );
}
