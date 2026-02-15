"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import StatusBadge from "../../components/StatusBadge";
import DraftEditor from "../../components/DraftEditor";
import { apiFetch } from "@/lib/api";
const POLL_MS = 3_000;

/* ── Types ────────────────────────────────────────────────────────────── */

interface NoteData {
  id: string;
  encounter_id: string;
  status: string;
  draft_json: any | null;
  pdf_uri: string | null;
  validation_warnings: any[] | null;
  approved_at: string | null;
  signed_by: string | null;
}

interface PipelineData {
  id: string;
  status: string;
  current_step: string | null;
  error_message: string | null;
  retry_count: number;
}

interface NoteStatusResponse {
  encounter_id: string;
  encounter_status: string;
  note: NoteData | null;
  pipeline: PipelineData | null;
}

/* ── Helpers ──────────────────────────────────────────────────────────── */

const PIPELINE_STEPS: Record<string, { label: string; progress: number }> = {
  queued:          { label: "В очереди",        progress: 5 },
  vad_processing:  { label: "Обработка аудио",  progress: 25 },
  asr_running:     { label: "Распознавание",     progress: 50 },
  llm_extracting:  { label: "Извлечение данных", progress: 75 },
  validating:      { label: "Валидация",         progress: 90 },
  done:            { label: "Готово",            progress: 100 },
  error:           { label: "Ошибка",            progress: 0 },
};

/* ── Component ────────────────────────────────────────────────────────── */

export default function EncounterPage() {
  const { id: encounterId } = useParams<{ id: string }>();

  const [data, setData] = useState<NoteStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [approving, setApproving] = useState(false);
  const [showConfirmDialog, setShowConfirmDialog] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const showToast = useCallback((msg: string, dur = 4000) => {
    setToast(msg);
    setTimeout(() => setToast(null), dur);
  }, []);

  const fetchStatus = useCallback(async () => {
    try {
      const res = await apiFetch(`/encounters/${encounterId}/note-status`);
      if (!res.ok) {
        setError("Не удалось загрузить данные");
        return;
      }
      const json: NoteStatusResponse = await res.json();
      setData(json);
      setError(null);
    } catch {
      setError("Нет связи с сервером");
    } finally {
      setLoading(false);
    }
  }, [encounterId]);

  const shouldPoll = !data || !["completed", "approved"].includes(data.encounter_status ?? "");

  useEffect(() => {
    fetchStatus();
    if (!shouldPoll) return;
    const interval = setInterval(fetchStatus, POLL_MS);
    return () => clearInterval(interval);
  }, [fetchStatus, shouldPoll]);

  /* ── Approve handler ────────────────────────────────────────────────── */

  const handleApprove = useCallback(async () => {
    if (!data?.note) return;
    setApproving(true);
    setShowConfirmDialog(false);
    try {
      const res = await apiFetch(`/notes/${data.note.id}/approve`, {
        method: "POST",
      });
      if (res.ok) {
        showToast("Документ подтверждён. PDF генерируется...");
        // Refresh data
        await fetchStatus();
      } else {
        const err = await res.json();
        showToast(`Ошибка: ${err.detail ?? "Не удалось подтвердить"}`);
      }
    } catch {
      showToast("Ошибка сети");
    } finally {
      setApproving(false);
    }
  }, [data, showToast, fetchStatus]);

  /* ── Download PDF ──────────────────────────────────────────────────── */

  const handleDownloadPdf = useCallback(async () => {
    if (!data?.note) return;
    try {
      const res = await apiFetch(`/notes/${data.note.id}/pdf`);
      if (!res.ok) {
        showToast("PDF ещё не готов");
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `clinical_note_${encounterId}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      showToast("Ошибка скачивания PDF");
    }
  }, [data, encounterId, showToast]);

  /* ── Render ─────────────────────────────────────────────────────────── */

  if (loading) {
    return (
      <div className="text-center py-12 text-gray-400 animate-pulse">
        Загрузка визита...
      </div>
    );
  }

  if (error || !data) {
    return (
      <div>
        <Link href="/dashboard" className="text-sm text-teal-600 hover:underline mb-4 block">
          &#x2190; Назад к визитам
        </Link>
        <div className="bg-red-50 border border-red-200 rounded-lg p-4 text-red-700 text-sm">
          {error ?? "Данные не загружены"}
        </div>
      </div>
    );
  }

  const { encounter_status, note, pipeline } = data;
  const isDraftReady = encounter_status === "draft_ready" && note?.status === "draft_ready";
  const isApprovedOrDone = note?.status === "approved" || encounter_status === "completed";
  const isProcessing = ["processing", "recording"].includes(encounter_status) ||
    (pipeline && !["done", "error"].includes(pipeline.status));

  const pipelineStep = pipeline ? PIPELINE_STEPS[pipeline.status] : null;

  return (
    <div>
      <Link href="/dashboard" className="text-sm text-teal-600 hover:underline mb-4 block">
        &#x2190; Назад к визитам
      </Link>

      {/* Header */}
      <div className="bg-white border border-gray-200 rounded-lg p-4 mb-4">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-lg font-bold text-gray-800">
              Визит <span className="font-mono text-sm text-gray-400">{encounterId.slice(0, 8)}...</span>
            </h1>
          </div>
          <StatusBadge status={encounter_status} />
        </div>
      </div>

      {/* State A: Processing — show pipeline progress */}
      {isProcessing && pipelineStep && (
        <div className="bg-white border border-amber-200 rounded-lg p-5 mb-4">
          <div className="flex items-center gap-3 mb-3">
            <span className="text-xl">&#x23F3;</span>
            <span className="text-sm font-medium text-gray-700">
              {pipelineStep.label}
            </span>
          </div>
          <div className="w-full bg-gray-200 rounded-full h-3">
            <div
              className="bg-teal-500 h-3 rounded-full transition-all duration-500"
              style={{ width: `${pipelineStep.progress}%` }}
            />
          </div>
          {pipeline?.error_message && (
            <div className="mt-3 text-sm text-red-600 bg-red-50 rounded p-2">
              &#x26A0;&#xFE0F; {pipeline.error_message}
            </div>
          )}
          <p className="text-xs text-gray-400 mt-2">
            Идёт обработка записи. Данные обновляются автоматически.
          </p>
        </div>
      )}

      {/* State B: Draft ready — show editor + approve */}
      {isDraftReady && note && (
        <>
          <DraftEditor
            noteId={note.id}
            draftJson={note.draft_json ?? {}}
            readOnly={false}
            onSaved={fetchStatus}
          />

          {/* Validation warnings */}
          {note.validation_warnings && Array.isArray(note.validation_warnings) && note.validation_warnings.length > 0 && (
            <div className="mt-4 bg-amber-50 border border-amber-200 rounded-lg p-4">
              <h3 className="text-sm font-semibold text-amber-800 mb-2">
                &#x26A0;&#xFE0F; Предупреждения
              </h3>
              {note.validation_warnings.map((w: any, i: number) => (
                <p key={i} className="text-sm text-amber-700 mb-1">
                  {w.message ?? JSON.stringify(w)}
                </p>
              ))}
            </div>
          )}

          {/* Approve button */}
          <div className="mt-6">
            <button
              onClick={() => setShowConfirmDialog(true)}
              disabled={approving}
              className="w-full py-3 bg-emerald-600 hover:bg-emerald-700 text-white font-semibold rounded-lg shadow-md transition-colors disabled:opacity-50"
            >
              {approving ? "Подтверждение..." : "&#x2705; ПОДТВЕРДИТЬ"}
            </button>
          </div>
        </>
      )}

      {/* State C: Approved/Completed — readonly + PDF */}
      {isApprovedOrDone && note && (
        <>
          <DraftEditor
            noteId={note.id}
            draftJson={note.draft_json ?? {}}
            readOnly={true}
          />

          {note.pdf_uri ? (
            <div className="mt-6">
              <button
                onClick={handleDownloadPdf}
                className="w-full py-3 bg-blue-600 hover:bg-blue-700 text-white font-semibold rounded-lg shadow-md transition-colors"
              >
                &#x1F4C4; Скачать PDF
              </button>
            </div>
          ) : (
            <div className="mt-4 text-sm text-gray-400 text-center">
              PDF генерируется... Обновление автоматическое.
            </div>
          )}
        </>
      )}

      {/* State: Scheduled — nothing to show */}
      {encounter_status === "scheduled" && (
        <div className="bg-white border border-gray-200 rounded-lg p-8 text-center text-gray-400">
          &#x1F4C5; Визит запланирован. Начните запись через Пульт.
        </div>
      )}

      {/* Confirmation dialog */}
      {showConfirmDialog && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
          <div className="bg-white rounded-xl shadow-xl p-6 max-w-sm mx-4">
            <h3 className="text-lg font-bold text-gray-800 mb-2">Подтвердить документ?</h3>
            <p className="text-sm text-gray-600 mb-5">
              После подтверждения редактирование будет заблокировано.
              Будет сгенерирован PDF-документ.
            </p>
            <div className="flex gap-3">
              <button
                onClick={() => setShowConfirmDialog(false)}
                className="flex-1 py-2 border border-gray-300 rounded-lg text-gray-700 hover:bg-gray-50"
              >
                Отмена
              </button>
              <button
                onClick={handleApprove}
                className="flex-1 py-2 bg-emerald-600 text-white rounded-lg hover:bg-emerald-700"
              >
                Подтвердить
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Toast */}
      {toast && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 bg-gray-900 text-white px-5 py-3 rounded-xl shadow-lg text-sm max-w-xs text-center z-50">
          {toast}
        </div>
      )}
    </div>
  );
}
