import { useEffect, useState, useMemo } from "react";
import { getPostings, getPosting, setApplied, generateDigest, dismissPosting } from "./api/postings";
import type { JobPostingCard, JobPostingDetail } from "./types";
import { sortPostings, type SortKey } from "./utils/sort";
import FilterBar from "./components/FilterBar";
import PostingList from "./components/PostingList";
import PostingDetail from "./components/PostingDetail";


const TECH = ["Java", "Spring Boot", "Python", "FastAPI", "JavaScript","React"];
const US_MARKERS = /\b(US|USA|U\.S\.|United States|Remote \(US|US-Remote|AMER|NAMER)\b/i;
const US_STATE_CODES = /,\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b/;
const CA_PROVINCE_CODES = /,\s*(AB|BC|MB|NB|NL|NS|NT|NU|ON|PE|QC|SK|YT)\b/;
const NON_US = /\b(Germany|Netherlands|UK|United Kingdom|London|Berlin|Poland|Romania|India|Canada|Australia|Singapore|Japan|Switzerland|Belgium|Spain|France|Sweden|Ireland)\b/i;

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
  // Key ("source:posting_id") of the posting whose digest request failed.
  const [digestFailedFor, setDigestFailedFor] = useState<string | null>(null);

  const [postings, setPostings] = useState<JobPostingCard[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);


  const isUS = (location: string | null | undefined): boolean => {
    if(!location) return false;
    if(NON_US.test(location) || CA_PROVINCE_CODES.test(location)) return false;

    return US_MARKERS.test(location) || US_STATE_CODES.test(location);
  }

  // Clear the old detail here, not in an effect, so the loading view shows
  // right away instead of after an extra render.
  const selectPosting = (posting: JobPostingCard | null) => {
    setSelected(posting);
    setDetail(null);
    setDigestFailedFor(null);
  }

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
        setError(e instanceof Error ? e.message: "Failed to load postings!")
      } finally {
        setLoading(false);
      }
    }

    load();

    return () => controller.abort();
  }, []);

  useEffect(() => {
    if(!selected) return;

    let cancelled = false;

    getPosting(selected.source, selected.posting_id)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch(() => {
        if (!cancelled) setDetail(null);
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
  const digestLoading = digestKey !== null && digestKey !== digestFailedFor;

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
  }, [digestSource, digestPostingId]);

  const filtered = useMemo(() => {
    const result = postings.filter((p) => {
      if (title && !p.title.toLocaleLowerCase().includes(title.toLocaleLowerCase())) return false;
      if (source && p.source !== source) return false;
      if (remoteOnly && !p.remote) return false;
      if (usOnly && !isUS(p.location)) return false;
      if (appliedOnly !== Boolean(p.applied)) return false;
      if (selectedStack.length && !selectedStack.every(t => p.stack?.includes(t))) return false;

      return true;
  });

    return sortPostings(result, sort);
  }, [postings, title, source, remoteOnly, usOnly, appliedOnly, selectedStack, sort]);

  const appliedCount = useMemo(() => postings.filter((p) => p.applied).length, [postings]);
  const openCount = postings.length - appliedCount;

  async function toggleApplied(posting: JobPostingCard) {
    const previousPostings = postings;
    const previousDetail = detail;
    const next = !posting.applied;
    const appliedAt = next ? new Date().toISOString() : null;

    setPostings((ps) =>
      ps.map((p) =>
        p.source === posting.source && p.posting_id === posting.posting_id
          ? {...p, applied: next, applied_at: appliedAt}
          : p
      )
    );

    setDetail((d) =>
      d && d.source === posting.source && d.posting_id === posting.posting_id
        ? { ...d, applied: next, applied_at: appliedAt }
        : d
    )

    try {
      await setApplied(posting.source, posting.posting_id, next);
    } catch {
      setPostings(previousPostings);
      setDetail(previousDetail);
    }
  }

  async function dismiss(posting: JobPostingCard) {
    const previousPostings = postings;
    const isSame = (p: JobPostingCard) => p.source === posting.source && p.posting_id === posting.posting_id;

    setPostings((ps) => ps.filter((p) => !isSame(p)));
    selectPosting(null);

    try {
      await dismissPosting(posting.source, posting.posting_id);
    } catch {
      setPostings(previousPostings);
    }
  }

  const toggleTech = (tech: string) => setSelectedStack((prev) => prev.includes(tech) ? prev.filter((t) => t !== tech) : [...prev, tech]);

  if(selected) {
    return detail ? (
      <PostingDetail
        posting={detail}
        digestLoading={digestLoading}
        onBack={() => selectPosting(null)}
        onToggleApplied={toggleApplied}
        onDismiss={dismiss}
      />
    ) : (
      <div className="page">
        <p className="loading-text">Loading...</p>
      </div>
    )
  }

  return (
    <div className="page">
      <div className="container">
        <header className="mb-8">
          <h1 className="page-title">Job Scraper</h1>
          <p className="page-subtitle">
            Ashby &middot; Dice &middot; Greenhouse &middot; Hacker News &middot; Lever &middot; Peraton &middot; RemoteOk &middot; Workable &middot; Workday
          </p>
        </header>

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

        <PostingList postings={filtered} onSelect={selectPosting} loading={loading} error={error} sort={sort} setSort={setSort} appliedOnly={appliedOnly} />
      </div>
    </div>
  )
};

export default App;