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

/**
 * The places to show one by one, or null when the job's own location text
 * says it. A single place is shown itself when the location text would hide
 * it: left after dropping a province (a BC job merged with a Vancouver
 * office), or linked to a job with no place of its own ("Remote" + Vancouver).
 */
export function shownPlaces(job: PlacedJob): JobPlace[] | null {
  const places = jobPlaces(job);
  if (places.length > 1) return places;
  if (places.length === 1) {
    const merged = (job.location_municipalities?.length ?? 0) > 1;
    // Explicitly empty, not just missing from a query that didn't select them.
    const noMainPlace = job.municipality === null && job.province === null;
    if (merged || noMainPlace) return places;
  }
  return null;
}

export function placeLabel(place: JobPlace): string {
  return [place.municipality, place.province].filter(Boolean).join(', ');
}

/** Where the job is: its own location text, or every place when it has several. */
export function jobWhere(job: PlacedJob): string {
  const places = shownPlaces(job);
  if (!places) return job.location ?? '';
  return places.map(placeLabel).join(' · ');
}
