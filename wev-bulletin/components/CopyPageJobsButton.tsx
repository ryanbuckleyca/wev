'use client';

import { useState, useEffect, useRef } from 'react';
import { useTranslations, useLocale } from 'next-intl';
import { JobPosting } from '@/lib/supabase';
import { formatCompensation } from '@/lib/compensation/helpers';
import { jobWhere } from '@/lib/bulletin/job-places';
import Button from './Button';

function formatDate(dateString: string, locale?: string): string {
  // Parse date string - if it doesn't have timezone, treat as UTC
  let date: Date;
  if (
    typeof dateString === 'string' &&
    !dateString.endsWith('Z') &&
    !dateString.match(/[+-]\d{2}:\d{2}$/)
  ) {
    date = new Date(dateString + 'Z');
  } else {
    date = new Date(dateString);
  }
  return date.toLocaleDateString(locale || 'en-CA', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    timeZone: 'America/New_York',
  });
}

function compensationTranslations(t: ReturnType<typeof useTranslations>) {
  return {
    perYear: t('jobCard.perYear'),
    perHour: t('jobCard.perHour'),
    statedHoursPerWeek: (hours: number) => t('jobCard.statedHoursPerWeek', { hours }),
    volunteer: t('jobCard.volunteer'),
    internship: t('jobCard.internship'),
  };
}

function formatHowMuch(
  job: JobPosting,
  t: ReturnType<typeof useTranslations>,
  locale?: string,
): string {
  const display = formatCompensation(job, locale || 'en-CA', compensationTranslations(t));
  const primary = (display.primary || '').trim();
  if (!display.isStructured && !(job.wage || '').trim() && (primary === 'N/A' || !primary)) {
    return t('jobCard.nA');
  }
  return display.secondary ? `${display.primary} (${display.secondary})` : display.primary;
}

function formatJobsAsText(
  jobs: JobPosting[],
  t: ReturnType<typeof useTranslations>,
  locale?: string,
): string {
  return jobs
    .map((job) => {
      const lines = [
        `${t('jobCard.who')} ${job.organization}`,
        `${t('jobCard.what')} ${job.job_title}`,
        `${t('jobCard.where')} ${jobWhere(job) || t('jobCard.nA')}`,
        ...(job.summary ? [`${t('jobCard.why')} ${job.summary}`] : []),
        ...(job.date_posted
          ? [`${t('jobCard.when')} ${t('jobCard.posted')} ${formatDate(job.date_posted, locale)}`]
          : []),
        `${t('jobCard.howMuch')} ${formatHowMuch(job, t, locale)}`,
      ];
      return lines.join('\n');
    })
    .join('\n\n');
}

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function formatJobsAsHTML(
  jobs: JobPosting[],
  t: ReturnType<typeof useTranslations>,
  locale?: string,
): string {
  return jobs
    .map((job) => {
      const what = job.listing_url
        ? `<a href="${escapeHtml(job.listing_url)}">${escapeHtml(job.job_title)}</a>`
        : escapeHtml(job.job_title);
      const lines = [
        `<b>${t('jobCard.who')}</b> ${escapeHtml(job.organization)}`,
        `<b>${t('jobCard.what')}</b> ${what}`,
        `<b>${t('jobCard.where')}</b> ${escapeHtml(jobWhere(job) || t('jobCard.nA'))}`,
        ...(job.summary ? [`<b>${t('jobCard.why')}</b> ${escapeHtml(job.summary)}`] : []),
        ...(job.date_posted
          ? [
              `<b>${t('jobCard.when')}</b> ${t('jobCard.posted')} ${escapeHtml(formatDate(job.date_posted, locale))}`,
            ]
          : []),
        `<b>${t('jobCard.howMuch')}</b> ${escapeHtml(formatHowMuch(job, t, locale))}`,
      ];
      return lines.join('<br>');
    })
    .join('<br><br>');
}

interface CopyPageJobsButtonProps {
  jobs: JobPosting[];
  buttonClassName?: string;
}

export default function CopyPageJobsButton({ jobs, buttonClassName }: CopyPageJobsButtonProps) {
  const t = useTranslations();
  const locale = useLocale();
  const [copied, setCopied] = useState(false);
  const copiedTimeoutRef = useRef<NodeJS.Timeout | null>(null);

  // Clear any existing timeout when component unmounts
  useEffect(() => {
    return () => {
      if (copiedTimeoutRef.current) {
        clearTimeout(copiedTimeoutRef.current);
      }
    };
  }, []);

  const handleCopy = async () => {
    if (jobs.length === 0) return;

    // Clear any existing timeout
    if (copiedTimeoutRef.current) {
      clearTimeout(copiedTimeoutRef.current);
    }

    try {
      const text = formatJobsAsText(jobs, t, locale);
      const html = formatJobsAsHTML(jobs, t, locale);

      // Use Clipboard API with both HTML and plain text formats
      // This matches what the browser copies when you manually select and copy
      const clipboardItem = new ClipboardItem({
        'text/html': new Blob([html], { type: 'text/html' }),
        'text/plain': new Blob([text], { type: 'text/plain' }),
      });

      await navigator.clipboard.write([clipboardItem]);
      setCopied(true);

      // Set timeout to reset copied state
      copiedTimeoutRef.current = setTimeout(() => {
        setCopied(false);
        copiedTimeoutRef.current = null;
      }, 2000);
    } catch (err) {
      console.error('Failed to copy with ClipboardItem, trying plain text:', err);
      // Fallback to plain text if ClipboardItem fails
      try {
        const text = formatJobsAsText(jobs, t, locale);
        await navigator.clipboard.writeText(text);
        setCopied(true);

        copiedTimeoutRef.current = setTimeout(() => {
          setCopied(false);
          copiedTimeoutRef.current = null;
        }, 2000);
      } catch (textErr) {
        console.error('Failed to copy:', textErr);
        // Final fallback for older browsers
        const textArea = document.createElement('textarea');
        textArea.value = formatJobsAsText(jobs, t, locale);
        document.body.appendChild(textArea);
        textArea.select();
        try {
          document.execCommand('copy');
          setCopied(true);

          copiedTimeoutRef.current = setTimeout(() => {
            setCopied(false);
            copiedTimeoutRef.current = null;
          }, 2000);
        } catch (fallbackErr) {
          console.error('Fallback copy failed:', fallbackErr);
        }
        document.body.removeChild(textArea);
      }
    }
  };

  return (
    <div
      title={jobs.length > 0 ? t('buttons.copyPageJobsTitle', { count: jobs.length }) : undefined}
    >
      <Button
        onClick={handleCopy}
        disabled={copied || jobs.length === 0}
        variant="secondary"
        size="md"
        fullWidth={false}
        className={buttonClassName}
      >
        {copied ? t('buttons.copied') : t('buttons.copyPageJobs')}
      </Button>
    </div>
  );
}
