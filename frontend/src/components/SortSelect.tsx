import { SORT_LABELS, type SortKey } from "../utils/sort";

interface Props {
    value: SortKey;
    onChange: (value: SortKey) => void;
    showApplied: boolean;
}

const SortSelect = ({ value, onChange, showApplied }: Props) => {
    const keys = (Object.keys(SORT_LABELS) as SortKey[]).filter((k) => showApplied || k !== "applied");

    return (
        <label className="flex items-center gap-2 font-mono text-xs uppercase tracking-wider text-white-500">
            Sort
            <select
                value={value}
                onChange={(e) => onChange(e.target.value as SortKey)}
                className="rounded border border-black-300 bg-ink px-2 py-1 font-mono text-xs normal-case tracking-normal text-foam cursor-pointer focus:border-teal focus:outline-none"
            >
                {keys.map((k) => (
                    <option key={k} value={k}>
                        {SORT_LABELS[k]}
                    </option>
                ))}
            </select>

        </label>
    );
};

export default SortSelect;