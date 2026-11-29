export function Pagination({ offset, total, pageSize, pending, onChange }: {
  offset: number; total: number; pageSize: number; pending?: boolean;
  onChange: (offset: number) => void;
}) {
  if (total === 0 && offset === 0) return null;
  return (
    <nav aria-label="Result pages" className="mt-5 flex flex-wrap items-center justify-between gap-3">
      <span className="text-sm text-[var(--muted)]" role="status">
        {total === 0 || offset >= total ? 0 : offset + 1}–{Math.min(offset + pageSize, total)} of {total}
      </span>
      <div className="flex gap-2">
        <button type="button" className="btn-secondary" disabled={pending || offset === 0}
          onClick={() => onChange(Math.max(0, offset - pageSize))}>Previous page</button>
        <button type="button" className="btn-secondary" disabled={pending || offset + pageSize >= total}
          onClick={() => onChange(offset + pageSize)}>Next page</button>
      </div>
    </nav>
  );
}
