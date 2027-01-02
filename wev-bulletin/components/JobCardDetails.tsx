'use client';

import { Fragment } from 'react';
import NextLink from 'next/link';
import { type JobPosting } from '@/lib/supabase';
import { formatCompensation } from '@/lib/compensation/helpers';
import { placeLabel, shownPlaces } from '@/lib/bulletin/job-places';
import { safeUrl } from '@/lib/url';

interface JobCardDetailsProps {
  job: JobPosting;
  locale: string;
  t: (key: string, values?: Record<string, string | number>) => string;
  formatDate: (date: string) => string;
}

/** Every place, each linking to its own posting (the job's for the main place). */
function JobWhere({ job, t }: { job: JobPosting; t: JobCardDetailsProps['t'] }) {
  const places = shownPlaces(job);
  if (!places) {
    return <span className="job-value">{job.location || t('jobCard.nA')}</span>;
  }
  return (
    <span className="job-value">
      {places.map((place, i) => {
        const href = safeUrl(place.link || job.listing_url);
        return (
          <Fragment key={placeLabel(place)}>
            {i > 0 && ' · '}
            {href ? (
              <a href={href} target="_blank" rel="noopener noreferrer" className="job-link">
                {placeLabel(place)}
              </a>
            ) : (
              placeLabel(place)
            )}
          </Fragment>
        );
      })}
    </span>
  );
}

export default function JobCardDetails({ job, locale, t, formatDate }: JobCardDetailsProps) {
  return (
    <div className="job-details py-4 px-5 bg-card">
      <div className="job-detail-line">
        <span className="job-label">{t('jobCard.who')} </span>
        {job.organization_slug ? (
          <NextLink href={`/${locale}/organizations/${job.organization_slug}`} className="job-link">
            {job.organization}
          </NextLink>
        ) : (
          <span className="job-value">{job.organization}</span>
        )}
        <br />
      </div>
      <div className="job-detail-line">
        <span className="job-label">{t('jobCard.what')} </span>
        {job.listing_url ? (
          <a href={job.listing_url} target="_blank" rel="noopener noreferrer" className="job-link">
            {job.job_title}
          </a>
        ) : (
          <span className="job-value">{job.job_title}</span>
        )}
        <br />
      </div>
      <div className="job-detail-line">
        <span className="job-label">{t('jobCard.where')} </span>
        <JobWhere job={job} t={t} />
        <br />
      </div>
      {job.summary && (
        <div className="job-detail-line">
          <span className="job-label">{t('jobCard.why')} </span>
          <span className="job-value">{job.summary}</span>
          <br />
        </div>
      )}
      {job.date_posted && (
        <div className="job-detail-line">
          <span className="job-label">{t('jobCard.when')} </span>
          <span className="job-value">
            {t('jobCard.posted')} {formatDate(job.date_posted)}
          </span>
          <br />
        </div>
      )}
      <div className="job-detail-line">
        {(() => {
          const compensationDisplay = formatCompensation(job, locale, {
            perYear: t('jobCard.perYear'),
            perHour: t('jobCard.perHour'),
            statedHoursPerWeek: (hours) => t('jobCard.statedHoursPerWeek', { hours }),
            volunteer: t('jobCard.volunteer'),
            internship: t('jobCard.internship'),
          });
          return (
            <>
              <span className="job-label">{t('jobCard.howMuch')} </span>
              <span className="job-value">{compensationDisplay.primary}</span>
              {compensationDisplay.secondary && (
                <span className="job-value text-muted-foreground text-sm">
                  {' '}
                  ({compensationDisplay.secondary})
                </span>
              )}
            </>
          );
        })()}
      </div>
    </div>
  );
}
