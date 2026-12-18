import { apiFetch } from "./client";
import type { JobPostingCard, JobDigest, JobPostingDetail, OutreachEmail, CoverLetter, AppliedState } from "../types";

// Encoded so an id containing "/", "?" or "#" still names one posting.
function postingPath(source: string, postingId: string): string {
    return `/postings/${encodeURIComponent(source)}/${encodeURIComponent(postingId)}`;
}

export function getPostings(
    params: URLSearchParams,
    signal?: AbortSignal
): Promise<JobPostingCard[]> {
    return apiFetch<JobPostingCard[]>(`/postings?${params}`, {signal});
}

export function getPosting(
    source: string,
    postingId: string
): Promise<JobPostingDetail> {
    return apiFetch<JobPostingDetail>(postingPath(source, postingId))
}

export function generateDigest(source: string, postingId: string): Promise<JobDigest> {
    return apiFetch<JobDigest>(`${postingPath(source, postingId)}/digest`, {method: "POST"});
}

export function generateOutreach(source: string, postingId: string): Promise<OutreachEmail> {
    return apiFetch<OutreachEmail>(
        `${postingPath(source, postingId)}/outreach`,
        {method: "POST"}
    );
}

export function generateCoverLetter(source: string, postingId: string): Promise<CoverLetter> {
    return apiFetch<CoverLetter>(
        `${postingPath(source, postingId)}/cover-letter`,
        {method: "POST"}
    );
}

export function setApplied(source: string, postingId: string, applied: boolean): Promise<AppliedState> {
    return apiFetch<AppliedState>(
        `${postingPath(source, postingId)}/applied`,
        {
            method: "PUT",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({applied}),
        }
    );
}

export function dismissPosting(source: string, postingId: string): Promise<void> {
    return apiFetch<void>(postingPath(source, postingId), {method: "DELETE"});
}
