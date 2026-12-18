import type { ThemeMode } from "../../brandTypes";
import { ConfirmModal } from "../../ConfirmModal";

export function CollectionsPostCreatePrompt(props: {
  open: boolean;
  isSet?: boolean;
  themeMode: ThemeMode;
  accentHex: string;
  onStay: () => void;
  onGoToOrdering: () => void;
}) {
  if (!props.open) return null;
  return (
    <ConfirmModal
      title={props.isSet ? "Collection set saved" : "Collection saved"}
      message={
        props.isSet
          ? "New collections appear in the library's Collections tab after they sync. To put them on Recommended, Home, or Shared Home, open Ordering."
          : "It shows in the library's Collections tab. To put it on Recommended, Home, or Shared Home, open Ordering."
      }
      accentHex={props.accentHex}
      themeMode={props.themeMode}
      cancelLabel="Stay here"
      confirmLabel="Go to Ordering"
      onCancel={props.onStay}
      onConfirm={props.onGoToOrdering}
    />
  );
}