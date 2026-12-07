import ViewToggle from "./ViewToggle";

interface Props {
    title: string;
    onTitleChange: (value: string) => void;
    source: string;
    onSourceChange: (value: string) => void;
    appliedOnly: boolean;
    onAppliedOnlyChange: (value: boolean) => void;
    openCount: number;
    appliedCount: number;
    remoteOnly: boolean;
    onRemoteChange: (value: boolean) => void;
    usOnly: boolean;
    onUsChange: (value: boolean) => void;
    allTech: string[];
    selectedStack: string[];
    onToggleTech: (tech: string) => void;
}

const SOURCE_LABELS: Record<string, string> = {
    ashby: "Ashby",
    dice: "Dice",
    greenhouse: "Greenhouse",
    hackernews: "Hacker News",
    lever: "Lever",
    peraton: "Peraton",
    remoteok: "RemoteOK",
    workable: "Workable",
    workday: "Workday"
};

const FilterBar = ({title, onTitleChange, source, onSourceChange, appliedOnly, onAppliedOnlyChange, openCount, appliedCount, remoteOnly, onRemoteChange, usOnly, onUsChange, allTech, selectedStack, onToggleTech}: Props) => (
    <div className="filter-bar">
        <input
            type="text"
            value={title}
            onChange={(e) => onTitleChange(e.target.value)}
            placeholder="Search titles..."
            className="input"
        />

        <ViewToggle
            appliedOnly={appliedOnly}
            onChange={onAppliedOnlyChange}
            openCount={openCount}
            appliedCount={appliedCount}
        />

        <select
            value={source}
            onChange={(e) => onSourceChange(e.target.value)}
            className="select"
        >
            <option value="">All Sources</option>
            {Object.entries(SOURCE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
            ))}
        </select>

        <label className="checkbox-label">
            <input
                type="checkbox"
                disabled={appliedOnly}
                checked={remoteOnly}
                onChange={(e) => onRemoteChange(e.target.checked)}
                className="checkbox"
            />
            Remote Only
        </label>

        <label className="checkbox-label">
            <input
                type="checkbox"
                disabled={appliedOnly}
                checked={usOnly}
                onChange={(e) => onUsChange(e.target.checked)}
                className="checkbox"
            />
            US Only
        </label>

        {allTech.length > 0 && (
            <div className="chip-row">
                {allTech.map((tech) => {
                    const active = selectedStack.includes(tech);

                    return (
                        <button
                            key={tech}
                            onClick={() => onToggleTech(tech)}
                            className={active ? "chip-active" : "chip-inactive"}
                        >
                            {tech}
                        </button>
                    )
                })}
            </div>
        )}
    </div>
);

export default FilterBar;