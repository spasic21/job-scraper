interface Props {
    appliedOnly: boolean;
    onChange: (appliedOnly: boolean) => void;
    openCount: number;
    appliedCount: number;
}

// Two toggle buttons (aria-pressed), not tabs: switching views filters the one
// list rather than showing a separate panel.
const ViewToggle = ({ appliedOnly, onChange, openCount, appliedCount }: Props) => {
    const options = [
        {label: "Open", count: openCount, value: false},
        {label: "Applied", count: appliedCount, value: true}
    ];

    return (
        <div role="group" aria-label="View" className="inline-flex gap-1 rounded-lg border border-black-300 bg-ink p-1">
            {options.map((o) => {
                const active = appliedOnly === o.value;

                return (
                    <button
                        key={o.label}
                        aria-pressed={active}
                        onClick={() => onChange(o.value)}
                        className={
                            active
                                ? "inline-flex items-center gap-2 rounded-md bg-gold px-3.5 py-1.5 font-mono text-xs text-abyss cursor-pointer"
                                : "inline-flex items-center gap-2 rounded-md px-3.5 py-1.5 font-mono text-xs text-white-600 transition-colors hover:text-foam cursor-pointer"
                        }
                    >
                        {o.label}
                        <span className="opacity-75">{o.count}</span>
                    </button>
                )
            })}
        </div>
    )
}

export default ViewToggle;
