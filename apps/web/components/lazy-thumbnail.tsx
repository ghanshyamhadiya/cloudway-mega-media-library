"use client";

import { useState } from "react";

export function LazyThumbnail({ src, className }: { src: string; className: string }) {
  const [state, setState] = useState<"loading" | "loaded" | "failed">("loading");
  if (state === "failed") return null;

  // eslint-disable-next-line @next/next/no-img-element -- the browser sends the session cookie directly to the media API.
  return <img
    src={src}
    alt=""
    loading="lazy"
    decoding="async"
    fetchPriority="low"
    className={`${className} lazy-thumbnail`}
    data-loaded={state === "loaded" ? "" : undefined}
    onLoad={() => setState("loaded")}
    onError={() => setState("failed")}
  />;
}
