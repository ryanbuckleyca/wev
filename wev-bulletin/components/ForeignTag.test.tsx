import { describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { render, screen } from '@/test-utils';
import ForeignTag from './ForeignTag';
import OrgBaseFilter from './job-filters/OrgBaseFilter';

describe('ForeignTag', () => {
  it('explains itself when pressed', async () => {
    render(<ForeignTag country="US" />);
    await userEvent.click(screen.getByRole('button', { name: 'Foreign: Based outside Canada' }));
    expect(
      await screen.findByText(/Check each posting to see if people living in Canada can apply/),
    ).toBeVisible();
  });
});

describe('OrgBaseFilter', () => {
  it('explains itself without changing the choice', async () => {
    const onChange = vi.fn();
    render(<OrgBaseFilter value="all" onChange={onChange} />);
    expect(screen.getByRole('radiogroup', { name: 'Organizations' })).toBeVisible();
    expect(screen.getByRole('radio', { name: 'All' })).toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: 'About this filter' }));
    expect(await screen.findByText(/based outside Canada/)).toBeVisible();
    expect(onChange).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('radio', { name: 'Foreign' }));
    expect(onChange).toHaveBeenCalledExactlyOnceWith('foreign');
  });
});
