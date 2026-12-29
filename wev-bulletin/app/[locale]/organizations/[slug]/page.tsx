import { notFound } from 'next/navigation';
import { getTranslations } from 'next-intl/server';
import { getOrganizationBySlug, getOrganizationJobs } from '@/lib/organizations/server-data';
import { ORG_JOBS_PER_PAGE } from '@/lib/organizations/constants';
import { activityWindowToDays, parseOrgJobsActivityWindow } from '@/lib/organizations/params';
import { OrganizationJobsList } from '@/components/OrganizationJobRow';
import OrganizationProfileHeader from '@/components/OrganizationProfileHeader';
import SimplePagination from '@/components/SimplePagination';
import PageLayout from '@/components/PageLayout';

/** Prefer ISR for anonymous org profile HTML. */
export const revalidate = 60;

interface PageProps {
  params: Promise<{ locale: string; slug: string }>;
  searchParams: Promise<{ [key: string]: string | string[] | undefined }>;
}

/** SEO metadata for a single organization profile page. */
export async function generateMetadata({ params }: PageProps) {
  const { locale, slug } = await params;
  const org = await getOrganizationBySlug(slug);

  if (!org) return {};

  const { pickOrgLocalizedText } = await import('@/lib/organizations/localized');

  return {
    title: org.name,
    description: pickOrgLocalizedText(org, 'description', locale) || undefined,
  };
}

/** Anonymous ISR organization profile; auth-gated match UI hydrates client-side. */
export default async function OrganizationDetailPage({ params, searchParams }: PageProps) {
  const { locale, slug } = await params;
  const resolvedSearchParams = await searchParams;
  const t = await getTranslations({ locale, namespace: 'organizations' });
  const tAdmin = await getTranslations({ locale, namespace: 'admin.organizations' });
  const tSectors = await getTranslations({ locale, namespace: 'taxonomy.sectors' });

  const parsedPage =
    typeof resolvedSearchParams.page === 'string' ? parseInt(resolvedSearchParams.page, 10) : 1;
  const page = isNaN(parsedPage) || parsedPage < 1 ? 1 : parsedPage;

  // Only by URL (?activity=all): prod has no older jobs, main keeps them all.
  const activityRaw =
    typeof resolvedSearchParams.activity === 'string' ? resolvedSearchParams.activity : undefined;
  const activityWindow = parseOrgJobsActivityWindow(activityRaw);
  const activityDays = activityWindowToDays(activityWindow);
  const showingRecentOnly = activityWindow === '42d';

  const org = await getOrganizationBySlug(slug);

  if (!org) {
    notFound();
  }

  const { jobs, total } = await getOrganizationJobs({
    orgId: org.id,
    page,
    locale,
    activityDays,
  });
  const totalPages = Math.max(1, Math.ceil(total / ORG_JOBS_PER_PAGE));

  if (page > totalPages && page > 1) {
    notFound();
  }

  const baseUrl = `/${locale}/organizations/${slug}`;
  const paginationExtra = activityWindow !== '42d' ? { activity: activityWindow } : undefined;

  return (
    <PageLayout maxWidth="lg">
      <OrganizationProfileHeader
        org={org}
        locale={locale}
        editHref={`/${locale}/admin/organizations/${org.id}/edit`}
        editLabel={tAdmin('edit')}
        sectorLabel={
          org.sector_id && tSectors.has(`${org.sector_id}.label`)
            ? tSectors(`${org.sector_id}.label`)
            : null
        }
      />

      <div className="space-y-4">
        <h2 className="mb-6 text-2xl font-bold text-foreground">
          {showingRecentOnly ? t('jobs', { count: total }) : t('jobsAll', { count: total })}
        </h2>

        {jobs.length === 0 ? (
          <div className="bg-muted p-8 rounded-wev-card text-center text-muted-foreground">
            {showingRecentOnly ? t('noJobsForOrg') : t('noJobsForOrgAll')}
          </div>
        ) : (
          <OrganizationJobsList jobs={jobs} org={{ name: org.name, slug: org.slug }} />
        )}

        {total > ORG_JOBS_PER_PAGE && (
          <SimplePagination
            currentPage={page}
            totalPages={totalPages}
            baseUrl={baseUrl}
            extraParams={paginationExtra}
          />
        )}
      </div>
    </PageLayout>
  );
}
