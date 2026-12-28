import { isLoopbackHostname } from '@/lib/supabase/browser-url';

/** The local database, seen from the app running in Docker. */
const DOCKER_HOST = 'host.docker.internal';

/**
 * Jobs and organizations are edited in the main local database and published to
 * the hosted ones (`npm run publish:prod`), which are read-only copies holding
 * SSE rows only. See "Data: local to prod" in the root README.
 */
export function isCatalogueEditable(): boolean {
  // SUPABASE_URL is server-only; the browser falls back to the public URL.
  const url = process.env.SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL;
  try {
    const { hostname } = new URL(url ?? '');
    return isLoopbackHostname(hostname) || hostname === DOCKER_HOST;
  } catch {
    return false;
  }
}
