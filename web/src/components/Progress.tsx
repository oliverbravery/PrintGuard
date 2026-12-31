export function Progress({ label, value, total, text = `${value} of ${total}`, className = "" }: { label: string; value: number; total: number; text?: string; className?: string }) {
  return (
    <div
      className={`flex items-center gap-3 ${className}`}
      role="progressbar"
      aria-label={label}
      aria-valuenow={value}
      aria-valuemin={0}
      aria-valuemax={total}
    >
      <div aria-hidden className="h-1.5 flex-1 overflow-hidden bg-accent/25">
        <div
          className="h-full bg-accent transition-[width] duration-500"
          style={{ width: `${(value / total) * 100}%` }}
        />
      </div>
      <span className="label whitespace-nowrap">{text}</span>
    </div>
  );
}
