/**
 * Start every unstable_cache key with this. `npm run dev` and `npm run dev:full`
 * share a cache folder, so without it one shows the other database's rows.
 */
export const CACHE_DATABASE = [process.env.NEXT_PUBLIC_SUPABASE_URL ?? ''];
