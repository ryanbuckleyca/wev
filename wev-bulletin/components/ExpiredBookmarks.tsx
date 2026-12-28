'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/Button';
import { createClient } from '@/lib/supabase/client';
import { safeUrl } from '@/lib/url';

/** A bookmark whose job is gone; only these details were kept. */
export interface ExpiredBookmark {
  job_id: string;
  job_title: string | null;
  organization: string | null;
  listing_url: string | null;
}

interface ExpiredBookmarksProps {
  bookmarks: ExpiredBookmark[];
  userId: string;
  onRemoved: (jobId: string) => void;
}

/** Bookmarks of jobs that left the board, each removable by the user. */
export default function ExpiredBookmarks({ bookmarks, userId, onRemoved }: ExpiredBookmarksProps) {
  const t = useTranslations('bookmarks');
  const [removing, setRemoving] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  if (bookmarks.length === 0) return null;

  const remove = async (jobId: string) => {
    setRemoving(jobId);
    setFailed(false);
    const { error } = await createClient()
      .from('bookmarks')
      .delete()
      .eq('user_id', userId)
      .eq('job_id', jobId);
    setRemoving(null);
    if (error) {
      console.error('Removing an expired bookmark failed:', error);
      setFailed(true);
      return;
    }
    onRemoved(jobId);
  };

  return (
    <section className="mt-8" aria-labelledby="expired-bookmarks">
      <h2 id="expired-bookmarks" className="text-lg font-semibold text-foreground">
        {t('expiredTitle')}
      </h2>
      <p className="mb-3 text-sm text-muted-foreground">{t('expiredHint')}</p>
      {failed && (
        <p role="alert" className="mb-3 text-sm text-foreground">
          {t('removeFailed')}
        </p>
      )}
      <ul className="divide-y divide-border rounded-wev-card border border-border bg-card">
        {bookmarks.map((bookmark) => {
          const title = bookmark.job_title || t('expiredListing');
          const url = safeUrl(bookmark.listing_url);
          return (
            <li key={bookmark.job_id} className="flex items-center justify-between gap-4 p-4">
              <div className="min-w-0">
                {url ? (
                  <a
                    href={url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium text-foreground underline-offset-4 hover:underline"
                  >
                    {title}
                  </a>
                ) : (
                  <span className="font-medium text-foreground">{title}</span>
                )}
                {bookmark.organization && (
                  <p className="text-sm text-muted-foreground">{bookmark.organization}</p>
                )}
              </div>
              <Button
                variant="outline"
                size="sm"
                disabled={removing === bookmark.job_id}
                aria-label={`${t('remove')}: ${title}`}
                onClick={() => void remove(bookmark.job_id)}
              >
                {t('remove')}
              </Button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
