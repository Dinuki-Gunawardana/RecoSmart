/** Formatting helpers preserving provenance and honest unknown-data semantics. */

export function formatLkr(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) {
    return "Price unavailable";
  }
  return `LKR ${new Intl.NumberFormat("en-LK", {
    maximumFractionDigits: 0,
  }).format(amount)}`;
}

export function formatAvailability(status: string | null | undefined): {
  label: string;
  tone: "ok" | "warn" | "muted";
} {
  if (status === "in_stock") {
    return { label: "In stock", tone: "ok" };
  }
  if (status === "out_of_stock") {
    return { label: "Out of stock", tone: "warn" };
  }
  return { label: "Availability unknown", tone: "muted" };
}

export function formatVerificationBadge(status: string): {
  label: string;
  tone: "verified" | "partial" | "muted";
} {
  if (status === "verified") {
    return { label: "Verified configuration", tone: "verified" };
  }
  if (status === "partial") {
    return { label: "Partially verified", tone: "partial" };
  }
  return { label: status || "Unknown", tone: "muted" };
}

export function formatResponseMode(
  mode: string | null | undefined,
  providerUsed: string | null | undefined,
  failoverTriggered?: boolean,
): string {
  if (mode === "llm_tool_calling") {
    const providerLabel = providerUsed ? `LLM (${providerUsed})` : "LLM tool calling";
    return failoverTriggered ? `${providerLabel} · Failover` : providerLabel;
  }
  if (mode === "deterministic_fallback") {
    return failoverTriggered
      ? "Deterministic fallback (provider unavailable)"
      : "Deterministic grounded mode";
  }
  return "Assistant response";
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function getSafeExternalHref(rawUrl: string | null | undefined): string | null {
  if (!rawUrl) return null;
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}

export function createRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}
