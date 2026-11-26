/** Dense poster grid for full preview sheets and the classic preview column (10 across on large screens). */
export const PREVIEW_POSTER_GRID_CLASS =
  "grid grid-cols-5 gap-1.5 sm:grid-cols-6 md:grid-cols-8 lg:grid-cols-10";

export function PreviewPosterSkeletons(props: { count?: number; className?: string }) {
  const n = props.count ?? 20;
  return (
    <>
      {Array.from({ length: n }).map((_, i) => (
        <div
          key={i}
          className={`aspect-[2/3] w-full animate-pulse rounded-md bg-[#1a2029] ${props.className ?? ""}`}
        />
      ))}
    </>
  );
}