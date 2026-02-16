"use client";

import { useState, useCallback } from "react";
import { fdiToDisplay } from "@/lib/fdi";

interface EndoDetails {
  canals_found?: number;
  irrigation_used?: boolean;
  irrigation_solutions?: string[];
}

interface Tooth {
  fdi_number: number;
  diagnosis?: string | null;
  surfaces_involved?: string[] | null;
  endo_details?: EndoDetails | null;
  materials?: string[] | null;
}

interface ToothCardProps {
  tooth: Tooth;
  index: number;
  readOnly: boolean;
  onUpdate: (index: number, updated: Tooth) => void;
}

export default function ToothCard({ tooth, index, readOnly, onUpdate }: ToothCardProps) {
  const [editing, setEditing] = useState<string | null>(null);
  const [tempValue, setTempValue] = useState("");

  const startEdit = useCallback((field: string, value: string) => {
    if (readOnly) return;
    setEditing(field);
    setTempValue(value);
  }, [readOnly]);

  const saveEdit = useCallback((field: string) => {
    const updated = { ...tooth };
    if (field === "diagnosis") {
      updated.diagnosis = tempValue || null;
    } else if (field === "materials") {
      updated.materials = tempValue ? tempValue.split(",").map((s) => s.trim()) : null;
    } else if (field === "surfaces") {
      updated.surfaces_involved = tempValue ? tempValue.split(",").map((s) => s.trim()) : null;
    }
    onUpdate(index, updated);
    setEditing(null);
  }, [tooth, index, tempValue, onUpdate]);

  const handleKeyDown = useCallback((e: React.KeyboardEvent, field: string) => {
    if (e.key === "Enter") saveEdit(field);
    if (e.key === "Escape") setEditing(null);
  }, [saveEdit]);

  return (
    <div className="border border-gray-200 rounded-lg p-4 bg-white hover:shadow-sm transition-shadow">
      <div className="flex items-center justify-between mb-2">
        <h4 className="text-lg font-bold text-teal-700">
          Зуб {fdiToDisplay(tooth.fdi_number)} <span className="text-sm font-normal text-gray-400">(FDI)</span>
        </h4>
      </div>

      {/* Diagnosis */}
      <div className="mb-2">
        <span className="text-sm text-gray-500 font-medium">Диагноз: </span>
        {editing === "diagnosis" ? (
          <input
            autoFocus
            className="border-b border-teal-400 outline-none text-sm px-1 py-0.5 w-full"
            value={tempValue}
            onChange={(e) => setTempValue(e.target.value)}
            onBlur={() => saveEdit("diagnosis")}
            onKeyDown={(e) => handleKeyDown(e, "diagnosis")}
          />
        ) : (
          <span
            className={`text-sm ${!readOnly ? "cursor-pointer hover:text-teal-600" : ""} ${!tooth.diagnosis ? "text-gray-400 italic" : ""}`}
            onClick={() => startEdit("diagnosis", tooth.diagnosis ?? "")}
          >
            {tooth.diagnosis ?? "Не указан"}
            {!readOnly && <span className="ml-1 text-gray-400 text-xs">&#x270F;&#xFE0F;</span>}
          </span>
        )}
      </div>

      {/* Surfaces */}
      {tooth.surfaces_involved && tooth.surfaces_involved.length > 0 && (
        <div className="mb-2">
          <span className="text-sm text-gray-500 font-medium">Поверхности: </span>
          {editing === "surfaces" ? (
            <input
              autoFocus
              className="border-b border-teal-400 outline-none text-sm px-1 py-0.5"
              value={tempValue}
              onChange={(e) => setTempValue(e.target.value)}
              onBlur={() => saveEdit("surfaces")}
              onKeyDown={(e) => handleKeyDown(e, "surfaces")}
            />
          ) : (
            <span
              className={`text-sm ${!readOnly ? "cursor-pointer hover:text-teal-600" : ""}`}
              onClick={() => startEdit("surfaces", (tooth.surfaces_involved ?? []).join(", "))}
            >
              {tooth.surfaces_involved.join(", ")}
              {!readOnly && <span className="ml-1 text-gray-400 text-xs">&#x270F;&#xFE0F;</span>}
            </span>
          )}
        </div>
      )}

      {/* Endo details */}
      {tooth.endo_details && (
        <div className="mb-2 text-sm">
          <span className="text-gray-500 font-medium">Эндо: </span>
          Каналов: {tooth.endo_details.canals_found ?? 0},
          Ирригация: {tooth.endo_details.irrigation_used ? "Да" : "Нет"}
          {tooth.endo_details.irrigation_solutions && tooth.endo_details.irrigation_solutions.length > 0 && (
            <span className="ml-1">({tooth.endo_details.irrigation_solutions.join(", ")})</span>
          )}
        </div>
      )}

      {/* Materials */}
      {tooth.materials && tooth.materials.length > 0 && (
        <div className="mb-1">
          <span className="text-sm text-gray-500 font-medium">Материалы: </span>
          {editing === "materials" ? (
            <input
              autoFocus
              className="border-b border-teal-400 outline-none text-sm px-1 py-0.5"
              value={tempValue}
              onChange={(e) => setTempValue(e.target.value)}
              onBlur={() => saveEdit("materials")}
              onKeyDown={(e) => handleKeyDown(e, "materials")}
            />
          ) : (
            <span
              className={`text-sm ${!readOnly ? "cursor-pointer hover:text-teal-600" : ""}`}
              onClick={() => startEdit("materials", (tooth.materials ?? []).join(", "))}
            >
              {tooth.materials.join(", ")}
              {!readOnly && <span className="ml-1 text-gray-400 text-xs">&#x270F;&#xFE0F;</span>}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
