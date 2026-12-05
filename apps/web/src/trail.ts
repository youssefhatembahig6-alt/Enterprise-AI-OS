/** Back and forward between the pages and chats the employee opened. Kept in memory only,
 * like the chats themselves; a new sign-in starts a new trail. */
export type Place<V extends string = string> = { view: V; chat: string | null }; // chat: null = the empty Ask page
export type Trail<V extends string = string> = { places: Place<V>[]; at: number };

const LIMIT = 100;

const same = (a: Place | undefined, b: Place) => a?.view === b.view && a.chat === b.chat;

export function startTrail<V extends string>(place: Place<V>): Trail<V> {
  return { places: [place], at: 0 };
}

/** The screen shows `place`. A new place drops what was ahead, as in a browser. */
export function visit<V extends string>(trail: Trail<V>, place: Place<V>): Trail<V> {
  if (same(trail.places[trail.at], place)) return trail;
  const places = [...trail.places.slice(0, trail.at + 1), place].slice(-LIMIT);
  return { places, at: places.length - 1 };
}

/** The next place in that direction, past deleted chats and repeats of this one. */
export function stepTo(trail: Trail, way: -1 | 1, chatExists: (id: string) => boolean): number | null {
  const here = trail.places[trail.at];
  for (let i = trail.at + way; ; i += way) {
    const place = trail.places[i];
    if (!place) return null;
    if (!same(here, place) && (place.chat === null || chatExists(place.chat))) return i;
  }
}
