import type { ThemeMode } from "../../brandTypes";
import { ConfirmModal } from "../../ConfirmModal";

export function CollectionsPostCreatePrompt(props: {
  open: boolean;
  themeMode: ThemeMode;
  accentHex: string;
  onStay: () => void;
  onGoToOrdering: () => void;
}) {
  if (!props.open) return null;
  return (
    <ConfirmModal
      title="Collection(s) saved"
      message="Adjust Recommended, Home, and Shared placement in Ordering whenever you are ready."
      accentHex={props.accentHex}
      themeMode={props.themeMode}
      cancelLabel="Stay here"
      confirmLabel="Go to Ordering"
      onCancel={props.onStay}
      onConfirm={props.onGoToOrdering}
    />
  );
}