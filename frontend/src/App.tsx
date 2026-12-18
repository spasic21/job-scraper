import { useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { getPostings, getPosting, setApplied, generateDigest, dismissPosting } from "./api/postings";
import type { JobPostingCard, JobPostingDetail } from "./types";
import { sortPostings, type SortKey } from "./utils/sort";
import { SOURCE_LABELS, TECH } from "./constants";
import FilterBar from "./components/FilterBar";
import PostingList from "./components/PostingList";
import PostingDetail from "./components/PostingDetail";
import {FontAwesomeIcon} from "@fortawesome/react-fontawesome";
import {faArrowLeft} from "@fortawesome/free-solid-svg-icons";


const US_MARKERS = /\b(US|USA|U\.S\.|United States|Remote \(US|US-Remote|AMER|NAMER)\b/i;
const US_STATE_CODES = /,\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b/;
const CA_PROVINCE_CODES = /,\s*(AB|BC|MB|NB|NL|NS|NT|NU|ON|PE|QC|SK|YT)\b/;
const NON_US = /\b(Germany|Netherlands|UK|United Kingdom|London|Berlin|Poland|Romania|India|Canada|Australia|Singapore|Japan|Switzerland|Belgium|Spain|France|Sweden|Ireland)\b/i;

// A bare "Remote" isn't US: it can mean US-based or anywhere.
const isUS = (location: string | null | undefined): boolean => {
  if(!location) return false;
  if(NON_US.test(location) || CA_PROVINCE_CODES.test(location)) return false;

  return US_MARKERS.test(location) || US_STATE_CODES.test(location);
}

const isSame = (a: JobPostingCard, b: JobPostingCard) => a.source === b.source && a.posting_id === b.posting_id;

const errorMessage = (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback);

const App = () => {
  const [title, setTitle] = useState("");
  const [source, setSource] = useState("");
  const [remoteOnly, setRemoteOnly] = useState(false);
  const [usOnly, setUsOnly] = useState(false);
  const [appliedOnly, setAppliedOnly] = useState(false);
  const [selectedStack, setSelectedStack] = useState<string[]>([]);
  const [sort, setSort] = useState<SortKey>("newest");

  const [selected, setSelected] = useState<JobPostingCard | null>(null);
  const [detail, setDetail] = useState<JobPostingDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  // Key ("source:posting_id") of the posting whose digest request failed.
  const [digestFailedFor, setDigestFailedFor] = useState<string | null>(null);
  // Bumped by "Try again" so the digest effect runs again for the same posting.
  const [digestAttempt, setDigestAttempt] = useState(0);

  const [postings, setPostings] = useState<JobPostingCard[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Bumped by the list's Retry button to load the postings again.
  const [reloadKey, setReloadKey] = useState(0);
  // A failed background update (mark applied, dismiss), shown until closed.
  const [notice, setNotice] = useState<string | null>(null);

  // Where the list was scrolled when a posting was opened, restored on Back.
  const listScroll = useRef(0);

  // Typing stays responsive: the list re-filters at a lower priority.
  const deferredTitle = useDeferredValue(title);

  // Clear the old detail here, not in an effect, so the loading view shows
  // right away instead of after an extra render.
  const selectPosting = (posting: JobPostingCard | null) => {
    if (posting) listScroll.current = window.scrollY;

    setSelected(posting);
    setDetail(null);
    setDetailError(null);
    setDigestFailedFor(null);
  }

  // The detail view starts at the top; the list returns to where it was.
  useLayoutEffect(() => {
    window.scrollTo(0, selected ? 0 : listScroll.current);
  }, [selected]);

  const changeView = (applied: boolean) => {
    setAppliedOnly(applied);
    setSort(applied ? "applied" : "newest");
  }

  useEffect(() => {
    const controller = new AbortController();

    async function load() {
      setLoading(true);
      setError(null);

      try {
        const data = await getPostings(new URLSearchParams(), controller.signal);

        setPostings(data);
      } catch(e) {
        if (e instanceof DOMException && e.name === "AbortError") return;
        setError(errorMessage(e, "Failed to load postings!"))
      } finally {
        setLoading(false);
      }
    }

    load();

    return () => controller.abort();
  }, [reloadKey]);

  useEffect(() => {
    if(!selected) return;

    let cancelled = false;

    getPosting(selected.source, selected.posting_id)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch((e) => {
        if (!cancelled) setDetailError(errorMessage(e, "Failed to load posting!"));
      });

      return () => {
        cancelled = true;
      };
  }, [selected]);

  // Generate a digest when the open posting has a description but no digest.
  const needsDigest = !!detail && !detail.digest && !!detail.description;
  const digestSource = needsDigest ? detail.source : null;
  const digestPostingId = needsDigest ? detail.posting_id : null;
  const digestKey = needsDigest ? `${digestSource}:${digestPostingId}` : null;
  const digestFailed = digestKey !== null && digestKey === digestFailedFor;
  const digestLoading = digestKey !== null && !digestFailed;

  useEffect(() => {
    if (digestSource === null || digestPostingId === null) return;

    let cancelled = false;

    generateDigest(digestSource, digestPostingId)
      .then((digest) => {
        if(!cancelled) setDetail((d) => (d ? {...d, digest} : d));
      })
      .catch(() => {
        if(!cancelled) setDigestFailedFor(`${digestSource}:${digestPostingId}`);
      });

    return () => {
      cancelled = true;
    };
  }, [digestSource, digestPostingId, digestAttempt]);

  const retryDigest = () => {
    setDigestFailedFor(null);
    setDigestAttempt((n) => n + 1);
  }

  const filtered = useMemo(() => {
    const titleQuery = deferredTitle.toLocaleLowerCase();
    const stackQuery = selectedStack.map((t) => t.toLowerCase());

    const result = postings.filter((p) => {
      if (titleQuery && !p.title.toLocaleLowerCase().includes(titleQuery)) return false;
      if (source && p.source !== source) return false;
      // The Applied view ignores the Remote and US filters (their checkboxes
      // are disabled there); the values come back into play on Open.
      if (!appliedOnly && remoteOnly && !p.remote) return false;
      if (!appliedOnly && usOnly && !isUS(p.location)) return false;
      if (appliedOnly !== Boolean(p.applied)) return false;

      // Case-insensitive: LLM-extracted stacks may say "react" or "python".
      if (stackQuery.length) {
        const stack = (p.stack ?? []).map((t) => t.toLowerCase());

        if (!stackQuery.every((t) => stack.includes(t))) return false;
      }

      return true;
  });

    return sortPostings(result, sort);
  }, [postings, deferredTitle, source, remoteOnly, usOnly, appliedOnly, selectedStack, sort]);

  const appliedCount = useMemo(() => postings.filter((p) => p.applied).length, [postings]);
  const openCount = postings.length - appliedCount;

  async function toggleApplied(posting: JobPostingCard) {
    const next = !posting.applied;

    // Only this posting is changed and reverted, so a failure can't undo
    // anything else that happened while the request was in flight.
    const update = (applied: JobPostingCard["applied"], appliedAt: JobPostingCard["applied_at"]) => {
      setPostings((ps) =>
        ps.map((p) => (isSame(p, posting) ? {...p, applied, applied_at: appliedAt} : p))
      );
      setDetail((d) => (d && isSame(d, posting) ? {...d, applied, applied_at: appliedAt} : d));
    };

    update(next, next ? new Date().toISOString() : null);

    try {
      await setApplied(posting.source, posting.posting_id, next);
    } catch (e) {
      update(posting.applied, posting.applied_at);
      setNotice(`Couldn't mark "${posting.title}" as ${next ? "applied" : "not applied"}: ${errorMessage(e, "request failed")}`);
    }
  }

  async function dismiss(posting: JobPostingCard) {
    const original = postings.find((p) => isSame(p, posting)) ?? posting;

    setPostings((ps) => ps.filter((p) => !isSame(p, posting)));
    selectPosting(null);

    try {
      await dismissPosting(posting.source, posting.posting_id);
    } catch (e) {
      setPostings((ps) => (ps.some((p) => isSame(p, posting)) ? ps : [...ps, original]));
      setNotice(`Couldn't hide "${posting.title}", so it's back in the list: ${errorMessage(e, "request failed")}`);
    }
  }

  const toggleTech = (tech: string) => setSelectedStack((prev) => prev.includes(tech) ? prev.filter((t) => t !== tech) : [...prev, tech]);

  const noticeBanner = notice && (
    <div role="alert" className="mb-4 error-text flex items-start justify-between gap-3">
      <span>{notice}</span>
      <button onClick={() => setNotice(null)} className="shrink-0 underline cursor-pointer">
        Close
      </button>
    </div>
  );

  if(selected) {
    if (detail) {
      return (
        <>
          {noticeBanner && <div className="mx-auto max-w-3xl px-4 pt-4">{noticeBanner}</div>}
          <PostingDetail
            posting={detail}
            digestLoading={digestLoading}
            digestFailed={digestFailed}
            onRetryDigest={retryDigest}
            onBack={() => selectPosting(null)}
            onToggleApplied={toggleApplied}
            onDismiss={dismiss}
          />
        </>
      );
    }

    return (
      <div className="page">
        {detailError ? (
          <div className="mx-auto max-w-3xl">
            <button onClick={() => selectPosting(null)} className="btn-back">
              <FontAwesomeIcon icon={faArrowLeft} className="text-xs" />
              Back
            </button>
            <p role="alert" className="error-text">{detailError}</p>
          </div>
        ) : (
          <p role="status" className="loading-text">Loading...</p>
        )}
      </div>
    );
  }

  return (
    <div className="page">
      <div className="container">
        <header className="mb-8">
          <h1 className="page-title">Job Scraper</h1>
          <p className="page-subtitle">
            {Object.values(SOURCE_LABELS).join(" · ")}
          </p>
        </header>

        {noticeBanner}

        <FilterBar
          title={title}
          onTitleChange={setTitle}
          source={source}
          onSourceChange={setSource}
          appliedOnly={appliedOnly}
          onAppliedOnlyChange={changeView}
          openCount={openCount}
          appliedCount={appliedCount}
          remoteOnly={remoteOnly}
          onRemoteChange={setRemoteOnly}
          usOnly={usOnly}
          onUsChange={setUsOnly}
          allTech={TECH}
          selectedStack={selectedStack}
          onToggleTech={toggleTech}
        />

        <PostingList
          postings={filtered}
          onSelect={selectPosting}
          loading={loading}
          error={error}
          onRetry={() => setReloadKey((n) => n + 1)}
          sort={sort}
          setSort={setSort}
          appliedOnly={appliedOnly}
        />
      </div>
    </div>
  )
};

export default App;
