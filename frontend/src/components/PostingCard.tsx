import type { JobPostingCard } from "../types";
import { timeAgo } from "../utils/date";

interface Props {
    posting: JobPostingCard;
    onSelect: (posting: JobPostingCard) => void;
}

// A <button> may only contain phrasing content, so the layout uses <span>s
// styled as blocks rather than <div>, <h3> and <p>.
const PostingCard = ({ posting, onSelect }: Props) => {
    const appliedLabel = posting.applied_at ? `✓ Applied — ${new Date(posting.applied_at).toLocaleDateString()}` : "✓ Applied";
    const age = timeAgo(posting.posted_at ?? posting.first_seen);

    return (
        <button
            onClick={() => onSelect(posting)}
            className="card-btn"
        >
            <span className="flex items-start">
                {age && <span className="font-mono text-[11px] text-white-500">{age}</span>}
            </span>

            <span className="mt-3 flex items-start justify-between gap-3">
                <span className="card-title">{posting.title}</span>
                <span className="source-label">{posting.source}</span>
            </span>

            <span className="flex items-start justify-between gap-2">
                <span className="mt-1 block font-generalsans text-sm text-white-600">{posting.company}</span>
                {posting.applied && (
                    <span className="tag-applied">{appliedLabel}</span>
                )}
            </span>

            <span className="mt-3 tag-row">
                {posting.location && (
                    <span className="tag-location">{posting.location}</span>
                )}
                {posting.remote && (
                    <span className="tag-remote">Remote</span>
                )}
            </span>

            <span className="mt-3 block">
                {posting.compensation && (
                    <span className="tag-compensation">{posting.compensation}</span>
                )}
            </span>

            {posting.stack && posting.stack.length > 0 && (
                <span className="mt-3 flex flex-wrap gap-1.5">
                    {posting.stack.map((tech) => (
                        <span key={tech} className="tag-stack">{tech}</span>
                    ))}
                </span>
            )}
        </button>
    );
};

export default PostingCard;
