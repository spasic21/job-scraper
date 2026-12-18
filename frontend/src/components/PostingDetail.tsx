import { useState } from "react";
import { generateOutreach, generateCoverLetter } from "../api/postings";
import type { JobDigest, JobPostingDetail, JobPostingCard, OutreachEmail, CoverLetter } from "../types";
import {FontAwesomeIcon} from "@fortawesome/react-fontawesome";
import {faArrowLeft, faWandMagicSparkles, faClipboard} from "@fortawesome/free-solid-svg-icons";


type Kind = "email" | "cover_letter";

interface Props {
    posting: JobPostingDetail;
    digestLoading?: boolean;
    digestFailed?: boolean;
    onRetryDigest: () => void;
    onBack: () => void;
    onToggleApplied: (posting: JobPostingCard) => void;
    onDismiss: (posting: JobPostingCard) => void;

}

const DigestList = ({label, items}: {label: string, items: string[]}) => (
    items.length > 0 ? (
        <div className="mt-4">
            <p className="label">{label}</p>
            <ul className="digest-list">
                {items.map((item) => (
                    <li key={item}>{item}</li>
                ))}
            </ul>
        </div>
    ) : null
)

const DigestSection = ({digest}: {digest: JobDigest}) =>  (
    <div className="mt-1">
        <p className="mb-2 label">Summary</p>
        <p className="body-text-foam">{digest.summary}</p>

        {digest.work_arrangement && (
            <div className="info-box-teal">
                <p className="label">Work Arrangement</p>
                <p className="mt-1 font-generalsans text-sm text-teal">{digest.work_arrangement}</p>
            </div>
        )}

        {digest.eligibility && (
            <div className="info-box-rust">
                <p className="label">Eligibility</p>
                <p className="mt-1 font-generalsans text-sm text-rust">{digest.eligibility}</p>

            </div>
        )}

        {digest.compensation && (
            <div className="info-box-gold">
                <p className="label">Compensation</p>
                <p className="mt-1 font-generalsans text-sm text-gold">{digest.compensation}</p>
            </div>
        )}

        <DigestList label="Responsibilities" items={digest.responsibilities ?? []} />
        <DigestList label="Required" items={digest.required ?? []} />
        <DigestList label="Nice To Have" items={digest.nice_to_have ?? []} />
    </div>
)

const PostingDetail = ({posting, digestLoading, digestFailed, onRetryDigest, onBack, onToggleApplied, onDismiss}: Props) => {
    const applyHref = posting.apply_url ?? posting.job_url;
    const applyLabel = posting.apply_url ? "Apply" : "View Posting";
    const appliedLabel = posting.applied_at ? `✓ Applied — ${new Date(posting.applied_at).toLocaleDateString()}` : "✓ Applied";
    const compensation = posting.compensation ?? posting.digest?.compensation;

    const [email, setEmail] = useState<OutreachEmail | null>(null);
    const [coverLetter, setCoverLetter] = useState<CoverLetter | null>(null);
    const [generating, setGenerating] = useState<Kind | null>(null);
    const [genError, setGenError] = useState<string | null>(null);
    // Which draft was last copied, for the button's "Copied" label.
    const [copied, setCopied] = useState<Kind | null>(null);

    async function handleGenerate(kind: Kind) {
        setGenerating(kind);
        setGenError(null);
        setCopied(null);

        try {
            if (kind === "email") setEmail(await generateOutreach(posting.source, posting.posting_id));
            else setCoverLetter(await generateCoverLetter(posting.source, posting.posting_id));
        } catch (e) {
            setGenError(e instanceof Error ? e.message: "Generation Failed!")
        } finally {
            setGenerating(null);
        }
    }

    async function handleCopy(kind: Kind, text: string) {
        try {
            await navigator.clipboard.writeText(text);
            setCopied(kind);
        } catch {
            setCopied(null);
            setGenError("Couldn't copy to the clipboard. Select the text and copy it instead.");
        }
    }

    return (
        <article className="mx-auto max-w-3xl">
            <button
                onClick={onBack}
                className="btn-back"
            >
                <FontAwesomeIcon icon={faArrowLeft} className="text-xs" />
                Back
            </button>

            <div className="panel">
                <p className="source-label pb-4">{posting.posting_id}</p>

                <div className="flex items-start justify-between gap-4">
                    <div>
                        <h1 className="detail-title">{posting.title}</h1>
                        <p className="mt-1 font-generalsans text-base text-white-600">{posting.company}</p>
                    </div>
                    <span className="source-label">{posting.source}</span>
                </div>

                <div className="mt-4 tag-row">
                    {posting.location && (
                        <span className="tag-location">{posting.location}</span>
                    )}
                    {posting.remote && (
                        <span className="tag-remote">Remote</span>
                    )}
                    {compensation && (
                        <span className="tag-compensation">{compensation}</span>
                    )}
                </div>

                {posting.stack && posting.stack.length > 0 && (
                    <div className="mt-4 flex flex-wrap gap-1.5">
                        {posting.stack.map((tech) => (
                            <span key={tech} className="tag-stack">{tech}</span>
                        ))}
                    </div>
                )}

                <div className="section-divider">
                    {posting.digest ? (
                        <DigestSection digest={posting.digest} />
                    ) : digestLoading ? (
                        <p role="status" className="font-mono text-sm text-white-500">Summarizing Posting...</p>
                    ) : digestFailed ? (
                        <p role="alert" className="font-mono text-sm text-rust">
                            Couldn't summarize this posting (is Ollama running?).{" "}
                            <button onClick={onRetryDigest} className="underline cursor-pointer hover:text-teal">
                                Try again
                            </button>
                        </p>
                    ) : null}

                    {posting.description ? (
                        <details className="mt-6" open={!posting.digest && !digestLoading}>
                            <summary className="cursor-pointer label hover:text-teal">
                                Full Description
                            </summary>

                            <p className="mt-3 body-text-relaxed">
                                {posting.description}
                            </p>
                        </details>
                    ) : (
                        <p className="font-mono text-sm text-white-500">
                            The description couldn't be loaded.{" "}
                            <a href={posting.job_url} target="_blank" rel="noreferrer" className="underline hover:text-teal">
                                View the original posting
                            </a>
                        </p>
                    )}
                </div>

                <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
                    <button
                        onClick={() => handleGenerate("email")}
                        disabled={generating !== null}
                        className="btn-primary"
                    >
                        <FontAwesomeIcon icon={faWandMagicSparkles} className="text-xs" />
                        {generating === "email" ? "Drafting..." : "Draft Email"}
                    </button>

                    <button
                        onClick={() => handleGenerate("cover_letter")}
                        disabled={generating !== null}
                        className="btn-primary"
                    >
                        <FontAwesomeIcon icon={faWandMagicSparkles} className="text-xs" />
                        {generating === "cover_letter" ? "Generating..." : "Generate Cover Letter"}
                    </button>
                </div>

                <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
                    <a
                        href={applyHref}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="btn-primary"
                    >
                        {applyLabel}
                    </a>

                    <button
                        onClick={() => onToggleApplied(posting)}
                        className={posting.applied ? "btn-applied" : "btn-outline"}
                    >
                        {posting.applied ? appliedLabel : "Mark applied"}
                    </button>

                    <button
                        onClick={() => {
                            if (window.confirm("Hide this posting? It won't come back on future scrapes.")) {
                                onDismiss(posting);
                            }
                        }}
                        className="btn-danger"
                    >
                        Not Available
                    </button>
                </div>

                {generating && (
                    <div className="section-divider">
                        <p role="status" className="mt-3 font-mono text-sm text-white-500">
                            {generating === "email" ? "Drafting email..." : "Generating cover letter..."}
                        </p>
                    </div>
                )}

                {email && (
                    <div className="mt-6 border-t border-black-300 py-6">
                        <p className="label">Subject</p>
                        <p className="mt-1 body-text">{email.subject_line}</p>

                        <p className="mt-4 label">Body</p>
                        <p className="mt-1 body-text-relaxed">{email.email_body}</p>

                        <button
                            onClick={() => handleCopy("email", email.email_body)}
                            className="mt-4 btn-primary"
                        >
                            <FontAwesomeIcon icon={faClipboard} className="text-sm"/>
                            {copied === "email" ? "Copied" : "Copy Body"}
                        </button>
                    </div>
                )}

                {coverLetter && (
                    <div className="mt-6 border-t border-black-300 py-6">
                        <p className="label">Cover Letter</p>
                        <p className="mt-1 body-text-relaxed">{coverLetter.body}</p>

                        <button
                            onClick={() => handleCopy("cover_letter", coverLetter.body)}
                            className="mt-4 btn-primary"
                        >
                            <FontAwesomeIcon icon={faClipboard} className="text-sm"/>
                            {copied === "cover_letter" ? "Copied" : "Copy Letter"}
                        </button>
                    </div>
                )}

                {genError && (
                    <div className="section-divider">
                        <p role="alert" className="mt-3 font-mono text-sm text-rust">{genError}</p>
                    </div>
                )}
            </div>
        </article>
    )
};

export default PostingDetail;