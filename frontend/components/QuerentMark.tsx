/**
 * The Querent logo mark: a "Q" drawn as a speech bubble (round, with one square
 * corner) plus a short tail inside it, because the product is about asking questions.
 * Drawn in currentColor so the parent decides its colour; app/icon.svg is the same
 * shape on a blue tile, used as the browser-tab icon.
 */

export function QuerentMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden className={className}>
      <path d="M19 12a7 7 0 1 0-7 7h7z" />
      <path d="M12.5 12.5 16 16" />
    </svg>
  );
}
