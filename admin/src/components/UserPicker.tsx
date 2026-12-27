import { useEffect, useId, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { apiFetch } from '@shared/lib/api';
import { Input } from '@shared/components/ui';

/** An account picked in the user picker. */
export interface PickedUser {
  id: number;
  email: string;
}

/**
 * Search existing accounts by email (or name) and pick several. Shows the picked ones as removable
 * chips. Uses GET /platform/users?q=, debounced so typing doesn't send a request per key.
 */
export function UserPicker({ label, hint, value, onChange }: {
  label: string;
  hint?: string;
  value: PickedUser[];
  onChange: (users: PickedUser[]) => void;
}) {
  const id = useId();
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');
  useEffect(() => {
    const t = setTimeout(() => setQuery(text.trim()), 250);
    return () => clearTimeout(t);
  }, [text]);
  const results = useQuery({
    queryKey: ['platform', 'user-search', query],
    queryFn: () => apiFetch<{ items: PickedUser[] }>(`/api/v1/platform/users?limit=8&q=${encodeURIComponent(query)}`).then(r => r.items),
    enabled: query.length >= 2,
  });
  const picked = new Set(value.map(u => u.id));
  const options = (results.data ?? []).filter(u => !picked.has(u.id));

  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-small font-medium">{label}</label>
      {value.length > 0 && (
        <ul className="mb-2 flex flex-wrap gap-2" aria-label="Picked people">
          {value.map(u => (
            <li key={u.id} className="inline-flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--surface-2)] py-0.5 pl-3 pr-1 text-small">
              {u.email}
              <button type="button" onClick={() => onChange(value.filter(v => v.id !== u.id))}
                className="inline-flex h-8 w-8 items-center justify-center rounded-full hover:bg-[var(--border)]" aria-label={`Remove ${u.email}`}>
                <X size={14} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <Input id={id} type="search" value={text} onChange={e => setText(e.target.value)} placeholder="Search by email" autoComplete="off"
        aria-describedby={hint ? `${id}-hint` : undefined} />
      {query.length >= 2 && (
        <ul role="listbox" aria-label="Matching accounts" className="mt-1 max-h-56 overflow-y-auto rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--card)]">
          {results.isLoading && <li className="px-3 py-2 text-small text-[var(--muted)]">Searching…</li>}
          {!results.isLoading && options.length === 0 && <li className="px-3 py-2 text-small text-[var(--muted)]">No other accounts match</li>}
          {options.map(u => (
            <li key={u.id} role="option" aria-selected={false}>
              <button type="button" onClick={() => { onChange([...value, { id: u.id, email: u.email }]); setText(''); }}
                className="block min-h-11 w-full px-3 text-left text-small hover:bg-[var(--surface-2)] sm:min-h-9">
                {u.email}
              </button>
            </li>
          ))}
        </ul>
      )}
      {hint && <p id={`${id}-hint`} className="mt-1.5 text-xs text-[var(--muted)]">{hint}</p>}
    </div>
  );
}
