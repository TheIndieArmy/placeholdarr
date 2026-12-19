import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

export type BrandSelectOption = {
  value: string;
  label: string;
  disabled?: boolean;
};

const SIZE_CLASS: Record<"sm" | "md", string> = {
  sm: "pl-2 pr-7 py-1 text-[12px] min-h-[1.75rem]",
  md: "pl-2.5 pr-8 py-1.5 text-[14px] min-h-[2.25rem]",
};

const MENU_MAX_HEIGHT_PX = 240; // matches max-h-60

/** Branded single-select: button trigger + portal menu (not a native browser select). */
export function BrandSelect(props: {
  value: string;
  options: BrandSelectOption[];
  onChange: (value: string) => void;
  disabled?: boolean;
  size?: "sm" | "md";
  fullWidth?: boolean;
  className?: string;
  triggerClassName?: string;
  ariaLabel?: string;
  id?: string;
}) {
  const size = props.size ?? "md";
  const listId = useId();
  const rootRef = useRef<HTMLDivElement | null>(null);
  const menuRef = useRef<HTMLUListElement | null>(null);
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(-1);
  const [menuStyle, setMenuStyle] = useState<React.CSSProperties | null>(null);

  const selected = props.options.find((o) => o.value === props.value);
  const label = selected?.label ?? "";
  const longestLabel = props.options.reduce(
    (best, opt) => (opt.label.length > best.length ? opt.label : best),
    "",
  );

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (rootRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const idx = props.options.findIndex((o) => o.value === props.value);
    setHighlight(idx >= 0 ? idx : 0);
  }, [open, props.options, props.value]);

  useLayoutEffect(() => {
    if (!open) {
      setMenuStyle(null);
      return;
    }
    const el = rootRef.current;
    if (!el) return;

    const place = () => {
      const rect = el.getBoundingClientRect();
      const spaceBelow = window.innerHeight - rect.bottom;
      const spaceAbove = rect.top;
      const openUpward = spaceBelow < MENU_MAX_HEIGHT_PX + 8 && spaceAbove > spaceBelow;
      const maxHeight = Math.min(
        MENU_MAX_HEIGHT_PX,
        Math.max(120, openUpward ? spaceAbove - 8 : spaceBelow - 8),
      );
      // Match trigger width, plus room for the selected-row check icon.
      const width = Math.max(rect.width + 28, 10);
      setMenuStyle({
        position: "fixed",
        left: rect.left,
        width,
        maxHeight,
        zIndex: 80,
        ...(openUpward
          ? { bottom: window.innerHeight - rect.top + 4, top: "auto" }
          : { top: rect.bottom + 4, bottom: "auto" }),
      });
    };

    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open]);

  const commit = (opt: BrandSelectOption) => {
    if (opt.disabled) return;
    props.onChange(opt.value);
    setOpen(false);
  };

  const moveHighlight = (delta: number) => {
    if (!props.options.length) return;
    let next = highlight;
    for (let i = 0; i < props.options.length; i += 1) {
      next = (next + delta + props.options.length) % props.options.length;
      if (!props.options[next]?.disabled) {
        setHighlight(next);
        return;
      }
    }
  };

  const menu =
    open && menuStyle ? (
      <ul
        ref={menuRef}
        id={listId}
        role="listbox"
        aria-label={props.ariaLabel}
        style={menuStyle}
        className="overflow-y-auto rounded-xl border border-[#424753]/60 bg-[#11161d] py-1 shadow-2xl"
      >
        {props.options.map((opt, index) => {
          const isSelected = opt.value === props.value;
          const isHi = index === highlight;
          return (
            <li key={opt.value} role="presentation">
              <button
                type="button"
                role="option"
                aria-selected={isSelected}
                disabled={opt.disabled}
                onMouseEnter={() => setHighlight(index)}
                onClick={() => commit(opt)}
                className={[
                  "flex w-full items-center px-3 py-2 text-left text-[14px] transition-colors",
                  opt.disabled ? "cursor-not-allowed opacity-40" : "cursor-pointer",
                  isHi || isSelected ? "bg-[#1e2430] text-slate-100" : "text-slate-200 hover:bg-[#1e2430]",
                  isSelected ? "font-semibold" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
              >
                <span className="min-w-0 flex-1 whitespace-nowrap">{opt.label}</span>
                {isSelected ? (
                  <span
                    className="material-symbols-outlined ml-2 shrink-0 text-[var(--brand-accent)]"
                    style={{ fontSize: 16 }}
                  >
                    check
                  </span>
                ) : null}
              </button>
            </li>
          );
        })}
      </ul>
    ) : null;

  const chevron = (
    <span
      className="material-symbols-outlined shrink-0 text-slate-400"
      style={{ fontSize: size === "sm" ? 16 : 18 }}
      aria-hidden
    >
      {open ? "expand_less" : "expand_more"}
    </span>
  );

  return (
    <div
      ref={rootRef}
      className={[
        "relative",
        props.fullWidth ? "block w-full" : "inline-grid",
        props.className ?? "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {/* Invisible longest label sets trigger/menu width when not fullWidth. */}
      {!props.fullWidth && longestLabel ? (
        <span
          aria-hidden
          className={[
            "invisible col-start-1 row-start-1 inline-flex items-center justify-between gap-2 whitespace-nowrap",
            SIZE_CLASS[size],
            props.triggerClassName ?? "",
          ]
            .filter(Boolean)
            .join(" ")}
        >
          <span>{longestLabel}</span>
          {chevron}
        </span>
      ) : null}
      <button
        type="button"
        id={props.id}
        aria-label={props.ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        disabled={props.disabled}
        onClick={() => {
          if (!props.disabled) setOpen((v) => !v);
        }}
        onKeyDown={(e) => {
          if (props.disabled) return;
          if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            if (!open) setOpen(true);
            else if (e.key === "ArrowDown") moveHighlight(1);
            else if (e.key === "Enter" || e.key === " ") {
              const opt = props.options[highlight];
              if (opt) commit(opt);
            }
          } else if (e.key === "ArrowUp" && open) {
            e.preventDefault();
            moveHighlight(-1);
          }
        }}
        className={[
          "inline-flex items-center justify-between gap-2 rounded-md border border-[#424753]/60 bg-[#141a24] text-slate-200",
          "focus:outline-none focus-visible:ring-2 focus-visible:ring-[color:color-mix(in_srgb,var(--brand-accent-tertiary)_42%,transparent)]",
          SIZE_CLASS[size],
          props.fullWidth ? "w-full" : "col-start-1 row-start-1 w-full",
          props.disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer",
          props.triggerClassName ?? "",
        ]
          .filter(Boolean)
          .join(" ")}
      >
        <span className="min-w-0 flex-1 truncate text-left">{label || "—"}</span>
        {chevron}
      </button>

      {menu ? createPortal(menu, document.body) : null}
    </div>
  );
}
