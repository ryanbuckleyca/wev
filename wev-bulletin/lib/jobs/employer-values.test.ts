import { describe, expect, it } from 'vitest';
import { withEmployerValues, withMatchedJobValues } from './employer-values';

describe('withEmployerValues', () => {
  it("uses the employer's values as the job's values", () => {
    const [job] = withEmployerValues([
      { id: 'a', employer: { values_list: ['Community', 'Help Others'] } },
    ]);
    expect(job).toEqual({ id: 'a', values: ['Community', 'Help Others'], org_country: null });
  });

  it("carries the employer's country", () => {
    const [job] = withEmployerValues([{ id: 'a', employer: { values_list: [], country: 'US' } }]);
    expect(job.org_country).toBe('US');
  });

  it('accepts the employer as a one-row list', () => {
    const [job] = withEmployerValues([{ id: 'a', employer: [{ values_list: ['Diversity'] }] }]);
    expect(job.values).toEqual(['Diversity']);
  });

  it('gives no values when there is no employer or it publishes none', () => {
    const jobs = withEmployerValues([
      { id: 'a', employer: null },
      { id: 'b', employer: { values_list: null } },
      { id: 'c' },
    ]);
    expect(jobs.map((job) => job.values)).toEqual([[], [], []]);
  });
});

describe('withMatchedJobValues', () => {
  it('turns null values from matched_jobs into an empty list', () => {
    const jobs = withMatchedJobValues([
      { id: 'a', values: ['Community'] },
      { id: 'b', values: null },
      { id: 'c' },
    ]);
    expect(jobs).toEqual([
      { id: 'a', values: ['Community'] },
      { id: 'b', values: [] },
      { id: 'c', values: [] },
    ]);
  });
});
