"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { FormEvent, useEffect, useRef, useState } from "react";
import { api, apiUrl, thumbnailUrl, CloudAccount, IndexedItem, IndexedItems } from "@/lib/api";
import { Icon } from "@/components/icons";
import { EmptyAccounts } from "@/components/empty-accounts";
import { usePlayerHost } from "@/components/player-host";
import { formatSize } from "@/lib/format";
import { needsReconnect } from "@/lib/account-availability";
import { invalidateCloudContent } from "@/lib/query-invalidation";
import { Pagination } from "@/components/pagination";
import { syncActive, syncMessage, syncStatusKey, useLibrarySync } from "@/lib/library-sync";

type Crumb = { id: string | null; name: string };

/** Files stay listed from the local index when their account loses its session,
 *  but they cannot be streamed. Mark only those, so one expired account never
 *  takes the rest of the library down with it. */
function isUnavailable(account: CloudAccount | undefined) {
  return needsReconnect(account);
}

type KindFilter = "all" | "file" | "folder";
type ViewMode = "grid" | "list";

export default function FilesPage() {
  const queryClient = useQueryClient();
  const accounts = useQuery({
    queryKey: ["cloud-accounts"],
    queryFn: () => api<CloudAccount[]>("/cloud-accounts"),
  });
  const initializedAccounts = useRef(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [accountPanelOpen, setAccountPanelOpen] = useState(false);
  const [activeAccountId, setActiveAccountId] = useState<string | null>(null);
  const [crumbs, setCrumbs] = useState<Crumb[]>([{ id: null, name: "All accounts" }]);
  const [kind, setKind] = useState<KindFilter>("all");
  const [view, setView] = useState<ViewMode>("grid");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const { open: openMedia } = usePlayerHost();
  const folderId = activeAccountId ? (crumbs.at(-1)?.id ?? null) : null;
  const accountMap = new Map(accounts.data?.map((account) => [account.id, account]));
  const syncStatus = useLibrarySync(Boolean(accounts.data?.length));
  const completed = useRef(new Set<string>());

  useEffect(() => {
    let changed = false;
    for (const job of syncStatus.data ?? []) {
      if (job.status === "succeeded" && job.run_id && !completed.current.has(job.run_id)) {
        completed.current.add(job.run_id);
        changed = true;
      }
    }
    if (changed) void invalidateCloudContent(queryClient);
  }, [queryClient, syncStatus.data]);

  useEffect(() => {
    if (!accounts.data || initializedAccounts.current) return;
    setSelectedIds(
      accounts.data.filter((account) => account.enabled).map((account) => account.id),
    );
    initializedAccounts.current = true;
  }, [accounts.data]);

  const listing = useQuery({
    queryKey: ["indexed-files", selectedIds, activeAccountId, folderId, search, kind, offset],
    enabled: selectedIds.length > 0,
    queryFn: () => {
      const params = new URLSearchParams({ limit: "500", kind, offset: String(offset) });
      if (activeAccountId && folderId && !search) {
        params.set("account_id", activeAccountId);
        params.set("folder_id", folderId);
      } else {
        params.set("account_ids", selectedIds.join(","));
        params.set("flat", "true");
        if (search) params.set("q", search);
      }
      return api<IndexedItems>(`/files?${params}`);
    },
  });

  const syncableAccounts = (accounts.data ?? []).filter(
    (account) =>
      selectedIds.includes(account.id) && account.enabled && !needsReconnect(account)
      && !syncStatus.data?.some((job) => job.account_id === account.id && syncActive(job)),
  );
  const sync = useMutation({
    mutationFn: async () => {
      const results = await Promise.allSettled(
        syncableAccounts.map((account) =>
          api(`/cloud-accounts/${account.id}/sync-jobs`, { method: "POST" }),
        ),
      );
      return results.flatMap((result, index) =>
        result.status === "rejected" ? [syncableAccounts[index]?.display_name ?? "Unknown account"] : [],
      );
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: syncStatusKey });
    },
  });

  function returnToUnified() {
    setOffset(0);
    setActiveAccountId(null);
    setCrumbs([{ id: null, name: "All accounts" }]);
    setSearch("");
    setSearchInput("");
  }

  function toggleAccount(id: string) {
    setSelectedIds((current) =>
      current.includes(id) ? current.filter((value) => value !== id) : [...current, id],
    );
    returnToUnified();
  }

  function submitSearch(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setActiveAccountId(null);
    setCrumbs([{ id: null, name: "All accounts" }]);
    setSearch(searchInput.trim());
  }

  function changeKind(value: KindFilter) {
    setKind(value);
    setOffset(0);
  }

  function openFolder(item: IndexedItem) {
    setOffset(0);
    setActiveAccountId(item.account_id);
    setCrumbs((current) =>
      activeAccountId
        ? [...current, { id: item.id, name: item.name }]
        : [{ id: null, name: "All accounts" }, { id: item.id, name: item.name }],
    );
    setSearch("");
    setSearchInput("");
  }

  const noAccounts = accounts.isSuccess && accounts.data.length === 0;

  return (
    <main
      className="page-enter mx-auto w-full max-w-[1400px] p-4 sm:p-6 lg:p-8"
      data-ui="file-command-center"
    >
      <header className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <p className="eyebrow">File index</p>
          <h1 className="mt-2 text-2xl font-bold tracking-[-0.03em] sm:text-3xl">
            Indexed cloud files
          </h1>
          <p className="mt-2 max-w-xl text-sm text-[var(--muted)]">
            Browse, search, stream, and download from your latest read-only MEGA index.
          </p>
        </div>
        <button
          type="button"
          disabled={syncableAccounts.length === 0 || sync.isPending}
          onClick={() => sync.mutate()}
          className="btn-primary w-full sm:w-auto"
        >
          {sync.isPending ? <span className="reel" aria-hidden="true" /> : <Icon name="refresh" size={18} />}
          {sync.isPending ? "Queuing selected…" : "Sync selected"}
        </button>
      </header>

      {accounts.isPending && <FilesSkeleton label="Loading accounts…" />}
      {accounts.isError && <ErrorMessage message={accounts.error.message} />}
      {noAccounts && (
        <div className="mt-8">
          <EmptyAccounts />
        </div>
      )}

      {!noAccounts && accounts.data && (
        <>
          <section
            className="panel mt-6 grid gap-4 p-4 sm:p-5 xl:grid-cols-[minmax(240px,.8fr)_minmax(320px,1.2fr)]"
            aria-label="File commands"
          >
            <div className="relative">
              <span className="field-label">Accounts</span>
              <button
                type="button"
                aria-expanded={accountPanelOpen}
                aria-controls="account-filter-panel"
                disabled={Boolean(activeAccountId)}
                onClick={() => setAccountPanelOpen((open) => !open)}
                className="field-control mt-1.5 flex items-center justify-between gap-2 text-left text-sm font-medium disabled:opacity-60"
              >
                <span className="truncate">
                  <span className="numeric">{selectedIds.length}</span> of{" "}
                  <span className="numeric">{accounts.data.length}</span> selected
                </span>
                <Icon name="chevron" size={15} className="shrink-0 rotate-90 text-[var(--faint)]" />
              </button>
              {activeAccountId && (
                <p className="mt-1.5 text-xs text-[var(--muted)]">
                  Folder browsing is scoped to {accountMap.get(activeAccountId)?.display_name}.
                </p>
              )}
              {accountPanelOpen && !activeAccountId && (
                <div
                  id="account-filter-panel"
                  className="reveal absolute z-20 mt-1.5 max-h-80 w-full overflow-y-auto rounded-xl border border-[var(--line)] bg-[var(--surface)] p-1.5 shadow-[var(--shadow-lg)]"
                >
                  <label className="row flex min-h-10 cursor-pointer items-center gap-2.5 rounded-lg px-2.5 text-sm font-medium">
                    <input
                      type="checkbox"
                      aria-label="All accounts"
                      checked={selectedIds.length === accounts.data.length && accounts.data.length > 0}
                      onChange={() => {
                        setSelectedIds(
                          selectedIds.length === accounts.data.length
                            ? []
                            : accounts.data.map((account) => account.id),
                        );
                        returnToUnified();
                      }}
                      className="checkbox"
                    />
                    All accounts
                  </label>
                  <div className="divider my-1" />
                  {accounts.data.map((account) => (
                    <label
                      key={account.id}
                      className="row flex min-h-12 cursor-pointer items-center gap-2.5 rounded-lg px-2.5"
                    >
                      <input
                        type="checkbox"
                        aria-label={account.display_name}
                        checked={selectedIds.includes(account.id)}
                        onChange={() => toggleAccount(account.id)}
                        className="checkbox"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">
                          {account.display_name}
                        </span>
                        <span className="block text-xs capitalize text-[var(--muted)]">
                          {account.provider} · {account.status.replaceAll("_", " ")}
                          {!account.enabled && " · disabled"}
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </div>
            <form
              onSubmit={submitSearch}
              className="flex min-w-0 flex-col gap-2 min-[440px]:flex-row min-[440px]:items-end"
            >
              <label className="min-w-0 flex-1">
                <span className="field-label">Search selected accounts</span>
                <span className="relative mt-1.5 block">
                  <Icon
                    name="search"
                    size={17}
                    className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]"
                  />
                  <input
                    value={searchInput}
                    onChange={(event) => setSearchInput(event.target.value)}
                    placeholder="Search files and folders"
                    disabled={selectedIds.length === 0}
                    className="field-control field-control-icon"
                  />
                </span>
              </label>
              <button disabled={selectedIds.length === 0} className="btn-secondary min-h-11 px-4">
                <Icon name="search" size={16} />
                Search
              </button>
            </form>
            <div className="flex flex-wrap items-center gap-2 xl:col-span-2">
              <div className="segment" aria-label="Item type filter">
                {([['all', 'All'], ['file', 'Files only'], ['folder', 'Folders only']] as const).map(
                  ([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      aria-pressed={kind === value}
                      onClick={() => changeKind(value)}
                    >
                      {label}
                    </button>
                  ),
                )}
              </div>
              <div className="segment ml-auto" aria-label="View layout">
                {([['grid', 'Grid', 'dashboard'], ['list', 'List', 'menu']] as const).map(
                  ([value, label, icon]) => (
                    <button
                      key={value}
                      type="button"
                      aria-pressed={view === value}
                      onClick={() => setView(value)}
                    >
                      <Icon name={icon} size={15} />
                      {label}
                    </button>
                  ),
                )}
              </div>
            </div>
          </section>

          {sync.data && sync.data.length > 0 && (
            <p className="notice-banner mt-4" data-tone="warning" role="alert">
              Could not queue sync for {sync.data.join(", ")}.
            </p>
          )}
          {syncStatus.isError && <p role="status">Sync status is temporarily unavailable.</p>}
          <div aria-live="polite">
            {syncStatus.data?.filter((job) => selectedIds.includes(job.account_id) && job.run_id).map((job) => (
              <p key={job.account_id} className="notice-banner mt-4" data-tone={job.status === "failed" ? "warning" : undefined}>
                {accountMap.get(job.account_id)?.display_name} · {syncMessage(job)}
              </p>
            ))}
          </div>

          <nav
            className="mt-5 flex min-h-10 max-w-full items-center gap-1 overflow-x-auto pb-1 text-sm"
            aria-label="Folder breadcrumbs"
          >
            <Icon name="folder" size={16} className="mr-1.5 shrink-0 text-[var(--faint)]" />
            {crumbs.map((crumb, index) => (
              <span key={`${crumb.id}-${index}`} className="flex shrink-0 items-center gap-1">
                {index > 0 && <Icon name="chevron" size={13} className="text-[var(--faint)]" />}
                <button
                  type="button"
                  className="btn-ghost min-h-8 max-w-48 truncate px-2 text-sm"
                  onClick={() => {
                    setOffset(0);
                    if (index === 0) returnToUnified();
                    else {
                      setCrumbs(crumbs.slice(0, index + 1));
                      setSearch("");
                      setSearchInput("");
                    }
                  }}
                >
                  {crumb.name}
                </button>
              </span>
            ))}
            {search && (
              <span className="badge ml-1.5 shrink-0">Search: “{search}”</span>
            )}
          </nav>

          {selectedIds.length === 0 && (
            <section className="panel mt-4 p-8 text-center sm:p-10">
              <h2 className="text-base font-semibold">No accounts selected</h2>
              <p className="mt-2 text-sm text-[var(--muted)]">
                Choose one or more accounts to build a unified file view.
              </p>
            </section>
          )}
          {selectedIds.length > 0 && listing.isPending && (
            <FilesSkeleton label="Loading indexed files…" />
          )}
          {listing.isError && <ErrorMessage message={listing.error.message} />}
          {listing.isSuccess && listing.data.total === 0 && (
            <section className="panel mt-4 p-8 text-center sm:p-10">
              <div className="mx-auto grid h-11 w-11 place-items-center rounded-xl border border-[var(--line)] text-[var(--muted)]">
                <Icon name="search" size={19} />
              </div>
              <h2 className="mt-4 text-base font-semibold">
                {search
                  ? "No matching items"
                  : activeAccountId
                    ? "This folder is empty"
                    : "No indexed results"}
              </h2>
              <p className="mt-2 text-sm text-[var(--muted)]">
                Sync selected accounts to refresh indexed metadata.
              </p>
            </section>
          )}
          {listing.data && listing.data.items.length > 0 && view === "grid" && (
            <section
              className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5"
              aria-label="Files and folders"
            >
              {listing.data.items.map((item) => (
                <ItemTile
                  key={`${item.kind}-${item.id}`}
                  item={item}
                  account={accountMap.get(item.account_id)}
                  onOpen={() => openFolder(item)}
                  onPlay={() => openMedia(item)}
                />
              ))}
            </section>
          )}
          {listing.data && listing.data.items.length > 0 && view === "list" && (
            <section className="panel mt-3 overflow-hidden" aria-label="Files and folders">
              <div className="table-head hidden grid-cols-[minmax(0,2fr)_110px_170px_190px] gap-3 px-5 py-2.5 xl:grid">
                <span>Name</span>
                <span>Size</span>
                <span>Type</span>
                <span>Actions</span>
              </div>
              <div className="grid gap-3 p-3 sm:grid-cols-2 xl:block xl:p-0">
                {listing.data.items.map((item) => (
                  <ItemRow
                    key={`${item.kind}-${item.id}`}
                    item={item}
                    account={accountMap.get(item.account_id)}
                    onOpen={() => openFolder(item)}
                    onPlay={() => openMedia(item)}
                  />
                ))}
              </div>
            </section>
          )}
          {listing.data && selectedIds.length > 0 && (
            <Pagination offset={offset} total={listing.data.total} pageSize={500}
              pending={listing.isFetching} onChange={setOffset} />
          )}
        </>
      )}

    </main>
  );
}

function ItemRow({
  item,
  account,
  onOpen,
  onPlay,
}: {
  item: IndexedItem;
  account?: CloudAccount;
  onOpen: () => void;
  onPlay: () => void;
}) {
  const provider = item.provider || account?.provider || "Cloud";
  const accountName = item.account_display_name || account?.display_name || "Cloud account";
  const unavailable = isUnavailable(account);
  const detail =
    item.kind === "folder"
      ? `Folder · ${provider}`
      : `${item.mime_type ?? item.extension ?? "File"} · ${provider}`;
  return (
    <article className="row grid min-w-0 gap-3 rounded-xl border border-[var(--line)] p-4 xl:grid-cols-[minmax(0,2fr)_110px_170px_190px] xl:items-center xl:rounded-none xl:border-x-0 xl:border-t-0 xl:px-5 xl:last:border-b-0">
      <button
        type="button"
        disabled={item.kind !== "folder"}
        onClick={onOpen}
        className="flex min-h-10 min-w-0 items-center gap-3 rounded-lg text-left disabled:cursor-default"
      >
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-[var(--line)] bg-[var(--surface-2)] text-[var(--muted-strong)]">
          <Icon name={item.kind === "folder" ? "folder" : item.media_type ? "media" : "file"} size={17} />
        </span>
        <span className="min-w-0">
          <span className="block truncate text-sm font-semibold">{item.name}</span>
          <span
            className="badge mt-1 truncate"
            title={account?.provider_account_id ?? accountName}
          >
            {accountName}{account?.provider_account_id ? ` · ${account.provider_account_id}` : ""}
          </span>
        </span>
      </button>
      <p className="flex justify-between text-sm text-[var(--muted)] xl:block">
        <span className="font-medium xl:hidden">Size</span>
        <span className="numeric">{formatSize(item.size_bytes)}</span>
      </p>
      <p className="flex min-w-0 justify-between gap-3 text-sm text-[var(--muted)] xl:block">
        <span className="font-medium xl:hidden">Type</span>
        <span className="truncate">{unavailable ? "Unavailable · account needs reconnecting" : detail}</span>
      </p>
      {item.kind === "file" ? (
        unavailable ? (
          <Link href="/accounts" className="btn-secondary min-w-0 px-3 xl:flex-none">
            <Icon name="refresh" size={15} />
            Reconnect
          </Link>
        ) : (
          <div className="grid grid-cols-2 gap-2 xl:flex">
            <a
              href={apiUrl(`/files/${item.id}/download`)}
              className="btn-secondary min-w-0 px-3 xl:flex-none"
            >
              <Icon name="download" size={15} />
              Download
            </a>
            {item.media_type ? (
              <button type="button" onClick={onPlay} className="btn-primary min-w-0 px-3 xl:flex-none">
                <Icon name="media" size={15} />
                {item.media_type === "video" ? "Watch" : "Play"}
              </button>
            ) : (
              <span />
            )}
          </div>
        )
      ) : (
        <span className="hidden xl:block" />
      )}
    </article>
  );
}

function ItemTile({
  item,
  account,
  onOpen,
  onPlay,
}: {
  item: IndexedItem;
  account?: CloudAccount;
  onOpen: () => void;
  onPlay: () => void;
}) {
  const accountName = item.account_display_name || account?.display_name || "Cloud account";
  const isFolder = item.kind === "folder";
  const unavailable = isUnavailable(account);
  const playable = Boolean(item.media_type) && !unavailable;
  return (
    <article className="tile group relative flex flex-col" data-unavailable={unavailable || undefined}>
      <button
        type="button"
        onClick={isFolder ? onOpen : playable ? onPlay : undefined}
        disabled={!isFolder && !playable}
        aria-label={isFolder ? `Open ${item.name}` : playable ? `Play ${item.name}` : item.name}
        className="tile-surface relative block aspect-video w-full overflow-hidden disabled:cursor-default"
      >
        <Thumbnail key={thumbnailUrl(item)} item={item} />
        {playable && (
          <span className="tile-play" aria-hidden="true">
            <Icon name="play" size={20} />
          </span>
        )}
        {unavailable && !isFolder && (
          <span className="tile-badge" aria-hidden="true">
            <Icon name="lock" size={13} />
            Unavailable
          </span>
        )}
        {isFolder && (
          <span className="tile-badge" aria-hidden="true">
            <Icon name="folder" size={13} />
            Folder
          </span>
        )}
        {!isFolder && item.size_bytes !== null && (
          <span className="tile-size numeric" aria-hidden="true">
            {formatSize(item.size_bytes)}
          </span>
        )}
      </button>
      <div className="flex min-w-0 flex-1 flex-col gap-1.5 p-3">
        <p className="line-clamp-2 min-w-0 text-[0.8125rem] font-semibold leading-5" title={item.name}>
          {item.name}
        </p>
        <p className="truncate text-[0.6875rem] text-[var(--muted)]" title={accountName}>
          {accountName}
        </p>
        {item.kind === "file" && unavailable && (
          <div className="mt-auto pt-1.5">
            <Link href="/accounts" className="btn-secondary min-h-9 w-full px-2 text-xs">
              <Icon name="refresh" size={14} />
              Reconnect account
            </Link>
          </div>
        )}
        {item.kind === "file" && !unavailable && (
          <div className="mt-auto flex flex-wrap gap-1.5 pt-1.5">
            {item.media_type && (
              <button
                type="button"
                onClick={onPlay}
                className="btn-primary min-h-9 flex-1 px-2 text-xs"
              >
                <Icon name="media" size={14} />
                {item.media_type === "video" ? "Watch" : "Play"}
              </button>
            )}
            <a
              href={apiUrl(`/files/${item.id}/download`)}
              className={`btn-secondary min-h-9 px-2.5 text-xs ${item.media_type ? "" : "flex-1"}`}
              aria-label={`Download ${item.name}`}
            >
              <Icon name="download" size={14} />
              {item.media_type ? "" : "Download"}
            </a>
          </div>
        )}
      </div>
    </article>
  );
}

function Thumbnail({ item }: { item: IndexedItem }) {
  const previewable =
    item.kind === "file" &&
    (Boolean(item.media_type) || (item.mime_type ?? "").startsWith("image/"));
  const [failed, setFailed] = useState(false);

  if (!previewable || failed) {
    const icon = item.kind === "folder" ? "folder" : item.media_type ? "media" : "file";
    return (
      <span className={`tile-fallback tile-fallback-${item.kind === "folder" ? "folder" : "file"}`}>
        <Icon name={icon} size={26} />
        {item.extension && <span className="tile-ext">{item.extension.toUpperCase()}</span>}
      </span>
    );
  }
  return (
    <>
      <span className="tile-fallback tile-fallback-file" aria-hidden="true">
        <Icon name={item.media_type ? "media" : "file"} size={26} />
      </span>
      {/* eslint-disable-next-line @next/next/no-img-element -- provider bytes proxied by our API, not a static asset */}
      <img
        src={thumbnailUrl(item)}
        alt=""
        loading="lazy"
        decoding="async"
        onError={() => setFailed(true)}
        className="tile-image"
      />
    </>
  );
}

function FilesSkeleton({ label }: { label: string }) {
  return (
    <div className="panel mt-4 p-5" aria-live="polite">
      <span className="sr-only">{label}</span>
      {[0, 1, 2].map((item) => (
        <div
          key={item}
          className="flex items-center gap-3.5 border-b border-[var(--line)] py-3 last:border-0"
        >
          <div className="skeleton h-9 w-9" style={{ "--i": item } as React.CSSProperties} />
          <div className="skeleton h-3.5 flex-1" style={{ "--i": item } as React.CSSProperties} />
          <div className="skeleton hidden h-3.5 w-20 sm:block" style={{ "--i": item } as React.CSSProperties} />
        </div>
      ))}
    </div>
  );
}

function ErrorMessage({ message }: { message: string }) {
  return (
    <p className="error-banner mt-4" role="alert">
      {message}
    </p>
  );
}
