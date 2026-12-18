import type { JobPostingCard } from "../types";
import type { SortKey } from "../utils/sort";
import PostingCard from "./PostingCard";
import SortSelect from "./SortSelect";

interface Props {
    postings: JobPostingCard[];
    onSelect: (posting: JobPostingCard) => void;
    loading?: boolean;
    error?: string | null;
    onRetry: () => void;
    sort: SortKey;
    setSort: (value: SortKey) => void;
    appliedOnly: boolean;
}

const PostingList = ({postings, onSelect, loading, error, onRetry, sort, setSort, appliedOnly}: Props) => {
    if(loading) {
        return <p role="status" className="loading-text">Loading Postings...</p>;
    }

    if(error) {
        return (
            <div role="alert" className="error-text flex items-center justify-between gap-3">
                <span>{error}</span>
                <button onClick={onRetry} className="shrink-0 underline cursor-pointer">
                    Retry
                </button>
            </div>
        );
    }

    if(postings.length === 0) {
        return <p role="status" className="empty-text">No postings match those filters!</p>;
    }

    return (
        <section>
            <div className="mb-4 flex items-center justify-between gap-4">
                <p className="mb-4 label">
                    {postings.length} {postings.length === 1 ? "posting" : "postings"}
                </p>
                <SortSelect value={sort} onChange={setSort} showApplied={appliedOnly} />
            </div>


            <div className="posting-grid">
                {postings.map((p) => (
                    <PostingCard key={`${p.source}-${p.posting_id}`} posting={p} onSelect={onSelect}/>
                ))}
            </div>
        </section>
    )
}

export default PostingList;
