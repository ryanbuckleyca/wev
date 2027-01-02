'use client';

import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { safeUrl } from '@/lib/url';
import { formatOrgLocationLabel } from '@/lib/organizations/utils';
import {
  getOrgGovernanceDisplayLabel,
  hasPublicGovernanceSubtype,
} from '@/lib/organizations/governance-labels';
import { pickOrgLocalizedText } from '@/lib/organizations/localized';
import { computeOrgValueMatch } from '@/lib/organizations/value-match';
import type { OrgRecord } from '@/lib/organizations/types';
import OrgValuesMatchFooter from './OrgValuesMatchFooter';
import ForeignTag from './ForeignTag';
import SectorTooltip from './SectorTooltip';
import GovernanceTooltip from './GovernanceTooltip';
import { buttonVariants } from '@/components/ui/Button';
import { cn } from '@/lib/utils';
import { isCatalogueEditable } from '@/lib/catalogue';
import { useAuth } from '@/contexts/AuthContext';
import { useProfile } from '@/contexts/ProfileContext';

interface Props {
  org: OrgRecord;
  locale: string;
  /** Admin edit URL; shown only to an admin, on the main local database. */
  editHref?: string | null;
  editLabel?: string;
  sectorLabel?: string | null;
}

/**
 * Org profile header. Auth, admin edit link, and value-match are resolved
 * client-side so the surrounding page HTML stays anonymously cacheable.
 */
export default function OrganizationProfileHeader({
  org,
  locale,
  editHref: editHrefForAdmin,
  editLabel,
  sectorLabel = null,
}: Props) {
  const t = useTranslations('organizations');
  const { user, role } = useAuth();
  const { profile } = useProfile();

  const isLoggedIn = Boolean(user);
  const isEditor = role === 'admin' && isCatalogueEditable();
  const editHref = isEditor && editHrefForAdmin ? editHrefForAdmin : null;
  const valueMatch =
    profile != null
      ? computeOrgValueMatch(profile.values_rated, org.values_list, org.values_rated)
      : null;

  const websiteUrl = safeUrl(org.website);
  const values = org.values_list ?? [];
  const locationLabel = formatOrgLocationLabel(org);
  const description = pickOrgLocalizedText(org, 'description', locale);
  const mission = pickOrgLocalizedText(org, 'mission_statement', locale);
  const governanceLabel = getOrgGovernanceDisplayLabel(org, t);

  return (
    <div className="mb-8">
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-6">
        <div className="flex-1">
          <div className="flex items-center gap-3 mb-6">
            <h1 className="text-3xl font-bold text-foreground">{org.name}</h1>
            <ForeignTag country={org.country} />
          </div>

          <div className="flex flex-col sm:flex-row sm:items-center gap-x-6 gap-y-2 text-muted-foreground mt-4">
            {governanceLabel && (
              <div className="flex flex-col items-start gap-1.5">
                <span className="font-medium text-foreground">
                  {hasPublicGovernanceSubtype(org.governance_subtype)
                    ? t('orgGovernance')
                    : t('orgType')}
                  :
                </span>{' '}
                <GovernanceTooltip subtype={org.governance_subtype} label={governanceLabel} />
              </div>
            )}

            {sectorLabel && (
              <div className="flex flex-col items-start gap-1.5">
                <span className="font-medium text-foreground">{t('sector')}:</span>{' '}
                <SectorTooltip sectorId={org.sector_id} label={sectorLabel} />
              </div>
            )}

            {websiteUrl && (
              <div className="flex flex-col items-start gap-1.5">
                <span className="font-medium text-foreground">{t('website')}:</span>{' '}
                <a
                  href={websiteUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-primary hover:underline font-medium"
                >
                  {websiteUrl}
                </a>
              </div>
            )}
          </div>
        </div>

        {editHref && editLabel && (
          <Link
            href={editHref}
            className={cn(buttonVariants({ variant: 'secondary', size: 'sm' }))}
          >
            {editLabel}
          </Link>
        )}
      </div>

      {(values.length > 0 || org.language || locationLabel) && (
        <OrgValuesMatchFooter
          values={values}
          valueScore={valueMatch?.valueScore ?? null}
          sharedValues={valueMatch?.sharedValues ?? []}
          isLoggedIn={isLoggedIn}
          className="mt-6 rounded-wev-card border border-border bg-muted px-4 py-3"
          language={org.language}
          locationLabel={locationLabel}
        />
      )}

      {description && (
        <div className="mt-8 border-border">
          <h2 className="text-lg font-semibold text-foreground mb-3">{t('description')}</h2>
          <p className="text-foreground whitespace-pre-wrap leading-relaxed">{description}</p>
        </div>
      )}

      {mission && (
        <div className="mt-8 pt-8 border-t border-border">
          <h2 className="text-lg font-semibold text-foreground mb-3">{t('missionStatement')}</h2>
          <p className="text-foreground whitespace-pre-wrap leading-relaxed">{mission}</p>
        </div>
      )}
    </div>
  );
}
