'use client';

import type { ReactNode } from 'react';
import { Checkbox } from '@/components/ui/Checkbox';

interface BooleanFilterRowProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  icon?: ReactNode;
  /** Shown beside the label, outside it, so using it never ticks the box. */
  info?: ReactNode;
  className?: string;
}

export default function BooleanFilterRow({
  checked,
  onCheckedChange,
  label,
  description,
  icon,
  info,
  className = 'mb-4',
}: BooleanFilterRowProps) {
  return (
    <div className={className}>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-2 cursor-pointer">
          <Checkbox checked={checked} onChange={(event) => onCheckedChange(event.target.checked)} />
          {icon}
          <span className="text-sm font-semibold text-foreground">{label}</span>
        </label>
        {info}
      </div>
      {description ? (
        <p className="text-xs text-muted-foreground mt-1 pl-7">{description}</p>
      ) : null}
    </div>
  );
}
