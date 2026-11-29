"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { api, type CloudAccount, type IndexedItems } from "@/lib/api";
import { Icon } from "@/components/icons";
import { PreviewTile } from "@/components/media-rail";
import { Pagination } from "@/components/pagination";
import { needsReconnect } from "@/lib/account-availability";
import { usePlayerHost } from "@/components/player-host";
import { formatSize } from "@/lib/format";
import { startViewTransition } from "@/lib/view-transition";

type Layout = "grid" | "compact" | "list";
type MediaFilter = "all" | "video" | "audio";
const PAGE_SIZE = 100;
const LAYOUT_KEY = "cloudway-library-layout";
const LAYOUT_EVENT = "cloudway-library-layout-change";
let fallbackLayout: Layout = "grid";
function readLayout(): Layout {
  try {
    const value = window.localStorage.getItem(LAYOUT_KEY);
    return value === "list" || value === "compact" ? value : "grid";
  } catch { return fallbackLayout; }
}
function subscribeLayout(notify: () => void) {
  window.addEventListener("storage", notify);
  window.addEventListener(LAYOUT_EVENT, notify);
  return () => { window.removeEventListener("storage", notify); window.removeEventListener(LAYOUT_EVENT, notify); };
}

function libraryPath(media: MediaFilter, query: string, offset: number, sort: string) {
  const params = new URLSearchParams({ flat: "true", kind: "file", limit: String(PAGE_SIZE), sort, offset: String(offset) });
  if (query) { params.set("q", query); params.set("search_accounts", "true"); }
  if (media !== "all") params.set("media_type", media);
  return `/files?${params}`;
}

export default function LibraryPage() {
  const { playing, open: openMedia } = usePlayerHost();
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [media, setMedia] = useState<MediaFilter>("all");
  const [sort, setSort] = useState("newest");
  const layout = useSyncExternalStore(subscribeLayout, readLayout, () => "grid" as Layout);
  const [offset, setOffset] = useState(0);
  useEffect(() => {
    const timer = window.setTimeout(() => { setSearch(query.trim()); setOffset(0); }, 300);
    return () => window.clearTimeout(timer);
  }, [query]);
  const tabVisible = useTabVisible();

  // One collection across every account, filtered and paginated on the server.
  const accounts = useQuery({
    queryKey: ["cloud-accounts"],
    queryFn: () => api<CloudAccount[]>("/cloud-accounts"),
  });
  const files = useQuery({
    queryKey: ["library-files", media, search, offset, sort],
    queryFn: () => api<IndexedItems>(libraryPath(media, search, offset, sort)),
  });

  const items = useMemo(() => files.data?.items ?? [], [files.data]);
  const unavailableAccountIds = new Set((accounts.data ?? []).filter(needsReconnect).map((account) => account.id));
  function changeLayout(next: Layout) {
    if (next === layout) return;
    const cards = Array.from(document.querySelectorAll<HTMLElement>(".library-entry"));
    cards.forEach((card, index) => { card.style.viewTransitionName = `library-item-${index}`; });
    void startViewTransition(() => {
      fallbackLayout = next;
      try { window.localStorage.setItem(LAYOUT_KEY, next); } catch { /* Layout works without storage. */ }
      window.dispatchEvent(new Event(LAYOUT_EVENT));
    }, "layout").finally(() => cards.forEach((card) => { card.style.viewTransitionName = ""; }));
  }
  const totalBytes = files.data?.total_bytes;

  return (
    <main className="page-enter library-page mx-auto w-full max-w-[1600px] px-4 py-6 sm:px-6 sm:py-8 lg:px-8">
      <header className="library-header">
        <div>
          <p className="eyebrow">YOUR COLLECTION</p>
          <h1>Everything, together.</h1>
          <p className="library-description">One library for all your cloud files. Find something worth opening.</p>
        </div>
        <div className="library-summary" aria-label="Collection summary">
          <strong className="numeric">{files.data ? files.data.total.toLocaleString() : "—"}</strong>
          <span>{media === "all" && !search ? "files across your accounts" : "matching files"}</span>
          {totalBytes !== undefined && <span className="library-summary-size">{formatSize(totalBytes)}</span>}
        </div>
      </header>

      <section className="library-toolbar" aria-label="Library controls">
        <div className="library-toolbar-top">
          <label className="field-icon library-search">
            <Icon name="search" size={18} />
            <input type="search" value={query} onChange={(event) => setQuery(event.target.value)}
              placeholder="Search your entire library…" aria-label="Filter the library" className="input pl-10" />
          </label>
          <label className="library-sort">Sort
            <select aria-label="Sort library" value={sort} onChange={(event) => { setSort(event.target.value); setOffset(0); }}>
              <option value="newest">Newest first</option><option value="name">Name A–Z</option>
            </select>
          </label>
        </div>
        <div className="library-toolbar-bottom">
          <div className="library-filters" role="group" aria-label="Content type">
            {([['all', 'All files'], ['video', 'Videos'], ['audio', 'Audio']] as const).map(([value, label]) => (
              <button key={value} type="button" aria-pressed={media === value} onClick={() => { setMedia(value); setOffset(0); }}>{label}</button>
            ))}
          </div>
          <div className="library-layouts" role="group" aria-label="Library layout">
            {([['grid', '4 per row'], ['compact', '2 per row'], ['list', 'List']] as const).map(([value, label]) => (
              <button key={value} type="button" aria-label={`${label} view`} title={`${label} view`} aria-pressed={layout === value} onClick={() => changeLayout(value)}>
                <LayoutIcon layout={value} /><span>{label}</span>
              </button>
            ))}
          </div>
        </div>
      </section>

      {accounts.isError && <p className="error-banner mt-4" role="alert">Account availability could not be checked. <button type="button" onClick={() => void accounts.refetch()}>Retry</button></p>}
      <section className="library-results" aria-label="Library results" aria-busy={files.isFetching || query.trim() !== search}>
        <div className="library-results-heading"><h2>{search ? `Results for “${search}”` : media === "video" ? "Videos" : media === "audio" ? "Audio" : "All files"}</h2><span>{files.isFetching || query.trim() !== search ? "Updating…" : "All accounts · One collection"}</span></div>
        {!files.isPending && (files.isFetching || query.trim() !== search) && <span className="feed-line" aria-hidden="true" />}
        {files.isPending && <div className={`library-collection is-${layout}`} aria-label="Loading library">{Array.from({ length: 8 }, (_, index) => <div key={index} className="library-skeleton-tile" style={{ "--i": index } as React.CSSProperties}><span className="skeleton skeleton-frame" /><span className="skeleton skeleton-line" /><span className="skeleton skeleton-line" /></div>)}</div>}
        {files.isError && <div className="library-empty" role="alert"><h3>We couldn’t load your library.</h3><p>Check your connection and try again.</p><button type="button" className="btn-secondary" onClick={() => void files.refetch()}>Try again</button></div>}
        {!files.isPending && !files.isError && items.length === 0 && <div className="library-empty">
          <Icon name="search" size={30} /><h3>{search || media !== "all" ? "No matching files" : "Your collection starts here"}</h3>
          <p>{search || media !== "all" ? "Try another search or include all file types." : "Sync your connected accounts to bring their files into one library."}</p>
          {search || media !== "all" ? <button type="button" className="btn-secondary" onClick={() => { setQuery(""); setSearch(""); setMedia("all"); setOffset(0); }}>Clear filters</button> : <a className="btn-primary" href="/accounts">Manage accounts</a>}
        </div>}
        {!files.isError && items.length > 0 && <>
          <div className={`library-collection is-${layout}`} data-layout={layout}>
            {items.map((item, index) => <div className="library-entry" key={item.id} style={{ "--i": index } as React.CSSProperties}>
              <PreviewTile item={item} enabled={playing === null && tabVisible && layout !== "list"} unavailable={unavailableAccountIds.has(item.account_id)} onPlay={() => openMedia(item)} />
              <div className="library-file-details"><span>{item.media_type === "video" ? "Video" : item.media_type === "audio" ? "Audio" : item.extension?.toUpperCase() || "File"}</span><span className="numeric">{formatSize(item.size_bytes)}</span></div>
            </div>)}
          </div>
          <Pagination offset={offset} total={files.data?.total ?? 0} pageSize={PAGE_SIZE} pending={files.isFetching || query.trim() !== search} onChange={(value) => { setOffset(value); document.querySelector('.library-toolbar')?.scrollIntoView?.({ block: 'start', behavior: 'auto' }); }} />
        </>}
      </section>

    </main>
  );
}

/** Nothing should stream into a tab the user is not looking at. */
function useTabVisible() {
  return useSyncExternalStore(
    (notify) => {
      document.addEventListener("visibilitychange", notify);
      return () => document.removeEventListener("visibilitychange", notify);
    },
    () => document.visibilityState === "visible",
    () => true,
  );
}

function LayoutIcon({ layout }: { layout: Layout }) {
  return <svg width="17" height="17" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
    {layout === "list" ? <><path d="M6 4h10M6 9h10M6 14h10"/><path d="M2 4h1M2 9h1M2 14h1"/></> : layout === "compact" ? <>{[2,10].map(x => <rect key={x} x={x} y="4" width="6" height="10" rx="1" />)}</> : <>{[2,10].flatMap(x => [2,10].map(y => <rect key={`${x}-${y}`} x={x} y={y} width="6" height="6" rx="1" />))}</>}
  </svg>;
}
