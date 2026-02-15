"use client";

const STATUS_CONFIG: Record<string, { label: string; color: string; pulse?: boolean }> = {
  scheduled:   { label: "Запланирован", color: "bg-gray-400 text-gray-800" },
  recording:   { label: "Запись", color: "bg-red-500 text-white", pulse: true },
  processing:  { label: "Обработка", color: "bg-amber-500 text-white", pulse: true },
  draft_ready: { label: "Черновик готов", color: "bg-emerald-500 text-white" },
  approved:    { label: "Подтверждён", color: "bg-blue-500 text-white" },
  completed:   { label: "Завершён", color: "bg-gray-600 text-white" },
};

export default function StatusBadge({ status }: { status: string }) {
  const config = STATUS_CONFIG[status] ?? {
    label: status,
    color: "bg-gray-300 text-gray-700",
  };

  return (
    <span
      className={`
        inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium
        ${config.color}
      `}
    >
      {config.pulse && (
        <span className="relative flex h-2 w-2">
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-current opacity-75" />
          <span className="relative inline-flex rounded-full h-2 w-2 bg-current" />
        </span>
      )}
      {config.label}
    </span>
  );
}
