'use client';

import { useTranslations } from 'next-intl';
import InfoPopover from '@/components/InfoPopover';
import { Badge } from '@/components/ui/Badge';
import { isForeignCountry } from '@/lib/organizations/country';

interface ForeignTagProps {
  country: string | null | undefined;
}

/** Marks an organization based outside Canada, or a job at one, and says what that means. */
export default function ForeignTag({ country }: ForeignTagProps) {
  const t = useTranslations('foreignTag');
  if (!isForeignCountry(country)) return null;

  return (
    <InfoPopover
      hoverable
      className="shrink-0"
      ariaLabel={`${t('label')}: ${t('title')}`}
      content={
        <div className="flex flex-col gap-1.5 text-left">
          <div className="font-semibold text-foreground text-xs leading-snug">{t('title')}</div>
          <div className="text-muted-foreground text-xs leading-relaxed">{t('description')}</div>
        </div>
      }
    >
      <Badge variant="outline" className="whitespace-nowrap px-2 font-medium text-muted-foreground">
        {t('label')}
      </Badge>
    </InfoPopover>
  );
}
