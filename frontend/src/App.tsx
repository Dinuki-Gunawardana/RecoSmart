import { useState } from "react";
import { ChatWorkspace } from "./components/ChatWorkspace";
import { ConversationSidebar } from "./components/ConversationSidebar";
import { DeleteConfirmDialog } from "./components/DeleteConfirmDialog";
import { useRecoSmartChat } from "./hooks/useRecoSmartChat";

export function App() {
  const chat = useRecoSmartChat();
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);

  return (
    <div className="app-shell">
      {isSidebarOpen && (
        <div
          className="sidebar-backdrop"
          aria-hidden="true"
          onClick={() => setIsSidebarOpen(false)}
        />
      )}

      <ConversationSidebar
        health={chat.health}
        healthError={chat.healthError}
        conversations={chat.conversations}
        activeConversationId={chat.activeConversationId}
        isLoadingList={chat.isLoadingList}
        isOpenMobile={isSidebarOpen}
        onCloseMobile={() => setIsSidebarOpen(false)}
        onNewConversation={() => void chat.startNewConversation()}
        onSelectConversation={(id) => void chat.selectConversation(id)}
        onRequestDelete={(id) => setPendingDeleteId(id)}
      />

      <ChatWorkspace
        activeConversationId={chat.activeConversationId}
        messages={chat.messages}
        activeConstraints={chat.activeConstraints}
        latestRecommendations={chat.latestRecommendations}
        latestComparison={chat.latestComparison}
        latestRagCitations={chat.latestRagCitations}
        selectedCompareIds={chat.selectedCompareIds}
        isSending={chat.isSending}
        isLoadingConversation={chat.isLoadingConversation}
        errorMessage={chat.errorMessage}
        lastRequestMeta={chat.lastRequestMeta}
        onOpenSidebar={() => setIsSidebarOpen(true)}
        onSendMessage={chat.sendMessage}
        onToggleCompare={chat.toggleCompareSelection}
        onClearError={chat.clearError}
      />

      <DeleteConfirmDialog
        conversationId={pendingDeleteId}
        onCancel={() => setPendingDeleteId(null)}
        onConfirm={(id) => {
          setPendingDeleteId(null);
          void chat.deleteConversation(id);
        }}
      />
    </div>
  );
}

export default App;
