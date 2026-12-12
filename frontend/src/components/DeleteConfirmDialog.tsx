import { useEffect, useRef } from "react";

interface DeleteConfirmDialogProps {
  conversationId: string | null;
  onCancel: () => void;
  onConfirm: (conversationId: string) => void;
}

export function DeleteConfirmDialog({
  conversationId,
  onCancel,
  onConfirm,
}: DeleteConfirmDialogProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (conversationId) {
      if (typeof dialog.showModal === "function") {
        if (!dialog.open) {
          dialog.showModal();
        }
      } else {
        dialog.setAttribute("open", "");
      }
      return;
    }

    if (typeof dialog.close === "function") {
      if (dialog.open) {
        dialog.close();
      }
    } else {
      dialog.removeAttribute("open");
    }
  }, [conversationId]);

  if (!conversationId) {
    return null;
  }

  return (
    <dialog
      ref={dialogRef}
      className="confirm-dialog"
      aria-labelledby="delete-dialog-title"
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
    >
      <h2 id="delete-dialog-title">Delete conversation?</h2>
      <p>
        This will permanently delete conversation{" "}
        <code>{conversationId.slice(0, 8)}</code> and its message history.
      </p>
      <div className="confirm-dialog__actions">
        <button type="button" className="btn btn--ghost" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="btn btn--danger"
          onClick={() => onConfirm(conversationId)}
        >
          Delete
        </button>
      </div>
    </dialog>
  );
}
