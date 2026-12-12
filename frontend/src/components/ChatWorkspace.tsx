import { useState, type KeyboardEvent, type FormEvent } from "react";
import type {
  AssistantRecommendResponse,
  ChatMessageItem,
  LaptopComparisonPayload,
  ProductConstraints,
  RagCitationMetadata,
  VerifiedLaptopSummary,
} from "../types/assistant";
import { formatLkr, formatResponseMode } from "../utils/formatters";
import { ComparisonTable } from "./ComparisonTable";
import { RagCitationsPanel } from "./RagCitationsPanel";
import { RecommendationCards } from "./RecommendationCards";

interface ChatWorkspaceProps {
  activeConversationId: string | null;
  messages: ChatMessageItem[];
  activeConstraints: ProductConstraints | null;
  latestRecommendations: VerifiedLaptopSummary[];
  latestComparison: LaptopComparisonPayload | null;
  latestRagCitations: RagCitationMetadata[];
  selectedCompareIds: string[];
  isSending: boolean;
  isLoadingConversation: boolean;
  errorMessage: string | null;
  lastRequestMeta: AssistantRecommendResponse | null;
  onOpenSidebar: () => void;
  onSendMessage: (text: string) => Promise<boolean>;
  onToggleCompare: (configId: string) => void;
  onClearError: () => void;
}

const EXAMPLE_PROMPTS = [
  "Show me verified laptops with 16GB RAM for programming",
  "Compare laptops with dedicated RTX graphics",
  "Recommend a good laptop",
];

function renderConstraintChips(constraints: ProductConstraints | null): string[] {
  if (!constraints) return [];
  const chips: string[] = [];
  if (constraints.max_budget_lkr != null) {
    chips.push(`Max budget: ${formatLkr(constraints.max_budget_lkr)}`);
  }
  if (constraints.min_ram_gb != null) {
    chips.push(`Min RAM: ${constraints.min_ram_gb} GB`);
  }
  if (constraints.min_storage_gb != null) {
    chips.push(`Min storage: ${constraints.min_storage_gb} GB`);
  }
  if (constraints.cpu_brand) {
    chips.push(`CPU: ${constraints.cpu_brand}`);
  }
  if (constraints.gpu_type) {
    chips.push(`GPU: ${constraints.gpu_type}`);
  }
  if (constraints.manufacturer) {
    chips.push(`Brand: ${constraints.manufacturer}`);
  }
  if (constraints.in_stock_only) {
    chips.push("In stock only");
  }
  return chips;
}

export function ChatWorkspace({
  activeConversationId,
  messages,
  activeConstraints,
  latestRecommendations,
  latestComparison,
  latestRagCitations,
  selectedCompareIds,
  isSending,
  isLoadingConversation,
  errorMessage,
  lastRequestMeta,
  onOpenSidebar,
  onSendMessage,
  onToggleCompare,
  onClearError,
}: ChatWorkspaceProps) {
  const [draft, setDraft] = useState("");
  const constraintChips = renderConstraintChips(activeConstraints);
  const hasSearched =
    lastRequestMeta !== null && !lastRequestMeta.needs_clarification;

  const submitCurrentDraft = async () => {
    const text = draft.trim();
    if (!text || isSending) return;
    setDraft("");
    const ok = await onSendMessage(text);
    if (!ok) {
      // Restore draft if the request failed so the user does not lose their text
      setDraft(text);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitCurrentDraft();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitCurrentDraft();
    }
  };

  return (
    <main className="workspace">
      <header className="workspace__header">
        <div className="workspace__header-left">
          <button
            type="button"
            className="btn btn--ghost mobile-menu-btn"
            onClick={onOpenSidebar}
            aria-label="Open conversations menu"
          >
            ☰
          </button>
          <div>
            <h2 className="workspace__title">
              {activeConversationId
                ? `Conversation ${activeConversationId.slice(0, 8)}`
                : "New laptop discovery session"}
            </h2>
            {lastRequestMeta && (
              <p className="workspace__mode" role="status">
                {formatResponseMode(
                  lastRequestMeta.response_mode,
                  lastRequestMeta.provider_used,
                  lastRequestMeta.failover_triggered,
                )}
              </p>
            )}
          </div>
        </div>

        {constraintChips.length > 0 && (
          <div className="constraint-bar" aria-label="Active search constraints">
            {constraintChips.map((chip) => (
              <span key={chip} className="constraint-chip">
                {chip}
              </span>
            ))}
          </div>
        )}
      </header>

      <div className="workspace__scroll">
        {errorMessage && (
          <div className="alert alert--error" role="alert">
            <span>{errorMessage}</span>
            <button
              type="button"
              className="btn btn--ghost"
              onClick={onClearError}
              aria-label="Dismiss error"
            >
              ✕
            </button>
          </div>
        )}

        {isLoadingConversation ? (
          <div className="empty-hero" role="status">
            <p>Loading conversation history…</p>
          </div>
        ) : messages.length === 0 ? (
          <section className="empty-hero" aria-label="Welcome">
            <h3>Find verified laptops in Sri Lanka</h3>
            <p>
              Ask in plain English. RecoSmart filters strictly on verified
              manufacturer specifications, cites official sources, and links
              Kapruka offers when matched.
            </p>
            <div className="prompt-chips">
              {EXAMPLE_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="prompt-chip"
                  disabled={isSending}
                  onClick={() => void onSendMessage(prompt)}
                >
                  {prompt}
                </button>
              ))}
            </div>
          </section>
        ) : (
          <div className="message-list" aria-live="polite">
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`msg msg--${msg.role}`}
              >
                <div className="msg__meta">
                  <span className="msg__role">
                    {msg.role === "user" ? "You" : "RecoSmart"}
                  </span>
                  {msg.role === "assistant" && msg.responseMode && (
                    <span className="msg__badge">
                      {formatResponseMode(
                        msg.responseMode,
                        msg.providerUsed,
                        msg.failoverTriggered,
                      )}
                    </span>
                  )}
                </div>
                <div className="msg__body">{msg.content}</div>
                {msg.clarificationQuestions &&
                  msg.clarificationQuestions.length > 0 && (
                    <ul className="clarification-list">
                      {msg.clarificationQuestions.map((q) => (
                        <li key={q}>{q}</li>
                      ))}
                    </ul>
                  )}
              </div>
            ))}

            {isSending && (
              <div className="msg msg--assistant msg--typing" role="status">
                <div className="msg__meta">
                  <span className="msg__role">RecoSmart</span>
                </div>
                <div className="msg__body">
                  Searching verified catalogue and evidence…
                </div>
              </div>
            )}
          </div>
        )}

        <RecommendationCards
          recommendations={latestRecommendations}
          hasSearched={hasSearched}
          selectedCompareIds={selectedCompareIds}
          onToggleCompare={onToggleCompare}
        />

        <ComparisonTable
          comparison={latestComparison}
          recommendations={latestRecommendations}
          selectedCompareIds={selectedCompareIds}
        />

        <RagCitationsPanel
          citations={latestRagCitations}
          hasSearched={hasSearched}
        />
      </div>

      <form className="composer" onSubmit={handleSubmit}>
        <label htmlFor="chat-input" className="sr-only">
          Ask about laptops, specs, or budget
        </label>
        <textarea
          id="chat-input"
          className="composer__input"
          rows={2}
          maxLength={2000}
          placeholder="Ask about laptops (e.g., 16GB RAM for programming under LKR 300,000)…"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={isSending}
        />
        <button
          type="submit"
          className="btn btn--primary composer__send"
          disabled={isSending || !draft.trim()}
        >
          {isSending ? "Sending…" : "Send"}
        </button>
      </form>
    </main>
  );
}
