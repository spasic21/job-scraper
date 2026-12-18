import type { JobPostingCard } from "../types";

export type SortKey = "newest" | "pay" | "company" | "title" | "applied";

export const SORT_LABELS: Record<SortKey, string> = {
    newest: "Newest",
    pay: "Highest Pay",
    company: "Company",
    title: "Title",
    applied: "Recently Applied"
};

const HOURLY = /\/\s*h(ou)?r|per hour|hourly/i;
// Percentages ("0.5% equity") are never the pay, so they're removed first.
const PERCENT = /\d[\d.,]*\s*%/g;
// A number right after a currency symbol is the best guess at the pay.
const CURRENCY_NUMBER = /[$€£]\s*(\d[\d,]*(?:\.\d+)?)\s*(k)?/i;
const NUMBER = /(\d[\d,]*(?:\.\d+)?)\s*(k)?/i;

export function parsePay(compensation: string | null | undefined): number | null {
    if (!compensation) return null;

    const text = compensation.replace(PERCENT, "");
    const match = text.match(CURRENCY_NUMBER) ?? text.match(NUMBER);

    if (!match) return null;

    let value = parseFloat(match[1].replace(/,/g, ""));

    if (match[2]) value *= 1000;
    if (HOURLY.test(text)) return value * 2080;
    if (value < 1000) value *= 1000;

    return value;
}

const byText = (a: string, b: string) => a.localeCompare(b, undefined, { sensitivity: "base"});

export function sortPostings(list: JobPostingCard[], key: SortKey): JobPostingCard[] {
    const sorted = [...list];

    switch (key) {
        case "newest":
            return sorted.sort((a, b) => (b.posted_at ?? b.first_seen ?? "").localeCompare(a.posted_at ?? a.first_seen ?? "") || byText(a.company, b.company));

        case "applied":
            return sorted.sort((a, b) => (b.applied_at ?? "").localeCompare(a.applied_at ?? ""));

        case "company":
            return sorted.sort((a, b) => byText(a.company, b.company) || byText(a.title, b.title));

        case "title":
            return sorted.sort((a, b) => byText(a.title, b.title));

        case "pay": {
            // Parse each posting once, not on every comparison.
            const pay = new Map(sorted.map((p) => [p, parsePay(p.compensation)]));

            return sorted.sort((a, b) => {
                const pa = pay.get(a) ?? null;
                const pb = pay.get(b) ?? null;

                if (pa === null && pb === null) return 0;
                if (pa === null) return 1;
                if (pb === null) return -1;

                return pb - pa;
            });
        }
    }
}
