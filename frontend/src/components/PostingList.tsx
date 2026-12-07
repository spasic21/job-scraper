import type { JobPostingCard } from "../types";
import type { SortKey } from "../utils/sort";
import PostingCard from "./PostingCard";
import SortSelect from "./SortSelect";

interface Props {
    postings: JobPostingCard[];
    onSelect: (posting: JobPostingCard) => void;
    loading?: boolean;
    error?: string | null;
    sort: SortKey;
    setSort: (value: SortKey) => void;
    appliedOnly: boolean;
}

const PostingList = ({postings, onSelect, loading, error, sort, setSort, appliedOnly}: Props) => {
    if(loading) {
        return <p className="loading-text">Loading Posting....</p>;
    }

    if(error) {
        return <p className="error-text">{error}</p>;
    }

    if(postings.length === 0) {
        return <p className="empty-text">No postings match those filters!</p>;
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