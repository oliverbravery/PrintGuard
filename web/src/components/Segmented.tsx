import type { LucideIcon } from "lucide-react";
import { useId } from "react";

export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  hideLabel = false,
}: {
  label: string;
  options: { value: T; label: string; icon?: LucideIcon }[];
  value: T | null;
  onChange: (value: T) => void;
  hideLabel?: boolean;
}) {
  const name = useId();
  return (
    <fieldset className="min-w-0">
      <legend className={hideLabel ? "sr-only" : "label mb-1.5"}>{label}</legend>
      <div className="segmented" style={{ gridTemplateColumns: `repeat(${options.length}, minmax(0, 1fr))` }}>
        {options.map(({ value: option, label: text, icon: Icon }) => (
          <label key={option}>
            <input type="radio" name={name} value={option} checked={value === option} onChange={() => onChange(option)} />
            <span className={Icon && "gap-1 @xl:flex @xl:justify-center @xl:gap-2"}>
              {Icon && <Icon size={16} aria-hidden className="shrink-0" />}
              {text}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
