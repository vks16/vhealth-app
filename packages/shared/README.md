# packages/shared

Code both `console/` and `admin/` use, imported as `@shared/*`. It has no `package.json` or `node_modules`; each app resolves its imports.

- `components/ui/` — the UI kit (Button, Card, Dialog, Field, Input, PageHeader, ResponsiveTable, …), exported from `components/ui/index.ts`.
- `components/` — the app frame (`AppShell`), maintenance banner, theme toggle.
- `lib/api.ts` — `apiFetch` (bearer token, one refresh on 401, `ApiError` from the server's error envelope) and token storage (only the refresh token is kept in the browser).
- `lib/auth.tsx` — `AuthProvider` and `useAuth` (signed-in user, login, logout).
- `lib/orders.ts` — order types and labels shared by the console order page and the admin order panel.
- `lib/tickets.ts` — ticket types, status colours and `authorLabel`, shared by the console and admin ticket pages.
- `lib/maintenance.ts` — maintenance status hook.
- `styles/theme.css`, `assets/logo.svg` — design tokens and logo.

Tests (`*.test.ts`) run in both apps' `npm test`; lint runs in both apps' `npm run lint`. A new dependency must be added to **both** apps' `package.json`.

The visual system adapts the Vercel DESIGN.md from [VoltAgent/awesome-design-md](https://github.com/VoltAgent/awesome-design-md) (MIT) and Apple's Human Interface Guidelines, with its own colours.
