export type JobPlace = {
  municipality: string | null;
  province: string | null;
  /** The posting for this place, when it has its own. */
  link?: string | null;
};

type PlacedJob = {
  location?: string | null;
  municipality?: string | null;
  province?: string | null;
  location_municipalities?: (string | null)[] | null;
  location_provinces?: (string | null)[] | null;
  location_links?: (string | null)[] | null;
};

/**
 * Every place the job is in, main place first. A whole province is left out
 * when a city in it is listed.
 */
export function jobPlaces(job: PlacedJob): JobPlace[] {
  const municipalities = job.location_municipalities ?? [];
  const provinces = job.location_provinces ?? [];
  const links = job.location_links ?? [];
  if (municipalities.length) {
    const places = municipalities.map((municipality, i) => ({
      municipality: municipality ?? null,
      province: provinces[i] ?? null,
      link: links[i] ?? null,
    }));
    return places.filter(
      (place) =>
        place.municipality ||
        !places.some((other) => other.municipality && other.province === place.province),
    );
  }
  if (job.municipality || job.province) {
    return [{ municipality: job.municipality ?? null, province: job.province ?? null }];
  }
  return [];
}

export function placeLabel(place: JobPlace): string {
  return [place.municipality, place.province].filter(Boolean).join(', ');
}

/** Where the job is: its own location text, or every place when it has several. */
export function jobWhere(job: PlacedJob): string {
  const places = jobPlaces(job);
  if (places.length < 2) return job.location ?? '';
  return places.map(placeLabel).join(' · ');
}
