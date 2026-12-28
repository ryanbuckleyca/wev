import { NextResponse } from 'next/server';
import { getRequestUser } from '@/lib/auth/request-user';
import { unauthorizedResponse } from '@/lib/http-errors';
import { supabaseServer } from '@/lib/supabase-server';
import normalizeJobsWithSource from '@/lib/normalize-job';
import { resolveOrgSlugs } from '@/lib/bulletin/resolve-org-slugs';
import { resolveSkillLabels, attachSkillLabels, parseLocale } from '@/lib/resolve-skill-labels';
import {
  EMPLOYER_VALUES_EMBED,
  withEmployerValues,
  type EmployerEmbed,
} from '@/lib/jobs/employer-values';

export const dynamic = 'force-dynamic';
export const revalidate = 0;

const BOOKMARK_JOB_FIELDS = `id, job_title, organization, organization_id, location, municipality, province, location_municipalities, location_provinces, location_links, work_type, date_posted, close_date, wage, listing_url, employment_type, summary, is_sse, source_id, sources(name), skills, ${EMPLOYER_VALUES_EMBED}`;

export async function GET(req: Request) {
  try {
    const { searchParams } = new URL(req.url);
    const locale = parseLocale(searchParams.get('locale'));

    const auth = await getRequestUser();
    if (!auth.ok) {
      return unauthorizedResponse('Not authenticated');
    }

    const { user } = auth;
    const adminClient = supabaseServer;
    const { data: bookmarkRows, error: bookmarksError } = await adminClient
      .from('bookmarks')
      .select('job_id, created_at, job_title, organization, listing_url')
      .eq('user_id', user.id)
      .order('created_at', { ascending: false });

    if (bookmarksError) {
      return NextResponse.json({ error: bookmarksError.message }, { status: 500 });
    }

    const jobIds = Array.from(
      new Set(
        (bookmarkRows ?? [])
          .map((row) => row.job_id)
          .filter((jobId): jobId is string => typeof jobId === 'string' && jobId.length > 0),
      ),
    );

    if (jobIds.length === 0) {
      return NextResponse.json({ jobs: [], expired: [] });
    }

    const { data: bookmarkedJobs, error: jobsError } = await adminClient
      .from('jobs')
      .select(BOOKMARK_JOB_FIELDS)
      .in('id', jobIds);

    if (jobsError) {
      return NextResponse.json({ error: jobsError.message }, { status: 500 });
    }

    const jobsById = new Map<string, unknown>(
      withEmployerValues((bookmarkedJobs ?? []) as { id: string; employer?: EmployerEmbed }[]).map(
        (job) => [String(job.id), job],
      ),
    );
    const data = jobIds
      .map((jobId) => jobsById.get(jobId))
      .filter((job): job is Record<string, unknown> => job != null);

    // The job is gone; the bookmark kept its title, employer and link.
    let expiredRows = (bookmarkRows ?? []).filter((row) => row.job_id && !jobsById.has(row.job_id));
    // A job deleted between the two reads had its details saved after the first.
    if (expiredRows.some((row) => row.job_title == null)) {
      const { data: reread, error: rereadError } = await adminClient
        .from('bookmarks')
        .select('job_id, created_at, job_title, organization, listing_url')
        .eq('user_id', user.id)
        .in(
          'job_id',
          expiredRows.map((row) => row.job_id),
        )
        .order('created_at', { ascending: false });
      if (rereadError) {
        return NextResponse.json({ error: rereadError.message }, { status: 500 });
      }
      expiredRows = reread ?? [];
    }
    const expired = expiredRows.map(({ job_id, job_title, organization, listing_url }) => ({
      job_id,
      job_title,
      organization,
      listing_url,
    }));

    const jobsWithSource = normalizeJobsWithSource(data);
    await resolveOrgSlugs(adminClient, jobsWithSource);
    const labelMap = await resolveSkillLabels(adminClient, jobsWithSource, locale);
    const jobs = attachSkillLabels(jobsWithSource, labelMap);

    return NextResponse.json({ jobs, expired });
  } catch (err) {
    const message = err instanceof Error ? err.message : 'Failed to fetch bookmarked jobs';
    return NextResponse.json({ error: message }, { status: 500 });
  }
}
