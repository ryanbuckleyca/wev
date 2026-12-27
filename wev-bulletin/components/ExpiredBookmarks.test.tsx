import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ExpiredBookmarks from './ExpiredBookmarks';

const { result, eq } = vi.hoisted(() => ({
  result: { error: null as { message: string } | null },
  eq: vi.fn(),
}));

vi.mock('next-intl', () => ({ useTranslations: () => (key: string) => key }));
vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    from: () => ({
      delete: () => ({
        eq: (...first: unknown[]) => {
          eq(...first);
          return {
            eq: async (...second: unknown[]) => {
              eq(...second);
              return result;
            },
          };
        },
      }),
    }),
  }),
}));

const bookmark = {
  job_id: 'job-1',
  job_title: 'Old role',
  organization: 'Co-op',
  listing_url: 'https://example.com/1',
};

describe('ExpiredBookmarks', () => {
  beforeEach(() => {
    result.error = null;
    eq.mockClear();
  });

  it('shows what the bookmark kept, and removes it', async () => {
    const onRemoved = vi.fn();
    render(<ExpiredBookmarks bookmarks={[bookmark]} userId="u1" onRemoved={onRemoved} />);

    expect(screen.getByRole('link', { name: 'Old role' })).toHaveAttribute(
      'href',
      'https://example.com/1',
    );
    expect(screen.getByText('Co-op')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /remove/ }));
    await waitFor(() => expect(onRemoved).toHaveBeenCalledWith('job-1'));
    expect(eq.mock.calls).toEqual([
      ['user_id', 'u1'],
      ['job_id', 'job-1'],
    ]);
  });

  it('keeps the bookmark and says so when removing fails', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    result.error = { message: 'offline' };
    const onRemoved = vi.fn();
    render(<ExpiredBookmarks bookmarks={[bookmark]} userId="u1" onRemoved={onRemoved} />);

    await userEvent.click(screen.getByRole('button', { name: /remove/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('removeFailed');
    expect(onRemoved).not.toHaveBeenCalled();
  });

  it('copes with a job that left no details, and an unsafe link', () => {
    render(
      <ExpiredBookmarks
        bookmarks={[
          { job_id: 'a', job_title: null, organization: null, listing_url: null },
          { ...bookmark, job_id: 'b', listing_url: 'javascript:alert(1)' },
        ]}
        userId="u1"
        onRemoved={vi.fn()}
      />,
    );
    expect(screen.getByText('expiredListing')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });
});
