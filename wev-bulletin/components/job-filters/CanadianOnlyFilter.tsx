'use client';

import { useTranslations } from 'next-intl';
import InfoPopover from '@/components/InfoPopover';
import { JOB_BOARD_TEST_IDS } from '@/lib/testing/job-board-contract';
import BooleanFilterRow from './BooleanFilterRow';

interface CanadianOnlyFilterProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
}

/** "Canadian organizations only", on both the jobs and organizations pages. */
export default function CanadianOnlyFilter({ checked, onCheckedChange }: CanadianOnlyFilterProps) {
  const t = useTranslations('filters.canadianOnly');

  return (
    <div data-testid={JOB_BOARD_TEST_IDS.canadianOnlyToggle}>
      <BooleanFilterRow
        checked={checked}
        onCheckedChange={onCheckedChange}
        label={t('label')}
        info={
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
        }
      />
    </div>
  );
}
