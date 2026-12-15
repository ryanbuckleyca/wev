import { describe, expect, it } from 'vitest';
import { withEmployerValues, withMatchedJobValues } from './employer-values';

describe('withEmployerValues', () => {
  it("uses the employer's values as the job's values", () => {
    const [job] = withEmployerValues([
      { id: 'a', employer: { values_list: ['Community', 'Help Others'] } },
    ]);
    expect(job).toEqual({ id: 'a', values: ['Community', 'Help Others'] });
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
