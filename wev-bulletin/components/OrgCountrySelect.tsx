'use client';

import { useEffect, useState } from 'react';
import FormLabel from './FormLabel';
import ErrorMessage from './ErrorMessage';
import { COUNTRY_CODES, HOME_COUNTRY } from '@/lib/organizations/country';
import { cn } from '@/lib/utils';

interface OrgCountrySelectProps {
  value: string;
  onChange: (value: string) => void;
  locale: 'en' | 'fr';
  label: string;
  placeholder: string;
  hint?: string;
  error?: string;
  disabled?: boolean;
}

/** Canada first, then every other country by name in the page's language. */
function countryOptions(locale: 'en' | 'fr') {
  const names = new Intl.DisplayNames([locale], { type: 'region' });
  return COUNTRY_CODES.map((code) => ({ code, name: names.of(code) ?? code })).sort(
    (a, b) =>
      Number(b.code === HOME_COUNTRY) - Number(a.code === HOME_COUNTRY) ||
      a.name.localeCompare(b.name, locale),
  );
}

export default function OrgCountrySelect({
  value,
  onChange,
  locale,
  label,
  placeholder,
  hint,
  error,
  disabled,
}: OrgCountrySelectProps) {
  // Server and browser can name or sort countries differently, so the full
  // list is added once the page has loaded; until then, only the saved code.
  const [options, setOptions] = useState(value ? [{ code: value, name: value }] : []);
  useEffect(() => setOptions(countryOptions(locale)), [locale]);

  return (
    <div className="space-y-2">
      <FormLabel htmlFor="org-country">{label}</FormLabel>
      <select
        id="org-country"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        disabled={disabled}
        className={cn(
          'w-full px-4 py-3 text-[13px] font-medium border border-border rounded-wev-btn',
          'bg-background text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-ring transition-all',
        )}
      >
        <option value="">{placeholder}</option>
        {options.map(({ code, name }) => (
          <option key={code} value={code}>
            {name}
          </option>
        ))}
      </select>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      {error && <ErrorMessage>{error}</ErrorMessage>}
    </div>
  );
}
