import type { JobPostingCard } from "../types";
import { timeAgo } from "../utils/date";

interface Props {
    posting: JobPostingCard;
    onSelect: (posting: JobPostingCard) => void;
}

const PostingCard = ({ posting, onSelect }: Props) => {
    const appliedLabel = posting.applied_at ? `✓ Applied — ${new Date(posting.applied_at).toLocaleDateString()}` : "✓ Applied";
    const age = timeAgo(posting.posted_at ?? posting.first_seen);

    return (
        <button
            onClick={() => onSelect(posting)}
            className="card-btn"
        >
            <div className="flex items-start">
                {age && <span className="font-mono text-[11px] text-white-500">{age}</span>}
            </div>

            <div className="mt-3 flex items-start justify-between gap-3">
                <h3 className="card-title">{posting.title}</h3>
                <span className="source-label">{posting.source}</span>
            </div>

            <div className="flex items-start justify-between gap-2">
                <p className="mt-1 font-generalsans text-sm text-white-600">{posting.company}</p>
                {posting.applied && (
                    <span className="tag-applied">{appliedLabel}</span>
                )}
            </div>

            <div className="mt-3 tag-row">
                {posting.location && (
                    <span className="tag-location">{posting.location}</span>
                )}
                {posting.remote && (
                    <span className="tag-remote">Remote</span>
                )}
            </div>

            <div className="mt-3">
                {posting.compensation && (
                    <span className="tag-compensation">{posting.compensation}</span>
                )}
            </div>

            {posting.stack && posting.stack.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-1.5">
                    {posting.stack.map((tech) => (
                        <span key={tech} className="tag-stack">{tech}</span>
                    ))}
                </div>
            )}
        </button>
    );
};

export default PostingCard;