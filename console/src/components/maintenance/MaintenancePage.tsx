import { useEffect } from 'react';
import { Link } from 'react-router-dom';
import { Clock } from 'lucide-react';
import logo from '@shared/assets/logo.svg';

interface MaintenancePageProps {
  /** Optional note set by the admin, e.g. "Back at 6 PM IST". */
  note: string | null;
  /** Signed-in non-admin: show who they are and a sign-out link instead of "Admin sign in". */
  signedInAs?: string | null;
  onSignOut?: () => void;
}

/** Full-screen page everyone except admins sees while maintenance mode is on. */
export function MaintenancePage({ note, signedInAs, onSignOut }: MaintenancePageProps) {
  useEffect(() => {
    const previous = document.title;
    document.title = 'Under maintenance · Vhealth';
    return () => {
      document.title = previous;
    };
  }, []);

  return (
    <div className="relative min-h-[100dvh] overflow-hidden bg-[var(--bg)] text-[var(--fg)]">
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -top-48 left-1/2 h-[34rem] w-[34rem] -translate-x-1/2 rounded-full bg-[var(--accent)] opacity-[0.14] blur-3xl sm:h-[44rem] sm:w-[44rem]" />
        <div className="absolute -bottom-56 -right-32 h-[26rem] w-[26rem] rounded-full bg-[var(--accent)] opacity-[0.10] blur-3xl" />
        <div className="absolute -bottom-56 -left-32 h-[22rem] w-[22rem] rounded-full bg-[var(--accent)] opacity-[0.06] blur-3xl" />
        <div className="absolute inset-0 opacity-70 [background-image:radial-gradient(var(--border)_1px,transparent_1px)] [background-size:22px_22px] [mask-image:radial-gradient(ellipse_at_center,black_20%,transparent_70%)]" />
      </div>

      <main className="relative mx-auto flex min-h-[100dvh] max-w-3xl flex-col items-center justify-center px-5 py-14 text-center sm:px-8">
        <div className="relative mb-9 sm:mb-11">
          <span aria-hidden="true" className="absolute inset-0 rounded-[24px] bg-[var(--accent)] opacity-40 blur-2xl" />
          <img
            src={logo}
            alt="Vhealth"
            width={96}
            height={96}
            className="relative h-20 w-20 rounded-[22px] shadow-2xl sm:h-24 sm:w-24"
          />
        </div>

        <span className="mb-6 inline-flex items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--card)] px-3.5 py-1.5 text-xs font-medium text-[var(--muted)] shadow-sm sm:text-sm">
          <span className="relative flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full rounded-full bg-[var(--warning-fg)] opacity-60 motion-safe:animate-ping" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-[var(--warning-fg)]" />
          </span>
          Maintenance in progress
        </span>

        <h1 className="text-display font-extrabold leading-[1.05] tracking-tight sm:text-6xl md:text-7xl">
          Under maintenance
        </h1>
        <p className="mt-4 text-2xl font-semibold text-[var(--accent)] sm:mt-5 sm:text-3xl">
          Coming back soon
        </p>
        <p className="mt-6 max-w-xl text-base leading-relaxed text-[var(--muted)] sm:text-lg">
          We're making some improvements to Vhealth. Thanks for your patience; everything will be back shortly.
        </p>

        {note && (
          <div className="mt-9 inline-flex max-w-full items-center gap-3 rounded-2xl sm:max-w-md border border-[var(--border)] bg-[var(--card)] px-5 py-4 text-left shadow-sm">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--accent)]/15 text-[var(--accent)]">
              <Clock size={18} aria-hidden="true" />
            </span>
            <p className="min-w-0 break-words text-base font-medium">{note}</p>
          </div>
        )}

        <p className="mt-10 text-sm text-[var(--muted)]">This page reloads by itself when we're back.</p>
        <div className="mt-3 text-sm text-[var(--muted)]">
          {signedInAs ? (
            <>
              Signed in as <span className="font-medium text-[var(--fg)]">{signedInAs}</span>
              <span className="mx-2" aria-hidden="true">·</span>
              <button type="button" onClick={onSignOut} className="font-medium text-[var(--accent)] hover:underline">
                Sign out
              </button>
            </>
          ) : (
            <Link to="/login" className="font-medium text-[var(--accent)] hover:underline">
              Admin sign in
            </Link>
          )}
        </div>
      </main>
    </div>
  );
}
