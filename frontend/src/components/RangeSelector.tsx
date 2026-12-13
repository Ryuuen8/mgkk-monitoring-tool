import { useSearchParams } from "react-router-dom";
import { RANGE_OPTIONS, type RangeOption } from "../metrics/registry";

interface RangeSelectorProps {
  onChange?: (range: RangeOption) => void;
}

export function RangeSelector({ onChange }: RangeSelectorProps) {
  const [searchParams, setSearchParams] = useSearchParams();

  const currentHours = Number(searchParams.get("range") || "24");

  const handleChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    const hours = Number(event.target.value);
    const range = RANGE_OPTIONS.find((r) => r.hours === hours);
    if (range) {
      setSearchParams({ range: String(hours) });
      onChange?.(range);
    }
  };

  return (
    <label className="range-selector" htmlFor="range-selector">
      <span className="range-label">Range</span>
      <select
        id="range-selector"
        value={currentHours}
        onChange={handleChange}
        className="range-select"
        aria-label="Time range"
      >
        {RANGE_OPTIONS.map((option) => (
          <option key={option.hours} value={option.hours}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  );
}