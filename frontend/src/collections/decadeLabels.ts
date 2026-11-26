/** Parse "1990s" → 1990 for sort; non-decade labels sort to the bottom. */
export function decadeStartYear(label: string): number | null {
  const m = String(label).trim().match(/^(\d{4})s$/i);
  return m ? parseInt(m[1], 10) : null;
}

/** Newest decades first (2020s, 2010s, …). */
export function sortDecadeLabels(labels: string[]): string[] {
  return [...labels].sort((a, b) => {
    const ya = decadeStartYear(a);
    const yb = decadeStartYear(b);
    if (ya != null && yb != null) return yb - ya;
    if (ya != null) return -1;
    if (yb != null) return 1;
    return a.localeCompare(b, undefined, { sensitivity: "base" });
  });
}

export function mergeUniqueDecades(...lists: (string[] | undefined)[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const list of lists) {
    for (const raw of list || []) {
      const item = String(raw).trim();
      if (!item) continue;
      const key = item.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(item);
    }
  }
  return sortDecadeLabels(out);
}