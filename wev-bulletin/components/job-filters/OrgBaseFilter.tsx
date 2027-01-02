'use client';

import { useId } from 'react';
import { useTranslations } from 'next-intl';
import InfoPopover from '@/components/InfoPopover';
import { Radio } from '@/components/ui/Radio';
import { ORG_BASES, type OrgBase } from '@/lib/organizations/country';
import { JOB_BOARD_TEST_IDS } from '@/lib/testing/job-board-contract';

interface OrgBaseFilterProps {
  value: OrgBase;
  onChange: (value: OrgBase) => void;
}

/** All, Canadian or foreign organizations, on both the jobs and organizations pages. */
export default function OrgBaseFilter({ value, onChange }: OrgBaseFilterProps) {
  const t = useTranslations('filters.orgBase');
  const labelId = useId();

  return (
    <div
      className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2"
      data-testid={JOB_BOARD_TEST_IDS.orgBaseGroup}
    >
      <div className="flex items-center gap-2">
        <span id={labelId} className="text-sm font-semibold text-foreground">
          {t('label')}
        </span>
        <InfoPopover
          hoverable
          ariaLabel={t('infoLabel')}
          content={
            <div className="text-left text-muted-foreground text-xs leading-relaxed">
              {t('description')}
            </div>
          }
        >
          <span
            aria-hidden="true"
            className="flex h-4 w-4 items-center justify-center rounded-full border border-muted-foreground text-[10px] font-semibold leading-none text-muted-foreground"
          >
            ?
          </span>
        </InfoPopover>
      </div>
      <div
        role="radiogroup"
        aria-labelledby={labelId}
        className="flex flex-wrap items-center gap-x-4 gap-y-2"
      >
        {ORG_BASES.map((base) => (
          <label key={base} className="flex items-center gap-2 cursor-pointer">
            <Radio
              name="org-base"
              value={base}
              checked={value === base}
              onChange={() => onChange(base)}
            />
            <span className="text-sm text-foreground">{t(`options.${base}`)}</span>
          </label>
        ))}
      </div>
    </div>
  );
}
