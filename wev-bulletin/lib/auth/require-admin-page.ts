import 'server-only';

import { redirect } from 'next/navigation';
import type { User } from '@supabase/supabase-js';
import { requireCatalogueEditor } from './require-admin';

/**
 * Gate for the admin (catalogue editing) pages. Unauthenticated users go to
 * login; non-admins, and everyone on a hosted site, to the locale home page.
 */
export async function requireAdminPage(locale: string): Promise<User> {
  const result = await requireCatalogueEditor();
  if (result.ok) return result.user;

  if (result.response.status === 403) {
    redirect(`/${locale}`);
  }
  redirect(`/${locale}/login`);
}
