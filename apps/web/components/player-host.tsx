"use client";

import { createContext, useCallback, useContext, useMemo, useState } from "react";
import type { IndexedItem } from "@/lib/api";
import { MediaPlayer, type PlaybackState } from "@/components/media-player";
import { findTilePoster, PLAYER_MORPH, startViewTransition, tagMorph } from "@/lib/view-transition";

type PlayerHostValue = {
  /** The file currently loaded in the player, or null. */
  playing: IndexedItem | null;
  /** Opens a file, expanding the clicked library tile into the player. */
  open: (item: IndexedItem) => void;
  close: () => void;
};

const PlayerHostContext = createContext<PlayerHostValue | null>(null);

/**
 * Owns the one player for the whole workspace.
 *
 * The player used to be rendered by each page, so leaving the library ended
 * playback. Hosting it above the routes is what lets a minimised video keep
 * playing in the corner while you browse accounts, files or settings.
 */
export function PlayerHostProvider({ children }: { children: React.ReactNode }) {
  const [playing, setPlaying] = useState<IndexedItem | null>(null);
  const [playbackState, setPlaybackState] = useState<PlaybackState>("loading");
  const [playbackAttempt, setPlaybackAttempt] = useState(0);

  const open = useCallback((item: IndexedItem) => {
    const poster = findTilePoster(item.id);
    const start = () => {
      setPlaying(item);
      setPlaybackState("loading");
      setPlaybackAttempt(0);
      // Hand the name straight to the player. The player carries this name from
      // CSS, so if the tile kept it too the incoming snapshot would contain it
      // twice and the browser would abort the whole transition.
      tagMorph(poster, null);
    };
    if (!poster) {
      start();
      return;
    }
    tagMorph(poster, PLAYER_MORPH);
    void startViewTransition(start, "morph");
  }, []);

  const close = useCallback(() => {
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    const poster = playing ? findTilePoster(playing.id) : null;
    void startViewTransition(() => {
      setPlaying(null);
      setPlaybackState("loading");
      // Tagged inside the update, never before it: the outgoing snapshot is
      // taken first, and two elements sharing a name there aborts the whole
      // transition. Here the player is on its way out as the tile takes over.
      tagMorph(poster, PLAYER_MORPH);
    }, "morph").finally(() => tagMorph(poster, null));
  }, [playing]);

  const value = useMemo(() => ({ playing, open, close }), [playing, open, close]);

  return (
    <PlayerHostContext.Provider value={value}>
      {children}
      {playing && (
        <MediaPlayer
          // Keyed by file only: a retry must keep the player's own state, such
          // as the position to resume at, and remount just the media element.
          key={playing.id}
          item={playing}
          state={playbackState}
          attempt={playbackAttempt}
          onStateChange={setPlaybackState}
          onRetry={() => {
            setPlaybackState("loading");
            setPlaybackAttempt((value) => value + 1);
          }}
          onClose={close}
          onNavigate={(next) => {
            setPlaying(next);
            setPlaybackState("loading");
            setPlaybackAttempt(0);
          }}
        />
      )}
    </PlayerHostContext.Provider>
  );
}

export function usePlayerHost(): PlayerHostValue {
  const value = useContext(PlayerHostContext);
  if (value === null) throw new Error("usePlayerHost must be used inside a PlayerHostProvider");
  return value;
}
