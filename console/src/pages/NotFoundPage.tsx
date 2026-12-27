import { Link } from 'react-router-dom';

/** Shown for an unknown console address. */
export function NotFoundPage() {
  return (
    <div className="max-w-md">
      <h1 className="mb-2 text-2xl font-semibold tracking-display">Page not found</h1>
      <p className="text-sm text-[var(--muted)] mb-4">There is nothing at this address.</p>
      <Link to="/" className="text-sm text-[var(--accent)]">Go to Organizations</Link>
    </div>
  );
}
