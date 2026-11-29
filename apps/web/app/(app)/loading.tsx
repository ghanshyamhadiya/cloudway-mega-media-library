/** Shown while a workspace page is on its way. The shell stays put around it. */
export default function WorkspaceRouteLoading() {
  return (
    <main
      className="route-loading mx-auto w-full max-w-[1400px] p-4 sm:p-6 lg:p-8"
      aria-busy="true"
      aria-live="polite"
    >
      <span className="sr-only">Loading…</span>
      <div>
        <div className="skeleton skeleton-line" style={{ width: "9rem", "--i": 0 } as React.CSSProperties} />
        <div className="skeleton mt-5" style={{ height: "3.25rem", width: "min(26rem, 80%)", "--i": 1 } as React.CSSProperties} />
        <div className="skeleton skeleton-line mt-5" style={{ width: "min(32rem, 90%)", "--i": 2 } as React.CSSProperties} />
      </div>
      <div className="route-loading-grid">
        {Array.from({ length: 6 }, (_, index) => (
          <div key={index} style={{ "--i": index + 3 } as React.CSSProperties}>
            <span className="skeleton skeleton-frame" style={{ "--i": index + 3 } as React.CSSProperties} />
          </div>
        ))}
      </div>
    </main>
  );
}
