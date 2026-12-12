import type { ConversationSummary, HealthResponse } from "../types/assistant";
import { formatTimestamp } from "../utils/formatters";

interface ConversationSidebarProps {
  health: HealthResponse | null;
  healthError: string | null;
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  isLoadingList: boolean;
  isOpenMobile: boolean;
  onCloseMobile: () => void;
  onNewConversation: () => void;
  onSelectConversation: (id: string) => void;
  onRequestDelete: (id: string) => void;
}

export function ConversationSidebar({
  health,
  healthError,
  conversations,
  activeConversationId,
  isLoadingList,
  isOpenMobile,
  onCloseMobile,
  onNewConversation,
  onSelectConversation,
  onRequestDelete,
}: ConversationSidebarProps) {
  const healthLabel = healthError
    ? "Backend offline"
    : health?.status === "ok"
      ? "API & DB connected"
      : health
        ? "Backend degraded"
        : "Checking backend…";

  const healthTone = healthError
    ? "offline"
    : health?.status === "ok"
      ? "ok"
      : "warn";

  return (
    <aside
      className={`sidebar ${isOpenMobile ? "sidebar--open" : ""}`}
      aria-label="Conversations and system status"
    >
      <div className="sidebar__header">
        <div className="brand">
          <span className="brand__mark" aria-hidden="true">
            RS
          </span>
          <div>
            <h1 className="brand__title">RecoSmart</h1>
            <p className="brand__subtitle">Sri Lanka Laptop Discovery</p>
          </div>
        </div>
        <button
          type="button"
          className="btn btn--ghost sidebar__close"
          onClick={onCloseMobile}
          aria-label="Close sidebar"
        >
          ✕
        </button>
      </div>

      <div className={`status-pill status-pill--${healthTone}`} role="status">
        <span className="status-pill__dot" aria-hidden="true" />
        <span>{healthLabel}</span>
      </div>

      <button
        type="button"
        className="btn btn--primary sidebar__new-btn"
        onClick={() => {
          onNewConversation();
          onCloseMobile();
        }}
      >
        + New conversation
      </button>

      <div className="sidebar__section-label">Recent conversations</div>

      {isLoadingList && conversations.length === 0 ? (
        <p className="sidebar__empty">Loading conversations…</p>
      ) : conversations.length === 0 ? (
        <p className="sidebar__empty">
          No saved conversations yet. Start by asking about laptops.
        </p>
      ) : (
        <ul className="conv-list">
          {conversations.map((conv) => {
            const isActive = conv.id === activeConversationId;
            return (
              <li key={conv.id} className="conv-list__item">
                <button
                  type="button"
                  className={`conv-item ${isActive ? "conv-item--active" : ""}`}
                  onClick={() => {
                    onSelectConversation(conv.id);
                    onCloseMobile();
                  }}
                >
                  <span className="conv-item__title">
                    Chat {conv.id.slice(0, 8)}
                  </span>
                  <span className="conv-item__meta">
                    {conv.turn_count} {conv.turn_count === 1 ? "turn" : "turns"} ·{" "}
                    {formatTimestamp(conv.updated_at)}
                  </span>
                  {conv.pending_clarification && (
                    <span className="conv-item__tag">Needs clarification</span>
                  )}
                </button>
                <button
                  type="button"
                  className="btn btn--icon conv-list__delete"
                  aria-label={`Delete conversation ${conv.id.slice(0, 8)}`}
                  title="Delete conversation"
                  onClick={() => onRequestDelete(conv.id)}
                >
                  🗑
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}
