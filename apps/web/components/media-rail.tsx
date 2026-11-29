"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiUrl, thumbnailUrl, type IndexedItem } from "@/lib/api";
import { Icon } from "@/components/icons";
import { formatSize } from "@/lib/format";
import Link from "next/link";

/** How long the pointer must rest on a tile before it streams a preview. */
const PREVIEW_DELAY = 650;
const PREVIEW_SECONDS = 12;

export function MediaRail({
  title,
  subtitle,
  items,
  index,
  previewsEnabled = true,
  onPlay,
  onShowAll,
  unavailableAccountIds,
}: {
  title: string;
  subtitle?: string;
  items: IndexedItem[];
  index: number;
  previewsEnabled?: boolean;
  onPlay: (item: IndexedItem) => void;
  onShowAll?: () => void;
  unavailableAccountIds?: ReadonlySet<string>;
}) {
  const trackRef = useRef<HTMLUListElement | null>(null);
  const [overflow, setOverflow] = useState({ start: false, end: false });

  const measure = useCallback(() => {
    const track = trackRef.current;
    if (!track) return;
    const max = track.scrollWidth - track.clientWidth;
    setOverflow({ start: track.scrollLeft > 8, end: track.scrollLeft < max - 8 });
  }, []);

  useEffect(() => {
    measure();
    const track = trackRef.current;
    if (!track || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(track);
    return () => observer.disconnect();
  }, [items.length, measure]);

  function page(direction: 1 | -1) {
    const track = trackRef.current;
    if (!track) return;
    track.scrollBy({ left: direction * Math.max(320, track.clientWidth * 0.8), behavior: "smooth" });
  }

  /** Click-drag to pan the rail, the way a touch device already behaves.
   *  A drag past a few pixels suppresses the click so it never opens a file. */
  function beginDrag(event: React.PointerEvent<HTMLUListElement>) {
    const track = trackRef.current;
    if (!track || event.pointerType === "touch" || event.button !== 0) return;
    const startX = event.clientX;
    const startScroll = track.scrollLeft;
    let moved = false;

    const onMove = (move: PointerEvent) => {
      const delta = move.clientX - startX;
      if (!moved && Math.abs(delta) > 4) {
        moved = true;
        track.dataset.dragging = "true";
      }
      if (moved) track.scrollLeft = startScroll - delta;
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      if (moved) window.setTimeout(() => delete track.dataset.dragging, 0);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }

  if (items.length === 0) return null;

  return (
    <section
      // The first rails animate on a delay as the page settles; later ones are
      // driven by scroll position instead, so nothing animates off screen.
      className={index < 3 ? "rail" : "rail scroll-reveal"}
      style={index < 3 ? { animationDelay: `${index * 90}ms` } : undefined}
      aria-label={title}
    >
      <header className="rail-head">
        <div className="min-w-0">
          <h2 className="truncate text-base font-bold tracking-[-0.02em]">{title}</h2>
          {subtitle && <p className="truncate text-xs text-[var(--muted)]">{subtitle}</p>}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {onShowAll && <button type="button" className="btn-ghost px-2 text-xs" aria-label={`Show all ${title}`} onClick={onShowAll}>Show all</button>}
          <button
            type="button"
            className="rail-arrow"
            aria-label={`Scroll ${title} left`}
            disabled={!overflow.start}
            onClick={() => page(-1)}
          >
            <Icon name="chevron" size={16} className="rotate-180" />
          </button>
          <button
            type="button"
            className="rail-arrow"
            aria-label={`Scroll ${title} right`}
            disabled={!overflow.end}
            onClick={() => page(1)}
          >
            <Icon name="chevron" size={16} />
          </button>
        </div>
      </header>

      <div className="rail-viewport" data-start={overflow.start || undefined} data-end={overflow.end || undefined}>
        <ul className="rail-track" ref={trackRef} onScroll={measure} onPointerDown={beginDrag}>
          {items.map((item, position) => (
            <li key={item.id} className="rail-item" style={{ animationDelay: `${Math.min(position, 8) * 45}ms` }}>
              <PreviewTile item={item} enabled={previewsEnabled} unavailable={unavailableAccountIds?.has(item.account_id)} onPlay={() => onPlay(item)} />
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export function PreviewTile({
  item,
  enabled,
  onPlay,
  unavailable = false,
}: {
  item: IndexedItem;
  enabled: boolean;
  onPlay: () => void;
  unavailable?: boolean;
}) {
  const timer = useRef<number | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [playable, setPlayable] = useState(true);
  const isVideo = item.media_type === "video";
  // Previews are a nicety; real playback and a hidden tab both outrank them,
  // and a preview streaming in the background is what starves the player.
  const active = previewing && enabled && !unavailable;

  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    },
    [],
  );

  function enter() {
    // Only after a deliberate hover: every preview is a real range request to
    // the provider, so a pointer sweeping across the rail must not start any.
    if (!isVideo || !playable || !enabled || unavailable) return;
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setPreviewing(true), PREVIEW_DELAY);
  }

  function leave() {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    setPreviewing(false);
  }

  return (
    <article
      className="card-tile"
      data-tile-id={item.id}
      data-previewing={active || undefined}
      onPointerEnter={enter}
      onPointerLeave={leave}
      onFocus={enter}
      onBlur={leave}
    >
      <button
        type="button"
        className="card-surface card-media"
        onClick={(event) => {
          // A drag that panned the rail must not also open a file.
          if ((event.currentTarget.closest(".rail-track") as HTMLElement | null)?.dataset.dragging) {
            return;
          }
          navigator.vibrate?.(8);
          onPlay();
        }}
        aria-label={item.media_type ? `Play ${item.name}` : item.name}
        disabled={!item.media_type || unavailable}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- authenticated bytes come from the API. */}
        <img
          src={thumbnailUrl(item)}
          alt=""
          loading="lazy"
          className="card-image"
          onLoad={(event) => { event.currentTarget.classList.add("is-loaded"); event.currentTarget.style.visibility = "visible"; }}
          onError={(event) => { event.currentTarget.classList.remove("is-loaded"); event.currentTarget.style.visibility = "hidden"; }}
        />

        {active && (
          <video
            ref={videoRef}
            className="card-preview"
            src={`${apiUrl(`/files/${item.id}/stream`)}#t=0,${PREVIEW_SECONDS}`}
            muted
            autoPlay
            loop
            playsInline
            preload="metadata"
            crossOrigin="use-credentials"
            onError={() => {
              // Formats the browser cannot decode fall back to the still.
              setPlayable(false);
              setPreviewing(false);
            }}
          />
        )}

        <span className="card-scrim" aria-hidden="true" />
        {item.media_type && (
          <span className="card-play" aria-hidden="true">
            <Icon name="play" size={18} />
          </span>
        )}
        {item.size_bytes !== null && (
          <span className="card-size numeric" aria-hidden="true">
            {formatSize(item.size_bytes)}
          </span>
        )}
      </button>
      <div className="card-meta">
        <p className="card-name" title={item.name}>
          {item.name}
        </p>
        <p className="card-account" title={item.account_display_name}>
          {item.account_display_name}
        </p>
        {unavailable && <Link href="/accounts" className="btn-secondary mt-2 text-xs">Reconnect account</Link>}
        {!unavailable && !item.media_type && <a href={apiUrl(`/files/${item.id}/download`)} className="btn-secondary mt-2 text-xs">Download</a>}
      </div>
    </article>
  );
}
