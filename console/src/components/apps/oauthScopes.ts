/** OAuth scopes an app can request (server: OAUTH_SCOPE_GRANTS in app/api/deps.py). */
export const OAUTH_SCOPES: { value: string; label: string }[] = [
  { value: 'profile:read', label: 'Read profile' },
  { value: 'profile:write', label: 'Update profile' },
  { value: 'nutrition:read', label: 'Read meals' },
  { value: 'nutrition:write', label: 'Log meals' },
  { value: 'exercise:read', label: 'Read exercise' },
  { value: 'exercise:write', label: 'Log exercise' },
  { value: 'body:read', label: 'Read body metrics' },
  { value: 'body:write', label: 'Log body metrics' },
  { value: 'habits:read', label: 'Read habits' },
  { value: 'habits:write', label: 'Log habits' },
  { value: 'dashboard:read', label: 'Read dashboard' },
  { value: 'mcp', label: 'MCP access' },
  { value: 'offline_access', label: 'Refresh tokens (offline access)' },
];
