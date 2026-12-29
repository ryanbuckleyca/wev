import { afterEach, describe, expect, it, vi } from 'vitest';
import { isCatalogueEditable } from './catalogue';
import { requireCatalogueEditor } from './auth/require-admin';

describe('isCatalogueEditable', () => {
  afterEach(() => vi.unstubAllEnvs());

  it.each([
    ['http://localhost:54321', true],
    ['http://127.0.0.1:55321', true],
    ['https://abc.supabase.co', false],
    ['', false],
  ])('%s → %s', (url, expected) => {
    vi.stubEnv('SUPABASE_URL', '');
    vi.stubEnv('NEXT_PUBLIC_SUPABASE_URL', url);
    expect(isCatalogueEditable()).toBe(expected);
  });

  it('allows edits from the app in Docker, which reaches the local database by another name', () => {
    vi.stubEnv('SUPABASE_URL', 'http://host.docker.internal:54321');
    vi.stubEnv('NEXT_PUBLIC_SUPABASE_URL', 'http://localhost:54321');
    expect(isCatalogueEditable()).toBe(true);
  });

  it('refuses edits on a hosted database before looking at the user', async () => {
    vi.stubEnv('SUPABASE_URL', 'https://abc.supabase.co');
    const result = await requireCatalogueEditor();
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.response.status).toBe(403);
  });
});
