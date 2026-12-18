import { apiFetch } from "./client";
import type { JobPostingCard, JobDigest, JobPostingDetail, OutreachEmail, CoverLetter, ScrapeStarted, AppliedState } from "../types";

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
    return apiFetch<JobPostingDetail>(`/postings/${source}/${postingId}`)
}

export function triggerScrape(): Promise<ScrapeStarted> {
    return apiFetch<ScrapeStarted>("/scrape", {method: "POST"});
}

export function generateDigest(source: string, postingId: string): Promise<JobDigest> {
    return apiFetch<JobDigest>(`/postings/${source}/${postingId}/digest`, {method: "POST"});
}

export function generateOutreach(source: string, postingId: string): Promise<OutreachEmail> {
    return apiFetch<OutreachEmail>(
        `/postings/${source}/${postingId}/outreach`,
        {method: "POST"}
    );
}

export function generateCoverLetter(source: string, postingId: string): Promise<CoverLetter> {
    return apiFetch<CoverLetter>(
        `/postings/${source}/${postingId}/cover-letter`,
        {method: "POST"}
    );
}

export function setApplied(source: string, postingId: string, applied: boolean): Promise<AppliedState> {
    return apiFetch<AppliedState>(
        `/postings/${source}/${postingId}/applied`,
        {
            method: "PUT",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({applied}),
        }
    );
}

export function dismissPosting(source: string, postingId: string): Promise<void> {
    return apiFetch<void>(`/postings/${source}/${postingId}`, {method: "DELETE"});
}