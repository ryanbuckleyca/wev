import { describe, expect, it } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen } from '@/test-utils';
import ForeignTag from './ForeignTag';
import CanadianOnlyFilter from './job-filters/CanadianOnlyFilter';

describe('ForeignTag', () => {
  it('explains itself when pressed', async () => {
    render(<ForeignTag country="US" />);
    await userEvent.click(screen.getByRole('button', { name: 'Foreign: Based outside Canada' }));
    expect(await screen.findByText(/posted jobs open to people living in Canada/)).toBeVisible();
  });
});

describe('CanadianOnlyFilter', () => {
  it('explains itself without turning the filter on', async () => {
    let changes = 0;
    render(<CanadianOnlyFilter checked={false} onCheckedChange={() => (changes += 1)} />);
    await userEvent.click(screen.getByRole('button', { name: 'About this filter' }));
    expect(await screen.findByText(/Turn this on to hide them/)).toBeVisible();
    expect(changes).toBe(0);
    await userEvent.click(screen.getByRole('checkbox', { name: 'Canadian organizations only' }));
    expect(changes).toBe(1);
  });
});
