"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import ToothCard from "./ToothCard";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

interface DraftJson {
  chief_complaint?: string | null;
  teeth?: any[];
}

interface DraftEditorProps {
  noteId: string;
  draftJson: DraftJson;
  readOnly: boolean;
  onSaved?: () => void;
}

export default function DraftEditor({ noteId, draftJson, readOnly, onSaved }: DraftEditorProps) {
  const [draft, setDraft] = useState<DraftJson>(draftJson);
  const [saving, setSaving] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Update local state when prop changes
  useEffect(() => {
    setDraft(draftJson);
  }, [draftJson]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3000);
  }, []);

  const saveDraft = useCallback(async (updatedDraft: DraftJson) => {
    if (readOnly) return;
    setSaving(true);
    try {
      const res = await fetch(`${API_BASE}/notes/${noteId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ draft_json: updatedDraft }),
      });
      if (res.ok) {
        showToast("Сохранено");
        onSaved?.();
      } else {
        const err = await res.json();
        showToast(`Ошибка: ${err.detail ?? "Не удалось сохранить"}`);
      }
    } catch {
      showToast("Ошибка сети");
    } finally {
      setSaving(false);
    }
  }, [noteId, readOnly, showToast, onSaved]);

  const debouncedSave = useCallback((updatedDraft: DraftJson) => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => saveDraft(updatedDraft), 1000);
  }, [saveDraft]);

  const handleComplaintChange = useCallback((value: string) => {
    const updated = { ...draft, chief_complaint: value || null };
    setDraft(updated);
    debouncedSave(updated);
  }, [draft, debouncedSave]);

  const handleToothUpdate = useCallback((index: number, updatedTooth: any) => {
    const newTeeth = [...(draft.teeth ?? [])];
    newTeeth[index] = updatedTooth;
    const updated = { ...draft, teeth: newTeeth };
    setDraft(updated);
    debouncedSave(updated);
  }, [draft, debouncedSave]);

  const [editingComplaint, setEditingComplaint] = useState(false);

  return (
    <div className="space-y-4">
      {/* Chief complaint */}
      <div className="bg-white border border-gray-200 rounded-lg p-4">
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-semibold text-gray-600 uppercase tracking-wider">Жалоба</h3>
          {saving && <span className="text-xs text-gray-400 animate-pulse">Сохранение...</span>}
        </div>
        {editingComplaint && !readOnly ? (
          <textarea
            autoFocus
            className="w-full border border-teal-300 rounded-md p-2 text-sm outline-none focus:ring-2 focus:ring-teal-400"
            rows={2}
            value={draft.chief_complaint ?? ""}
            onChange={(e) => handleComplaintChange(e.target.value)}
            onBlur={() => setEditingComplaint(false)}
          />
        ) : (
          <p
            className={`text-sm ${!readOnly ? "cursor-pointer hover:text-teal-600" : ""} ${!draft.chief_complaint ? "text-gray-400 italic" : ""}`}
            onClick={() => !readOnly && setEditingComplaint(true)}
          >
            {draft.chief_complaint ?? "Не указана"}
            {!readOnly && <span className="ml-1 text-gray-400 text-xs">&#x270F;&#xFE0F;</span>}
          </p>
        )}
      </div>

      {/* Teeth */}
      {draft.teeth && draft.teeth.length > 0 && (
        <div className="space-y-3">
          <h3 className="text-sm font-semibold text-gray-600 uppercase tracking-wider">Зубы</h3>
          {draft.teeth.map((tooth, i) => (
            <ToothCard
              key={`${tooth.fdi_number}-${i}`}
              tooth={tooth}
              index={i}
              readOnly={readOnly}
              onUpdate={handleToothUpdate}
            />
          ))}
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
